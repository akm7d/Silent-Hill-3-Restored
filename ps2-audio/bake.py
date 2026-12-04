"""Bake PS2-correct sound effects for the PC sd.afs from the user's own SLUS-20622 ISO.

Writes a pack in the layout sh3_audio_install.py installs (`<out>/FEmulator/AFS/sd.afs/<slot>.wav`), so:
    bake.py <ps2 iso> <out dir> [--sound-buffer]
    sh3_audio_install.py install --game <SH3 folder> --pack <out dir>
Single-sound (`tvag`) and sequence (`tmid`, seqrender.py) slots are baked; the rest keep the PC original.
Per tvag slot (PLAYBACK_SPEC.md):
  * PS2 ADPCM decoded, then filtered with the SPU2 Gaussian-interpolation response (seqrender.gauss_filter);
    WAV rate = the PS2 pitch-register rate `ps2_rate` (exact, no resampling);
  * gain = VOLL/VOLR at game level 127 (`ps2vol.py`) / 0x4000, stereo when a voice is panned (L != R);
  * envelope = SPU2 attack/decay/sustain (PCSX2 SPU2/ADSR.cpp rules, 48 kHz steps), ADSR1 | 0x8000 as LIBSMF2 sets it;
  * looped slots (PC loop table sh3.exe 0x4EE200 = the PS2 loop flags): only the loop body [loop start, end] is
    written, because DirectSound repeats the whole buffer;
  * several voices: mixed; voices at other rates are resampled (linear) to the highest voice rate.
tmid slots: rendered at 48 kHz by seqrender.bake_seq (one steady-state loop period for looped slots), resampled
to the highest rate that fits the sd.afs buffer. Skipped: other slots without a tvag sample. Needs numpy.
"""
import csv, os, struct, sys, wave
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sh3_slots, ps2vol

HERE = os.path.dirname(os.path.abspath(__file__))
SD_WAV_LIMIT = 0xEE800              # the game reads floor(size/2048)+1 sectors: a WAV must be smaller than this
SD_WAV_LIMIT_PATCHED = 0x800000    # sh3_audio_install.py --sound-buffer
SKIP = set()   # 300, 330-332: code alignment proves the numbering; the PC WAVs there held wrong recordings
# sh3.exe 0x4EE200: slots the PC plays as looping buffers (decoded from its jump tables)
PC_LOOPED = {77, 89, 90, 143, 145, 158, 174, 182, 186, 187, 189, 191, 194, 196, 199, 210, 219, 222, 223, 227, 231,
             232, 233, 235, 238, 240, 242, 243, 246, 251, 252, 255, 263, 266, 267, 274, 275, 276, 280, 281, 282, 285,
             290, 304, 307, 309, 311, 325, 326, 327, 336, 340, 342, 344, 349, 350, 359, 360}


def envelope(adsr1, adsr2, n48, koff=None):
    """SPU2 envelope for n48 output samples at 48 kHz, as floats 0..1: attack, decay, sustain, and from sample index
    `koff` on (key-off) the release phase (ADSR2 bits 0-4 rate, bit 5 exponential), same step rules as decay."""
    adsr1 |= 0x8000                                    # LIBSMF2 forces exponential attack (PLAYBACK_SPEC.md)
    sl, dshift = adsr1 & 0xF, (adsr1 >> 4) & 0xF
    astep, ashift, aexp = (adsr1 >> 8) & 3, (adsr1 >> 10) & 0x1F, adsr1 >> 15
    sstep, sshift, sdir, sexp = (adsr2 >> 6) & 3, (adsr2 >> 8) & 0x1F, (adsr2 >> 14) & 1, adsr2 >> 15
    ssus = 7 - sstep
    phases = [(False, aexp, ashift, 7 - astep, 0x7FFF), (True, 1, dshift, -8, (sl + 1) << 11),
              (bool(sdir), sexp, sshift, ~ssus if sdir else ssus, 0), (True, (adsr2 >> 5) & 1, adsr2 & 0x1F, -8, 0)]
    out = np.zeros(n48, np.float32)
    phase, value, counter = 0, 0, 0
    i = 0
    while i < n48:
        if i == koff:
            phase = 3
        decr, exp, shift, step, target = phases[phase]
        cinc = 0x8000 >> max(0, shift - 11)
        linc = step << max(0, 11 - shift)
        if exp:
            if not decr and value > 0x6000:
                cinc >>= 2
            if decr:
                linc = int(np.int16((linc * value) >> 15))
        counter += max(1, cinc)
        if counter >= 0x8000:
            counter = 0
            value = min(max(value + linc, 0), 0x7FFF)
        if phase < 2 and ((not decr and value >= target) or (decr and value <= target)):
            phase += 1
        out[i] = value / 0x7FFF
        i += 1
        if phase == 2 and not sdir and value == 0x7FFF:
            end = n48 if koff is None or koff < i else min(n48, koff)
            out[i:end] = 1.0                           # sustain rising/held at full level: constant until key-off
            i = end
        elif phase == 3 and value == 0:
            break                                      # released to silence (rest stays 0)
    return out


