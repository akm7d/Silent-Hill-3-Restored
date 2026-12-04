"""Render Silent Hill 3 PS2 sequenced sound effects (`tmid` / KDT1) the way LIBSMF2 plays them.

Rules (PLAYBACK_SPEC.md "Sequences (tmid) — renderer rules"; evidence tags there):
  timing   (nominal, see TICK_STRETCH) LIBSMF2's thread wakes every USec2SysClock(1950 us) = 71,884 IOP cycles = 71884/768 output samples and runs
           the sequencer 4 times; each run adds the track's step to an 8.8 accumulator and advances one tick on
           overflow. Step: 0x4C v -> v, 0x4D v -> v|0x80, 0x47 v -> min(2v+10, 255); initial 0x68.
  notes    sample/pitch exactly as a tvag (split by note, ps2pitch integer path); key-off on velocity-0 notes and on
           0x4A/0x4B (= note-off of the track's last note); release = SPU2 ADSR release (bake.envelope).
  volume   LIBSMF2 0x882C + note-on 0xE17C, integer path (`voice_gain`), game levels L/R squared by curve 2.
  loops    the creature beds repeat every <length of the longest track> ticks; the WAV holds one steady-state period.
Needs numpy.
"""
import os, struct, sys
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import iso9660, mfa, kdt1, ps2pitch, ps2vol, bake

WAKE = 71884 / 768          # samples at 48 kHz between sequencer thread wake-ups (1950 us of 36.864 MHz IOP clock)
CALLS_PER_WAKE = 4
# Bake at the code's nominal rate: Konami's PC recordings of the PS2 music sequences (AIX 366-377) run at
# nominal tempo (+0.17 %), while PCSX2 runs every sequence 1.6 % slower (runs skipped under LIBSMF2's API lock, data
# 0x15310, which depends on emulated IOP timing). PCSX2_STRETCH is that measured factor, used only to compare with
# PCSX2 logs (17021's loop period 745,796 samples = nominal x 1.01596).
PCSX2_STRETCH = 1.016
TICK_STRETCH = 1.0
SEQ_VOL = 127               # per-sequence volume word (data +0x21B54) and channel word +0x62: 127 [measured fit]
CHAN_WORD = 127
DEFAULT_CHAN_VOL = 127      # controller 0x07 default [measured fit]
DEFAULT_EXPR = 127
# Same id in two area banks with different data: which .td the PC slot follows (see
TABLE = {}


def tables(iso):
    """{bank name: td bytes} for SD.BIN and every area/creature .td."""
    out = {'SD.BIN': iso.read('SD.BIN')[0x800:0x800 + 0x1460]}
    for path, _ in iso.files():
        if not path.upper().endswith('.MFA') or 'GB.' in path.upper():
            continue
        buf = iso.read(path) if path == 'XBG0.MFA' else iso.read(path, 0, 1 << 16)
        try:
            ents = mfa.entries(buf, chain=path == 'XBG0.MFA')
        except Exception:
            continue
        for n, o, s in ents:
            if n and n.endswith('.td'):
                out.setdefault(n[:-3].rsplit('/', 1)[-1], buf[o:o + s] if path == 'XBG0.MFA' else iso.read(path, o, s))
    return out


def find_seq(tabs, sid, prefer=None):
    """(bank name, tmid volume byte +16, Kdt1) — first table holding `sid`, or `prefer` if it holds it."""
    found = None
    for name, t in tabs.items():
        p = 0
        while (p := t.find(b'tmid', p)) >= 0:
            if struct.unpack_from('<I', t, p + 8)[0] == sid:
                k = t.find(b'KDT1', p, p + 0x40)
                if k >= 0 and (found is None or name == prefer):
                    found = (name, t[p + 16], kdt1.Kdt1(t[k:]))
            p += 4
    return found


def tick_calls(k):
    """Per track: list c where c[n] = sequencer-call index at which tick n is processed (accumulator rule)."""
    ends = [max([e[0] for e in k.events(t)] or [0]) for t in range(len(k.tracks))]
    evs = [{} for _ in k.tracks]
    for t in range(len(k.tracks)):
        for tick, kind, a, b in k.events(t):
            if kind == 'cmd' and a in (0x4C, 0x4D, 0x47):
                evs[t].setdefault(tick, []).append(b | 0x80 if a == 0x4D else min(2 * b + 10, 255) if a == 0x47 else b)
    span = max(ends) + 1
    step, acc = 0x68, [0x68] * len(k.tracks)
    calls = [[] for _ in k.tracks]
    c = 0
    while min(len(x) for x in calls) < span:
        c += 1
        for t in range(len(k.tracks)):
            if len(calls[t]) >= span:
                continue
            acc[t] += step
            if acc[t] >= 0x100:
                acc[t] &= 0xFF
                n = len(calls[t])
                calls[t].append(c)
                for v in evs[t].get(n, []):
                    step = v                            # tempo commands set the step of every track
    return calls, max(ends)


