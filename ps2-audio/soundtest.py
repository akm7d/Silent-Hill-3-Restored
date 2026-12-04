"""Scripted PS2 sound test: make Silent Hill 3 (SLUS-20622) play chosen sound ids inside the logging PCSX2.

How: over PINE (PCSX2's IPC socket, memory read/write) this writes a small routine into free EE RAM and redirects
the game's once-per-frame call `jal 0x1E2C60` at EE 0x1953A4 to it. Each frame the routine bumps a heartbeat word,
and if REQ != 0 calls the game's own play function 0x15DC20(REQ, volume 1.0, pan angle 0.0 = centre); if STOP != 0
it calls 0x15DFC0(STOP, 0) (stop that id; with a handle it stops only if the handle's slot holds the id). Then it restores the argument registers and jumps on to 0x1E2C60. The driver writes
ids into REQ one at a time and logs when each was played. `restore` puts the original instruction back.

usage (PCSX2 running with EnablePINE = true, a save loaded and in game, not paused):
    soundtest.py check                      # PINE alive, hook site intact, free RAM really unused
    soundtest.py play <id> [<id> ...]       # install, play each id (with --gap seconds), stop it, restore
    soundtest.py restore                    # undo the hook (safe to run any time)
Evidence for the addresses: / "Scripted sound test".
"""
import argparse, os, socket, struct, sys, time

SOCK = os.path.join(os.environ.get('XDG_RUNTIME_DIR', '/tmp'), 'pcsx2.sock')
HOOK_SITE = 0x001953A4            # `jal 0x1E2C60` inside 0x194480 (per-frame game update)
HOOK_TARGET = 0x001E2C60
PLAY, STOP_FN = 0x0015DC20, 0x0015DFC0
BASE = 0x01FA0000                 # routine; free-RAM candidate above the overlay area (verified by `check`)
REQ, STOPW, HEART, RESULT = BASE + 0x200, BASE + 0x204, BASE + 0x208, BASE + 0x20C
REGION = (BASE, 0x400)            # must read all-zero before install


class Pine:
    def __init__(self, path=SOCK):
        self.s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.s.connect(path)

    def _cmd(self, body):
        self.s.sendall(struct.pack('<I', 4 + len(body)) + body)
        head = self._recv(4)
        size, = struct.unpack('<I', head)
        rest = self._recv(size - 4)
        if rest[0] != 0:
            raise RuntimeError('PINE command failed (is a game running?)')
        return rest[1:]

    def _recv(self, n):
        b = b''
        while len(b) < n:
            c = self.s.recv(n - len(b))
            if not c:
                raise RuntimeError('PINE socket closed')
            b += c
        return b

    def read32(self, a):
        return struct.unpack('<I', self._cmd(bytes([2]) + struct.pack('<I', a)))[0]

    def write32(self, a, v):
        self._cmd(bytes([6]) + struct.pack('<II', a, v & 0xFFFFFFFF))

    def status(self):
        return struct.unpack('<I', self._cmd(bytes([0xF])))[0]      # 0 running, 1 paused, 2 shutdown


# --- tiny MIPS (EE) assembler for the few instructions used --------------------------------------------------
R = {'zero': 0, 'v0': 2, 'a0': 4, 'a1': 5, 'a2': 6, 'a3': 7, 't0': 8, 't1': 9, 't2': 10, 't3': 11, 't4': 12,
     'sp': 29, 'ra': 31}
def I(op, rs, rt, imm): return (op << 26) | (rs << 21) | (rt << 16) | (imm & 0xFFFF)
def addiu(rt, rs, imm): return I(9, R[rs], R[rt], imm)
def lui(rt, imm): return I(15, 0, R[rt], imm)
def lw(rt, off, base): return I(0x23, R[base], R[rt], off)
def sw(rt, off, base): return I(0x2B, R[base], R[rt], off)
def ld(rt, off, base): return I(0x37, R[base], R[rt], off)
def sd(rt, off, base): return I(0x3F, R[base], R[rt], off)
def lwc1(ft, off, base): return I(0x31, R[base], ft, off)
def swc1(ft, off, base): return I(0x39, R[base], ft, off)
def mtc1(rt, fs): return 0x44800000 | (R[rt] << 16) | (fs << 11)
def beq(rs, rt, off): return I(4, R[rs], R[rt], off)
def jal(t): return (3 << 26) | ((t >> 2) & 0x3FFFFFF)
def j(t): return (2 << 26) | ((t >> 2) & 0x3FFFFFF)
NOP = 0