def frames(bank, vag):
    """(pcm float32, loop start sample or None) — loop start only when the sample repeats (end flag 3)."""
    o = bank.bd_base + bank.vagi[vag][0]
    p, n, ls = o, 0, None
    while True:
        f = bank.bd[p + 1]
        if f & 4 and ls is None:
            ls = n
        n += 28
        p += 16
        if f & 1:
            loops = bool(f & 2)
            break
    _, pcm, _ = bank.sample(vag)
    return pcm.astype(np.float32) / 32768, (ls or 0) if loops else None


def sample_record(bank, vag):
    for s in bank.smpl:
        if struct.unpack_from('<H', s, 0)[0] == vag:
            return struct.unpack_from('<HH', s, 0x12)
    return 0x00FF, 0x1FCC


def resample(x, src, dst):
    if src == dst:
        return x
    t = np.arange(int(len(x) * dst / src)) * (src / dst)
    return np.interp(t, np.arange(len(x)), x).astype(np.float32)


INTRO_MIN = 2000        # PS2 loop intros longer than this (samples) are kept, with the plugin streaming the loop
MULTI_LOOP_S = 20.0     # loop region for looped slots whose voices loop with different periods
SEAM = 2400             # crossfade at the loop seam (samples at the WAV rate) when the voices' phases jump


