"""PS2 Silent Hill 3 movie audio (SLUS-20622, MV0.MFA data/movie/*.pss) as 48 kHz stereo PCM, lined up with a PC movie.

A .pss is an MPEG-2 program stream; the audio is private stream 1 (0xBD) with a 4-byte sub-stream header
(0xFF, 0xA0, 0, 0). Its payload starts with "SShd" {u32 size 0x18, u32 type (1 = 16-bit PCM), u32 rate,
u32 channels, u32 interleave, ...} then "SSbd" {u32 size} and the samples, channels interleaved in blocks of
`interleave` bytes. The PC movies carry the same mix as MPEG audio layer II (measured: r 0.987, gain 1.004 on
henshin). Decoded, the PC audio is 481 samples late: that is the MPEG layer II decoder delay, which our own MP2 encode
adds again, so the PCM is shifted by (measured lag + 481) = 0 for henshin.
"""
import os
import struct
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', '..', 'ps2-audio'))
import iso9660  # noqa: E402
import mfa  # noqa: E402


def pss(iso_path, name):
    iso = iso9660.Iso(iso_path)
    head = iso.read('MV0.MFA', 0, 0x10000)
    for n, off, size in mfa.entries(head, chain=False):
        if n == f'data/movie/{name}.pss':
            return iso.read('MV0.MFA', off, size)
    raise KeyError(name)


def pcm(data):
    """(samples [n, channels] int16, rate) from a .pss."""
    i, pay = 0, bytearray()
    while i < len(data) - 4:
        if data[i:i + 3] != b'\0\0\1':
            i += 1
            continue
        sid = data[i + 3]
        if sid == 0xBA:
            i += 14 + (data[i + 13] & 7)
            continue
        if sid == 0xB9:
            break
        n = struct.unpack_from('>H', data, i + 4)[0]
        if sid == 0xBD:
            hl = data[i + 8]
            pay += data[i + 9 + hl + 4:i + 6 + n]
        i += 6 + n
    assert pay[:4] == b'SShd', 'no PS2 audio header'
    typ, rate, ch, il = struct.unpack_from('<4I', pay, 8)
    assert typ == 1 and pay[32:36] == b'SSbd', 'unsupported PS2 movie audio'
    size = struct.unpack_from('<I', pay, 36)[0]
    body = bytes(pay[40:40 + size])
    nb = len(body) // (il * ch)
    a = np.frombuffer(body[:nb * il * ch], '<i2').reshape(nb, ch, il // 2).transpose(0, 2, 1).reshape(-1, ch)
    return a, rate


def align(ps2, pc, search=48000, codec_delay=481):
    """Shift ps2 [n, 2] so that, once MP2-encoded, it plays in step with pc (decoded PC audio [m, 2])."""
    m = min(len(ps2), len(pc), 10 * 48000)
    x, y = ps2[:m, 0].astype(float), pc[:m, 0].astype(float)
    c = np.fft.irfft(np.fft.rfft(x, 2 * m) * np.conj(np.fft.rfft(y, 2 * m)))
    c = np.concatenate([c[-search:], c[:search]])
    lag = int(np.argmax(c)) - search + codec_delay   # ps2[t + lag] ~ pc[t] before the codec delay
    out = np.zeros((len(pc), ps2.shape[1]), np.int16)
    src = ps2[max(0, lag):]
    dst = out[max(0, -lag):]
    k = min(len(src), len(dst))
    dst[:k] = src[:k]
    return out, lag
