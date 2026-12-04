"""Parse the logging PCSX2 build's SPU2Log.txt into key-on events.

Each event = the register state a voice had when the game keyed it on:
  cycle, core, voice, ssa (sound RAM byte address), pitch (raw, 0x1000 = 48000 Hz), rate (Hz),
  adsr1, adsr2, voll, volr, and the core's reverb-send masks (VMIXEL/VMIXER) at that moment.
SSA registers hold the address in 16-bit words split over SSAH/SSAL; byte address = ((H << 16) | L) * 2.
"""
import re
import sys
from collections import defaultdict

LINE = re.compile(r'\[\s*(\d+)\] SPU2 write mem [0-9a-f]+ \(core (-?\d+), register ([^)]+)\) value ([0-9a-f]{4})')


def events(path):
    regs = defaultdict(dict)        # (core, voice) -> {param: value}
    mix = defaultdict(dict)         # core -> {VMIXEL0: v, ...}
    out = []
    for line in open(path, errors='replace'):
        m = LINE.match(line)
        if not m:
            continue
        cyc, core, reg, val = int(m.group(1)), int(m.group(2)), m.group(3), int(m.group(4), 16)
        if reg.startswith('Voice '):
            _, v, param = reg.split(' ', 2)
            regs[(core, int(v))][param] = val
        elif reg.startswith(('VMIXEL', 'VMIXER', 'VMIXL', 'VMIXR')):
            mix[core][reg] = val
        elif reg in ('KON0', 'KON1'):
            base = 0 if reg == 'KON0' else 16
            for bit in range(16):
                if val >> bit & 1:
                    v = base + bit
                    r = regs[(core, v)]
                    ssa = ((r.get('SSAH', 0) << 16) | r.get('SSAL', 0)) * 2
                    pitch = r.get('PITCH', 0)
                    word = 0 if v < 16 else 1
                    out.append({'cycle': cyc, 'core': core, 'voice': v, 'ssa': ssa, 'pitch': pitch,
                                'rate': round(pitch * 48000 / 4096, 1), 'adsr1': r.get('ADSR1'),
                                'adsr2': r.get('ADSR2'), 'voll': r.get('VOLL'), 'volr': r.get('VOLR'),
                                'rev_l': bool(mix[core].get('VMIXEL%d' % word, 0) >> (v % 16) & 1),
                                'rev_r': bool(mix[core].get('VMIXER%d' % word, 0) >> (v % 16) & 1)})
    return out


if __name__ == '__main__':
    ev = events(sys.argv[1])
    print(len(ev), 'key-on events')
    for e in ev[-int(sys.argv[2]) if len(sys.argv) > 2 else 0:]:
        print(e)