def bake_slot(banks, row, looped, keep_intro=False):
    """(rate, channels, pcm16 bytes, resampled, notes, loop_start). Looped slots: one voice -> its exact loop body;
    several voices (different periods) -> a MULTI_LOOP_S region with every voice looping at its own pitch and a
    crossfaded seam. keep_intro: when the PS2 intro is longer than INTRO_MIN, the WAV is intro + loop region and
    loop_start (frames) marks where the loop begins (the dsound plugin streams the loop; SH3PS2Loops.txt)."""
    bank = banks['SD.BIN' if row['bank'] == 'common' else row['bank']]
    vags = [int(v) for v in row['vag'].split(';')]
    rates = [float(r) for r in row['ps2_rate'].split(';')]
    vl = [int(v) for v in row['ps2_voll'].split(';')]
    vr = [int(v) for v in row['ps2_volr'].split(';')]
    out_rate = max(rates)
    voices, notes = [], []
    import seqrender
    for vag, rate, l, r in zip(vags, rates, vl, vr):
        pcm, ls = frames(bank, vag)
        pcm = seqrender.gauss_filter(pcm, ls).astype(np.float32)   # SPU2 Gaussian interpolation low-pass [measured]
        a1, a2 = sample_record(bank, vag)
        env48 = envelope(a1, a2, int(len(pcm) * 48000 / rate) + 2)
        pos = np.minimum((np.arange(len(pcm)) * 48000 / rate).astype(int), len(env48) - 1)
        env = env48[pos]
        if looped and ls is not None and env[ls:].min() < env[-1] * 0.999:
            notes.append('envelope still changing inside the loop')
        if looped and ls is None:
            notes.append('PC loops it, PS2 sample has no loop flag')
        elif not looped and ls is not None:
            notes.append('PS2 sample loops, PC plays it once')
        voices.append((pcm * env, ls, rate, l / 0x4000, r / 0x4000))
    loop_start = 0
    looping = [v for v in voices if v[1] is not None]
    if looped and looping:
        intro = max(v[1] / v[2] for v in looping)                  # seconds until every voice is in its loop
        keep = keep_intro and intro * out_rate > INTRO_MIN
        if len(voices) == 1:
            x, ls, rate, gl, gr = voices[0]
            body = resample(x[ls:], rate, out_rate)
            head = resample(x[:ls], rate, out_rate) if keep else np.zeros(0, np.float32)
            loop_start = len(head)
            chans = [(np.concatenate([head, body]), gl, gr)]
        else:
            n_loop = int(MULTI_LOOP_S * out_rate)
            start = int(round(intro * out_rate))
            total = start + n_loop + SEAM
            chans = []
            for x, ls, rate, gl, gr in voices:
                if ls is None:
                    y = resample(x, rate, out_rate)
                else:
                    reps = int(np.ceil((total / out_rate * rate - ls) / (len(x) - ls))) + 1
                    y = resample(np.concatenate([x[:ls]] + [x[ls:]] * reps), rate, out_rate)
                y = np.concatenate([y, np.zeros(max(0, total - len(y)), np.float32)])[:total]
                loop = y[start:start + n_loop].copy()
                w = np.linspace(0, 1, SEAM, endpoint=False, dtype=np.float32)
                loop[:SEAM] = loop[:SEAM] * w + y[start + n_loop:start + n_loop + SEAM] * (1 - w)
                head = y[:start] if keep else np.zeros(0, np.float32)
                chans.append((np.concatenate([head, loop]), gl, gr))
            loop_start = start if keep else 0
            notes.append('voices loop with different periods: %.0f s loop region, crossfaded seam' % MULTI_LOOP_S)
        if keep:
            notes.append('intro kept (%.2f s); loop starts at frame %d' % (intro, loop_start))
        elif intro * out_rate > INTRO_MIN:
            notes.append('intro dropped (%.2f s)' % intro)
    else:
        chans = [(resample(x, rate, out_rate), gl, gr) for x, ls, rate, gl, gr in voices]
    n = max(len(c[0]) for c in chans)
    left, right = np.zeros(n, np.float32), np.zeros(n, np.float32)
    for x, gl, gr in chans:
        left[:len(x)] += x * gl
        right[:len(x)] += x * gr
    stereo = not np.array_equal(left, right)
    peak = max(np.abs(left).max(), np.abs(right).max())
    if peak > 1:
        notes.append('clipped (peak %.2f)' % peak)
    data = np.stack([left, right], 1) if stereo else left
    pcm16 = np.clip(np.round(data * 32767), -32768, 32767).astype('<i2')
    return round(out_rate), (2 if stereo else 1), pcm16.tobytes(), len(set(rates)) > 1, notes, loop_start


def write_wav(path, rate, nch, data):
    with wave.open(path, 'wb') as w:
        w.setnchannels(nch)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(data)


def seq_bank(row):
    """Bank whose .td and samples a tmid slot is rendered from (SEQ_BANK override, else slotlist's bank)."""
    return SEQ_BANK.get(int(row['se_id']), 'SD.BIN' if row['bank'] == 'common' else row['bank'])


# tmid ids whose data differs between area banks: c_ckn's 17021 is a different sequence (tv 100, step 0x4D 13) and is
# the one the PC slot follows (envelope r 0.63 vs 0.46) and the PS2 played in a PS2 capture; 17020/17024 are the same
# sequence in both, rendered from c_ckn's samples as captured.
SEQ_BANK = {17020: 'c_ckn', 17021: 'c_ckn', 17024: 'c_ckn'}