def routine():
    hi, lo = BASE >> 16, REQ & 0xFFFF
    assert lo < 0x8000 and (STOPW >> 16) == hi
    saved = ['a0', 'a1', 'a2', 'a3', 't0', 't1', 't2', 't3']          # EE EABI integer args a0-a7 = r4-r11
    code = [addiu('sp', 'sp', -0x80), sd('ra', 0, 'sp')]
    code += [sd(r, 8 + 8 * k, 'sp') for k, r in enumerate(saved)]
    code += [swc1(f, 0x48 + 4 * k, 'sp') for k, f in enumerate(range(12, 20))]   # float args f12-f19
    code += [lui('t4', hi), lw('t2', HEART & 0xFFFF, 't4'), addiu('t2', 't2', 1), sw('t2', HEART & 0xFFFF, 't4')]
    # stop request
    code += [lw('a0', STOPW & 0xFFFF, 't4'), beq('a0', 'zero', 5), NOP,
             sw('zero', STOPW & 0xFFFF, 't4'), jal(STOP_FN), addiu('a1', 'zero', 0), lui('t4', hi)]   # handle 0 = any
    # play request
    code += [lw('a0', lo, 't4'), beq('a0', 'zero', 9), NOP,
             sw('zero', lo, 't4'), lui('t1', 0x3F80), mtc1('t1', 12), mtc1('zero', 13), jal(PLAY), NOP,
             lui('t4', hi), sw('v0', RESULT & 0xFFFF, 't4')]
    # restore and continue into the original callee
    code += [ld('ra', 0, 'sp')] + [ld(r, 8 + 8 * k, 'sp') for k, r in enumerate(saved)]
    code += [lwc1(f, 0x48 + 4 * k, 'sp') for k, f in enumerate(range(12, 20))]
    code += [addiu('sp', 'sp', 0x80), j(HOOK_TARGET), NOP]
    return code


def check(p, quiet=False):
    st = p.status()
    site = p.read32(HOOK_SITE)
    ok_site = site in (jal(HOOK_TARGET), jal(BASE))
    words = [p.read32(BASE + 4 * k) for k in range(REGION[1] // 4)]
    # ours: this or an earlier version of the routine (same prologue, ends with `j 0x1E2C60; nop`)
    ours = words[0] == routine()[0] and j(HOOK_TARGET) in words[:0x100 // 4]
    free = all(w == 0 for w in words) or ours
    if not quiet:
        print('PINE status', st, '(0 = running)', '| hook site %08x' % site,
              '(original)' if site == jal(HOOK_TARGET) else '(hooked)' if site == jal(BASE) else '(UNEXPECTED)',
              '| region %08x+%x' % REGION, 'zero' if all(w == 0 for w in words) else 'holds our routine' if ours else 'IN USE')
    return st == 0 and ok_site and free


def install(p):
    if not check(p, quiet=True):
        sys.exit('refusing to install: run `check` and see what is wrong')
    for k, w in enumerate(routine()):
        p.write32(BASE + 4 * k, w)
    for a in (REQ, STOPW, HEART, RESULT):
        p.write32(a, 0)
    p.write32(HOOK_SITE, jal(BASE))
    h0 = p.read32(HEART); time.sleep(0.5); h1 = p.read32(HEART)
    if h1 == h0:
        restore(p)
        sys.exit('routine did not run within 0.5 s (game paused, or not in game?); hook removed')
    print('hook installed, %d frames/0.5 s' % (h1 - h0))


def restore(p):
    p.write32(HOOK_SITE, jal(HOOK_TARGET))
    print('hook site restored')


def play(p, ids, gap, stop_after):
    install(p)
    log = []
    try:
        for sid in ids:
            p.write32(REQ, sid)
            t0 = time.time()
            while p.read32(REQ) != 0:
                if time.time() - t0 > 2:
                    raise RuntimeError('play request not taken')
                time.sleep(0.01)
            res = p.read32(RESULT)
            log.append((round(time.time(), 3), sid, res if res < 0x80000000 else res - (1 << 32)))
            print('played', sid, 'result', log[-1][2])
            time.sleep(stop_after)
            p.write32(STOPW, sid)                  # 0x15DFC0(id, handle 0) = stop that id (routine sets a1 = 0)
            time.sleep(gap)
    finally:
        restore(p)
    return log


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('cmd', choices=['check', 'play', 'restore'])
    ap.add_argument('ids', nargs='*', type=int)
    ap.add_argument('--hold', type=float, default=2.0, help='seconds before the stop request')
    ap.add_argument('--gap', type=float, default=0.5, help='seconds of silence after the stop request')
    ap.add_argument('--log', help='CSV file for (time, id, result)')
    a = ap.parse_args()
    p = Pine()
    if a.cmd == 'check':
        sys.exit(0 if check(p) else 1)
    if a.cmd == 'restore':
        restore(p)
        return
    log = play(p, a.ids, a.gap, a.hold)
    if a.log:
        with open(a.log, 'a') as f:
            for row in log:
                f.write('%s,%d,%d\n' % row)


if __name__ == '__main__':
    main()
