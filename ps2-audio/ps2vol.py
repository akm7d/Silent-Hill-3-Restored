"""PS2 voice volume/pan as LIBSMF2 computes it (integer path), see PLAYBACK_SPEC.md "Volume / pan".

tvag request (0x11D1C, levels L/R from the game) -> 0x3040 -> 0x33EC -> voice setup 0x535C:
  velL = (tvagVol * levelL) >> 7 (toward zero), velR likewise                         [0x11F2C-0x11FA8]
  v    = clamp((progVol * splitVol >> 7) + tz((note - split.kfAmpCtr) * split.kfAmp, 16), 0, 127)  [0x57B4]
  pan1 = clamp(progPan + splitPan + tz((note - split.kfPanCtr) * split.kfPan, 16) - 64, 0, 127)   [0x5858]
  pan  = clamp(bankPan + pan1 + samplePan - 128, 0, 127)                              [0x58D8]
  a = v * sampleVol;  pan < 64: L = a, R = pan*2a >> 7;  else L = (64 - (pan & 63))*2a >> 7, R = a  [0x594C]
  L = L * bankVol >> 7, R = R * bankVol >> 7  (mono flag: L = R = (L+R) >> 1)          [0x59C0-0x5A6C]
  VOLL = tz(L * velL, 128), VOLR = tz(R * velR, 128)                                  [0x5A70-0x5AD8]
bankVol/bankPan = LIBSMF2 data 0x17126/0x17129 + bank*28 (127/64 in every loaded bank, read from IOP memory).
"""
import struct


def tz(x, d):
    """C integer division (truncate toward zero), as the driver's `bgez; addiu d-1; sra` sequences."""
    return -((-x) // d) if x < 0 else x // d


def clamp(x):
    return 0 if x < 0 else 127 if x > 127 else x


def voice_volume(bank, prog_i, note, tvag_vol, level_l=127, level_r=127, bank_vol=127, bank_pan=64):
    """[(vag, VOLL, VOLR)] register values for a tvag (prog, note, vol) with game levels L/R."""
    hd = bank.hd
    o = bank.prog[prog_i]
    size, nsplit, block = struct.unpack_from('<IBB', hd, o)
    pvol, ppan = hd[o + 6], struct.unpack_from('<b', hd, o + 7)[0]
    vel_l, vel_r = tz(tvag_vol * level_l, 128), tz(tvag_vol * level_r, 128)
    out = []
    for k in range(nsplit):
        s = o + size + k * block
        sset, low, _, high = struct.unpack_from('<HBBB', hd, s)
        if not low <= note <= high:
            continue
        kfa, kfac, kfp, kfpc, svol, span = struct.unpack_from('<bBbBBb', hd, s + 12)
        v = clamp((pvol * svol >> 7) + tz((note - kfac) * kfa, 16))
        pan1 = clamp(ppan + span + tz((note - kfpc) * kfp, 16) - 64)
        for si in bank.sset_samples(sset):
            smp = bank.smpl[si]
            vag, smp_pan, smp_vol = struct.unpack_from('<H', smp, 0)[0], smp[0x0D], smp[0x10]
            pan = clamp(bank_pan + pan1 + smp_pan - 128)
            a = v * smp_vol
            if pan < 64:
                l, r = a, pan * 2 * a >> 7
            else:
                l, r = (64 - (pan & 63)) * 2 * a >> 7, a
            l, r = l * bank_vol >> 7, r * bank_vol >> 7
            out.append((vag, tz(l * vel_l, 128), tz(r * vel_r, 128)))
    return out