# PC loop continuations [code]: sh3.exe 0x4EE8C0 starts slot 0x167 (359, looped) when slot 0x148 (328, 17122) ends.
# 17122's PS2 sample loops after an intro, so 359 = that sample's loop body (the reference pack's 359 is the same
# data bit-exact; the PC original matches it, r 0.78). 328 stays the whole sample played once: intro + one loop
# body, then 359 repeats the body, which is exactly the PS2's playback.
LOOP_CONTINUATION = {359: 328}


def main(iso, out, slots_csv=os.path.join(HERE, 'slotlist.csv'), limit=SD_WAV_LIMIT, keep_intros=False):
    import iso9660, seqrender
    banks, _ = sh3_slots.load(iso)
    isoobj = iso9660.Iso(iso)
    tabs = seqrender.tables(isoobj)
    radio_table = seqrender.lfo_table(isoobj)
    _, radio_tv, radio_seq = seqrender.find_seq({'SD.BIN': tabs['SD.BIN']}, seqrender.RADIO_ID)
    folder = os.path.join(out, 'FEmulator', 'AFS', 'sd.afs')
    os.makedirs(folder, exist_ok=True)
    report, loops = [], []
    rows = {int(r['slot']): r for r in csv.DictReader(open(slots_csv))}
    for row in rows.values():
        slot = int(row['slot'])
        if slot in LOOP_CONTINUATION:
            row = dict(rows[LOOP_CONTINUATION[slot]], slot=str(slot), type='continuation')
        if slot in SKIP:
            continue
        if slot in seqrender.RADIO_SLOTS:          # radio static = 11052's channels
            secs = min(30, (limit - 45) // 2 / 48000)
            x = seqrender.render_radio(banks['SD.BIN'], radio_table, radio_tv, radio_seq,
                                       seqrender.RADIO_SLOTS[slot], secs)
            rate, nch, resampled = 48000, 1, False
            data = np.clip(np.round(x * 32767), -32768, 32767).astype('<i2').tobytes()
            notes = ['radio channel %d of 11052, %.1f s loop' % (seqrender.RADIO_SLOTS[slot] - 1, secs)]
            row = dict(row, se_id=str(seqrender.RADIO_ID))
        elif row['type'] == 'tmid':
            name = seq_bank(row)
            _, tv, k = seqrender.find_seq({name: tabs[name]}, int(row['se_id']))
            rate, nch, data, notes = seqrender.bake_seq(banks[name], tv, k, slot in PC_LOOPED, limit - 1)
            resampled = rate != 48000
        elif row['type'] == 'continuation':
            rate, nch, data, resampled, notes, _ = bake_slot(banks, row, True)
            notes.insert(0, 'loop body of slot %d' % LOOP_CONTINUATION[slot])
        elif row['type'] != 'tvag' or not row['vag']:
            continue
        else:
            rate, nch, data, resampled, notes, loop_start = bake_slot(banks, row, slot in PC_LOOPED, keep_intros)
            if loop_start:
                loops.append((slot, loop_start))
        if 44 + len(data) >= limit:
            notes.append('over the sd.afs buffer, not written')
        else:
            write_wav(os.path.join(folder, '%d.wav' % slot), rate, nch, data)
        report.append((slot, row['se_id'], rate, nch, round(len(data) / 2 / nch / rate, 3), resampled, '; '.join(notes)))
    if loops:   # read by the dsound plugin (copied to the game folder): slot, first frame of the loop
        with open(os.path.join(out, 'SH3PS2Loops.txt'), 'w') as f:
            f.write('# slot loop_start_frame (PS2 loop intros; the SH3 dsound plugin streams the loop)\n')
            f.writelines('%d %d\n' % sl for sl in loops)
    with open(os.path.join(out, 'bake_report.csv'), 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['slot', 'se_id', 'rate', 'channels', 'seconds', 'resampled', 'notes'])
        w.writerows(report)
    print('baked', len(report), 'slots into', folder)


if __name__ == '__main__':
    flags = {'--sound-buffer', '--keep-intros'}
    main(*[a for a in sys.argv[1:] if a not in flags][:3], limit=SD_WAV_LIMIT_PATCHED if '--sound-buffer' in sys.argv
         else SD_WAV_LIMIT, keep_intros='--keep-intros' in sys.argv)