def call_time(c):
    return (c // CALLS_PER_WAKE) * WAKE * TICK_STRETCH


def voice_gain(bank, prog, note, vel, tv, expr, cvol, cpan, level_l=127, level_r=127):
    """[(vag index, VOLL, VOLR)] — LIBSMF2 sequence volume (0x882C then 0xE17C), integer path."""
    tz, clamp = ps2vol.tz, ps2vol.clamp
    hd = bank.hd
    o = bank.prog[prog]
    size, nsplit, block = struct.unpack_from('<IBB', hd, o)
    pvol, ppan = hd[o + 6], struct.unpack_from('<b', hd, o + 7)[0]
    gl = tz(tv * level_l, 128) ** 2 >> 7                # seq levels: tz(tmidVol * gameLevel, 128), curve 2 = x*x >> 7
    gr = tz(tv * level_r, 128) ** 2 >> 7
    out = []
    for kk in range(nsplit):
        s = o + size + kk * block
        sset, low, _, high = struct.unpack_from('<HBBB', hd, s)
        if not low <= note <= high:
            continue
        kfa, kfac, kfp, kfpc, svol, span = struct.unpack_from('<bBbBBb', hd, s + 12)
        v = clamp((pvol * svol >> 7) + tz((note - kfac) * kfa, 16))
        pan1 = clamp(ppan + span + tz((note - kfpc) * kfp, 16) - 64)
        for si in bank.sset_samples(sset):
            smp = bank.smpl[si]
            vag, smp_pan, smp_vol = struct.unpack_from('<H', smp, 0)[0], smp[0x0D], smp[0x10]
            pan = min(max(64 + pan1 + smp_pan + cpan - 0xC0, 0), 127)
            x = 127 * SEQ_VOL * expr * cvol >> 14       # bankVol * seqVol * expression * channel volume
            x = x * v * smp_vol >> 14
            x = x * CHAN_WORD >> 7
            if pan < 64:
                l, r = x, pan * 2 * x >> 7
            elif pan == 64:
                l = r = x
            else:
                l, r = (64 - (pan & 63)) * 2 * x >> 7, x
            l, r = l * vel >> 7, r * vel >> 7          # velocity (curve 0 = linear)
            out.append((vag, l * gl >> 7, r * gr >> 7))
    return out


def note_pitch(bank, prog, note, vag, extra=0):
    p = bank.program(prog)
    for s in p['splits']:
        if s['low'] <= note <= s['high']:
            for si in bank.sset_samples(s['sset']):
                info = bank.smpl_info(si)
                if info['vag'] != vag:
                    continue
                kf = (note - s['kf_center']) * s['kf_pitch']
                sv = note * 128 + p['detune'] + s['detune'] + kf + extra
                na = (sv >> 7) + p['transpose'] + s['transpose']
                return ps2pitch.voice_pitch(bank.vagi[vag][1], ps2pitch.note2pitch(info['base_note'], info['detune'],
                                                                                    na & 0xFFFF, sv & 0x7F))


def gauss_table():
    """SPU2 4-tap Gaussian interpolation table [256][4] (generator by Near after nocash's PSX-SPX description;
    PCSX2 SPU2/interpolate_table.h uses the same table; 0x7F80 = sum of each row)."""
    n = np.arange(512)
    k = 0.5 + n
    r = np.sin(np.pi * k * 2.048 / 1024) * ((np.cos(np.pi * k * 2 / 1023) - 1) * 0.5 + (np.cos(np.pi * k * 4 / 1023) - 1) * 0.08 + 1) / k
    table = np.empty(512)
    table[511 - n] = r
    table *= 0x7F80 * 128 / table.sum()
    out = np.zeros((256, 4), np.int64)
    for ph in range(256):
        t = [table[ph], table[ph + 256], table[511 - ph], table[255 - ph]]
        diff = (sum(t) - 0x7F80) / 4
        out[255 - ph] = [int(np.floor(x - diff + 0.5)) if x - diff >= 0 else -int(np.floor(-(x - diff) + 0.5)) for x in t]
    return out


GAUSS = gauss_table()


_GRID = None


def gauss_response(n):
    """|H| of the SPU2 Gaussian interpolation on the rfft bins of an n-sample signal (cycles per *source* sample):
    the 4-tap kernel as a continuous impulse response g(d), d in [0, 4) samples, at 1/256 resolution; evaluated
    once on a 16,385-point grid over 0..0.5 and interpolated (smooth response)."""
    global _GRID
    if _GRID is None:
        t = GAUSS.astype(np.float64) / 32768
        k = np.arange(1024)
        g = t[k % 256, 3 - k // 256]
        f = np.linspace(0, 0.5, 16385)
        _GRID = (f, np.abs(np.exp(-2j * np.pi * np.outer(f, k / 256.0)) @ g) / 256)
    return np.interp(np.fft.rfftfreq(n), *_GRID)


def gauss_filter(pcm, loop_start=None):
    """Apply the SPU2's Gaussian-interpolation low-pass to a sample at its own rate (one-shot: zero-padded; looped:
    the loop body is filtered as the periodic signal the voice plays). Returns float64 in the input's scale."""
    x = np.asarray(pcm, np.float64)
    if loop_start is None:
        m = 2 * len(x)
        return np.fft.irfft(np.fft.rfft(x, m) * gauss_response(m), m)[:len(x)]
    body = x[loop_start:]
    intro = x[:loop_start]
    ext = np.concatenate([intro, body, body, body])
    m = 2 * len(ext)
    y = np.fft.irfft(np.fft.rfft(ext, m) * gauss_response(m), m)[:len(ext)]
    return np.concatenate([y[:loop_start], y[loop_start + len(body):loop_start + 2 * len(body)]])


def adsr(bank, vag):
    return bake.sample_record(bank, vag)


def schedule(bank, tv, k, passes=1, level=(127, 127)):
    """Voice list [(on48, off48 or None, vag, pitch reg, VOLL, VOLR)] for `passes` repetitions, and the period in
    48 kHz samples (time of tick <length>)."""
    calls, length = tick_calls(k)
    per = call_time(calls[0][length]) - call_time(calls[0][0])
    voices = []
    for rep in range(passes):
        base = rep * per
        for t in range(len(k.tracks)):
            ch, prog, expr, cvol, cpan = 0, {}, {}, {}, {}
            last, sounding = None, {}
            for tick, kind, a, b in k.events(t):
                now = base + call_time(calls[t][tick]) - call_time(calls[0][0])
                if kind == 'cmd':
                    if a == 0x46: ch = b
                    elif a == 0x49: prog[ch] = b
                    elif a == 0x0B: expr[ch] = b
                    elif a == 0x07: cvol[ch] = b
                    elif a == 0x0A: cpan[ch] = b
                    elif a in (0x4A, 0x4B) and last is not None:
                        for v in sounding.pop(last, []):
                            v[1] = now
                    continue
                key = (ch, a)
                if b == 0:
                    for v in sounding.pop(key, []):
                        v[1] = now
                    continue
                last = key
                p = prog.get(ch, 0)
                for vag, l, r in voice_gain(bank, p, a, b, tv, expr.get(ch, DEFAULT_EXPR), cvol.get(ch, DEFAULT_CHAN_VOL),
                                            cpan.get(ch, 64), *level):
                    v = [now, None, vag, note_pitch(bank, p, a, vag), l, r]
                    voices.append(v)
                    sounding.setdefault(key, []).append(v)
    return voices, per


def play_voice(bank, vag, reg, on, off, n48):
    """Voice output (float32, gain 1) from sample `on`: 12-bit pitch counter, linear interpolation, ADPCM loop,
    envelope with key-off at `off`."""
    _, pcm, ls = bank.sample(vag)
    f = bank.bd[bank.bd_base + bank.vagi[vag][0]:]
    looped = False
    p = 0
    while True:
        if f[p + 1] & 1:
            looped = bool(f[p + 1] & 2)
            break
        p += 16
    m = n48 - on
    if m <= 0:
        return None
    sp = np.arange(m, dtype=np.int64) * min(reg, 0x3FFF)          # SPU2 pitch counter, 12-bit fraction
    i = sp >> 12
    if not (looped and ls is not None):
        i = i[i < len(pcm)]                                         # one-shot: the voice stops at the end flag
        if len(i) == 0:
            return None
    phase = (sp[:len(i)] & 0xFF0) >> 4
    pcm = pcm.astype(np.int64)
    x = np.zeros(len(i), np.int64)
    for j in range(4):                                              # taps: samples i-3 .. i (decode FIFO)
        n = i - 3 + j
        if looped and ls is not None:
            n = np.where(n >= ls, ls + np.mod(n - ls, len(pcm) - ls), n)
        x += (GAUSS[phase, j] * np.where(n >= 0, pcm[np.maximum(n, 0)], 0)) >> 15
    x = x.astype(np.float32) / 32768
    a1, a2 = adsr(bank, vag)
    env = bake.envelope(a1, a2, len(x), None if off is None else max(0, int(round(off)) - on))
    return x * env


def render(bank, tv, k, looped, level=(127, 127)):
    """(left, right) float32 at 48 kHz. Looped: exactly one steady-state period (second pass, tails of the first
    included). One-shot: until every voice has ended (looped samples are released at the sequence end)."""
    voices, per = schedule(bank, tv, k, 2 if looped else 1, level)
    if looped:
        n48 = int(round(2 * per)) + 1
    else:
        end = max(v[0] for v in voices) if voices else 0
        for v in voices:
            if v[1] is None:
                v[1] = per                              # still sounding at the end of the sequence
        n48 = int(per + 48000 * 30)
    left, right = np.zeros(n48, np.float32), np.zeros(n48, np.float32)
    last = 0
    for on, off, vag, reg, l, r in voices:
        s = int(round(on))
        x = play_voice(bank, vag, reg, s, off if off is not None else None, n48)
        if x is None:
            continue
        nz = np.flatnonzero(x)
        if len(nz) == 0:
            continue
        x = x[:nz[-1] + 1]
        left[s:s + len(x)] += x * (l / 0x4000)
        right[s:s + len(x)] += x * (r / 0x4000)
        last = max(last, s + len(x))
    if looped:
        a, b = int(round(per)), int(round(2 * per))
        return left[a:b], right[a:b]
    return left[:last], right[:last]


def resample(x, n):
    """Band-limited resampling to n samples (FFT; treats the signal as periodic, which a loop is)."""
    if n == len(x):
        return x
    X = np.fft.rfft(x)
    m = n // 2 + 1
    Y = np.zeros(m, complex)
    Y[:min(m, len(X))] = X[:min(m, len(X))]
    return (np.fft.irfft(Y, n) * (n / len(x))).astype(np.float32)


def bake_seq(bank, tv, k, looped, limit=0xEE800, level=(127, 127)):
    """(rate, channels, int16 PCM bytes, notes) for one tmid slot: rendered at 48 kHz, mono when L == R, resampled
    (band-limited) to the highest rate whose WAV fits `limit` bytes (the PC's sd.afs buffer, 0xEE800)."""
    left, right = render(bank, tv, k, looped, level)
    stereo = not np.array_equal(left, right)
    nch = 2 if stereo else 1
    fit = (limit - 44) // (2 * nch)
    n48 = len(left)
    notes = []
    if n48 <= fit:
        n, rate = n48, 48000
    else:
        n = fit
        rate = int(48000 * n / n48)
        n = int(n48 * rate / 48000)
        if looped:
            left, right = resample(left, n), resample(right, n)
        else:
            pad = n48 // 8
            m = int((n48 + pad) * rate / 48000)
            left = resample(np.append(left, np.zeros(pad, np.float32)), m)[:n]
            right = resample(np.append(right, np.zeros(pad, np.float32)), m)[:n]
        notes.append('resampled to %d Hz to fit the sd.afs buffer' % rate)
    peak = max(np.abs(left).max(), np.abs(right).max()) if n else 0
    if peak > 1:
        notes.append('clipped (peak %.2f)' % peak)
    data = np.stack([left, right], 1) if stereo else left
    return rate, nch, np.clip(np.round(data * 32767), -32768, 32767).astype('<i2').tobytes(), notes


# ------------------------------------------------------------------ radio static (sequence 11052)
# sh3.exe slots 355-358 = 11052's channels 0-3 Each channel holds two looped notes for
# 1.9 M ticks; the game sets each channel's level (monster distance, radio volume setting) and sweeps the bend; the
# baked WAV is the resting state: full level, bend 0 (-1 semitone with bend range 1).
RADIO_ID = 11052
RADIO_SLOTS = {355: 1, 356: 2, 357: 3, 358: 4}       # slot -> 11052 track (channel 0..3)
LFO_UPDATE = 1079            # 48 kHz samples between voice updates (pitch rewrites) [measured, a PS2 capture]
RADIO_BEND = -128            # game bend 0 with a 1-semitone range: -1 semitone [measured]
# random-LFO table start per voice (voice-slot history in the driver; values as captured from the PS2)
RADIO_PHASE = {(1, 0): 28, (1, 1): 248, (2, 0): 98, (2, 1): 252, (3, 0): 0, (3, 1): 0, (4, 0): 0, (4, 1): 0}
RADIO_ACC = {(2, 1): -23}    # voice 2 of channel 1 updated one step behind its partner in the capture


def lfo_table(iso):
    """LIBSMF2's 256 signed random bytes at module data 0x15FA0 (voice_random_lfo, 0x86F8)."""
    d = iso.read('IOP/LIBSMF2.IRX')
    phoff, = struct.unpack_from('<I', d, 0x1c); phn, = struct.unpack_from('<H', d, 0x2c)
    for i in range(phn):
        t, off, va, pa, fs, ms = struct.unpack_from('<6I', d, phoff + 32 * i)
        if t == 1 and va <= 0x15FA0 < va + fs:
            return [x - 256 if x > 127 else x for x in d[off + 0x15FA0 - va:off + 0x15FA0 - va + 256]]
    raise ValueError('LIBSMF2 random table not found')


def random_lfo(table, speed, amp, phase, n, acc=0):
    """Per-update offsets (1/128 semitone) of LIBSMF2 voice_random_lfo: acc += speed; on acc > 0x7E (or speed
    0x7F): acc &= 0x7F, offset = tz(table[phase++] * amp, 4)."""
    out, off = np.zeros(n, np.int64), 0
    for i in range(n):
        if speed:
            acc += speed
            if acc > 0x7E or speed == 0x7F:
                acc &= 0x7F
                off = ps2vol.tz(table[phase & 0xFF] * amp, 4)
                phase += 1
        out[i] = off
    return out


def play_voice_lfo(bank, vag, regs, n48):
    """Looped voice whose pitch register changes every LFO_UPDATE samples (regs = one value per update)."""
    _, pcm, ls = bank.sample(vag)
    pitch = np.repeat(np.minimum(np.asarray(regs, np.int64), 0x3FFF), LFO_UPDATE)[:n48]
    sp = np.concatenate([[0], np.cumsum(pitch)[:-1]])
    i = sp >> 12
    phase = (sp & 0xFF0) >> 4
    pcm = pcm.astype(np.int64)
    x = np.zeros(len(i), np.int64)
    for j in range(4):
        m = i - 3 + j
        if ls is not None:
            m = np.where(m >= ls, ls + np.mod(m - ls, len(pcm) - ls), m)
        ok = (m >= 0) & (m < len(pcm))
        x += (GAUSS[phase, j] * np.where(ok, pcm[np.clip(m, 0, len(pcm) - 1)], 0)) >> 15
    a1, a2 = adsr(bank, vag)
    return x.astype(np.float32) / 32768 * bake.envelope(a1, a2, len(x))


def render_radio(bank, table, tv, k, track, seconds=30, fade=2048, lead=4800):
    """One radio channel at full level as a seamless loop (float32 mono, 48 kHz): rendered past the attack, then
    the head is crossfaded with what follows the end, so the loop seam continues the waveform."""
    ev = list(k.events(track))
    ctl = {a: b for tick, kind, a, b in ev if kind == 'cmd'}
    notes = [(a, b) for tick, kind, a, b in ev if kind == 'note' and b]
    speed, amp = ctl.get(0x0D, 0), ctl.get(0x0E, 0)
    if ctl.get(0x1F, 0) != 0:
        speed = 0      # LFO target 1/2 (volume / vibrato depth) instead of pitch; vibrato rate stays 0 (reset)
    L = int(seconds * 48000)
    n = lead + L + fade
    ups = n // LFO_UPDATE + 2
    out = np.zeros(n, np.float32)
    prog = ctl.get(0x49, 0)
    for vi, (note, vel) in enumerate(notes):
        for vag, l, r in voice_gain(bank, prog, note, vel, tv, ctl.get(0x0B, DEFAULT_EXPR),
                                    ctl.get(0x07, DEFAULT_CHAN_VOL), ctl.get(0x0A, 64)):
            offs = random_lfo(table, speed, amp, RADIO_PHASE.get((track, vi), 0), ups, RADIO_ACC.get((track, vi), 0))
            regs = [note_pitch(bank, prog, note, vag, RADIO_BEND + int(o)) for o in offs]
            out += play_voice_lfo(bank, vag, regs, n) * (l / 0x4000)
    seg = out[lead:]
    loop = seg[:L].copy()
    w = np.linspace(0, 1, fade, endpoint=False, dtype=np.float32)
    loop[:fade] = seg[:fade] * w + seg[L:L + fade] * (1 - w)
    return loop
