"""Sony PS2 HD/BD sound banks as used by Silent Hill 3, plus PS-ADPCM decoding.

HD chunks (all 'IECS' + reversed tag): Vers, Head, Vagi (sample offsets in BD + rate), Smpl (per-sample base
note / detune / ADSR), Sset (sample sets), Prog (programs with key splits).
"""
import struct
import numpy as np

_COEF = [(0.0, 0.0), (60 / 64, 0.0), (115 / 64, -52 / 64), (98 / 64, -55 / 64), (122 / 64, -60 / 64)]


def decode_adpcm(bd, start):
    """Decode one PS-ADPCM sample starting at `start`, up to its end flag. Returns (int16 array, loop_start or None)."""
    out = []
    h1 = h2 = 0.0
    p, loop_start, n = start, None, 0
    while p + 16 <= len(bd):
        pred, flags = bd[p], bd[p + 1]
        shift, filt = pred & 15, (pred >> 4) & 7
        f0, f1 = _COEF[filt] if filt < 5 else (0.0, 0.0)
        if flags & 4 and loop_start is None:
            loop_start = n
        for byte in bd[p + 2:p + 16]:
            for nib in (byte & 15, byte >> 4):
                v = nib - 16 if nib >= 8 else nib
                v = ((v << 12) >> shift if shift <= 12 else 0) + h1 * f0 + h2 * f1
                h2, h1 = h1, v
                out.append(v)
                n += 1
        p += 16
        if flags & 1:
            break
    return np.clip(np.round(out), -32768, 32767).astype(np.int16), loop_start


def _chunk(hd, off):
    size, maxi = struct.unpack_from('<Ii', hd, off + 8)
    if maxi < 0:
        return []
    return [off + o for o in struct.unpack_from('<%di' % (maxi + 1), hd, off + 16)]


class Bank:
    """hd: bytes of the HD; bd: bytes of the BD; bd_base: offset in `bd` that Vagi offsets are relative to."""

    def __init__(self, name, hd, bd, bd_base=0):
        self.name, self.hd, self.bd, self.bd_base = name, hd, bd, bd_base
        # Head chunk at 0x10: tag, chunk size, hd size, bd size, then Prog/Sset/Smpl/Vagi chunk offsets
        _, self.hd_size, self.bd_size, self.prog_off, self.sset_off, self.smpl_off, self.vagi_off = \
            struct.unpack_from('<7I', hd, 0x18)
        self.vagi = [struct.unpack_from('<IHB', hd, e) for e in _chunk(hd, self.vagi_off)]
        self.smpl = [hd[e:e + 42] for e in _chunk(hd, self.smpl_off)] if self.smpl_off != 0xFFFFFFFF else []
        self.sset = [hd[e:e + 64] for e in _chunk(hd, self.sset_off)] if self.sset_off != 0xFFFFFFFF else []
        self.prog = [e for e in _chunk(hd, self.prog_off)] if self.prog_off != 0xFFFFFFFF else []

    def sample(self, k):
        off, rate, loop = self.vagi[k]
        pcm, loop_start = decode_adpcm(self.bd, self.bd_base + off)
        return rate, pcm, loop_start

    # --- programs -> splits -> sample sets -> samples
    def smpl_info(self, i):
        s = self.smpl[i]
        return {'vag': struct.unpack_from('<H', s, 0)[0], 'base_note': s[11], 'detune': s[12], 'pan': s[13]}

    def sset_samples(self, i):
        s = self.sset[i]
        n = s[3]
        return list(struct.unpack_from('<%dH' % n, s, 4))

    def program(self, p):
        o = self.prog[p]
        hd = self.hd
        size, nsplit, block = struct.unpack_from('<IBB', hd, o)
        prog = {'volume': hd[o + 6], 'pan': hd[o + 7], 'transpose': struct.unpack_from('<b', hd, o + 8)[0],
                'detune': struct.unpack_from('<b', hd, o + 9)[0], 'splits': []}
        for k in range(nsplit):
            s = o + size + k * block
            sset, low, xfade, high, num = struct.unpack_from('<HBBBB', hd, s)
            kfp, kfpc = struct.unpack_from('<bB', hd, s + 10)
            vol, pan, tr, det = struct.unpack_from('<BbbB', hd, s + 16)
            prog['splits'].append({'sset': sset, 'low': low, 'high': high, 'kf_pitch': kfp, 'kf_center': kfpc,
                                   'volume': vol, 'pan': pan, 'transpose': tr, 'detune': det})
        return prog


def global_bank(sd_bin):
    """SD.BIN: 'TYOSD' container. HD at 0x2000 (size 0x3020); Vagi offsets are relative to 0x2000+0x3020+2032."""
    hd = sd_bin[0x2000:0x5020]
    return Bank('SD.BIN', hd, sd_bin, 0x5020 + 2032)
