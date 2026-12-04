"""SH3 PC movie (.000) wrapper: a 0x8000-byte header followed by an MPEG program stream XORed with a key
stream. The keys come from an LCG (x*0x5D588B65+1) seeded by the header's first word; the header's
remaining words are a checksum run of the same LCG, so a header is reused as-is from the original file.
usage: sh3movie.py decode <in.000> <out.mpg> | encode <original.000> <in.mpg> <out.000>"""
import sys
import numpy as np

HEADER = 0x8000
MUL = 0x5D588B65

def keys(header):
    words = np.frombuffer(header[:HEADER], '<u4')
    state = int(words[0])
    for _ in range(1, HEADER // 4):
        state = (state * MUL + 1) & 0xFFFFFFFF
    out = np.empty(1024, np.uint32)
    for i in range(1024):
        state = (state * MUL + 1) & 0xFFFFFFFF
        out[i] = state
    return out

def xor(payload, k):
    n = (len(payload) + 3) // 4
    buf = np.frombuffer(payload + b'\xff' * (n * 4 - len(payload)), '<u4').copy()
    buf ^= np.resize(k, n)
    return buf.tobytes()

def decode(src, dst):
    data = open(src, 'rb').read()
    mpeg = xor(data[HEADER:], keys(data))
    assert mpeg[:4] == b'\x00\x00\x01\xba', 'not an SH3 movie'
    open(dst, 'wb').write(mpeg)

def encode(original, src, dst):
    header = open(original, 'rb').read(HEADER)
    mpeg = open(src, 'rb').read()
    assert mpeg[:4] == b'\x00\x00\x01\xba', 'input is not an MPEG program stream'
    out = header + xor(mpeg, keys(header))
    assert xor(out[HEADER:], keys(header))[:len(mpeg)] == mpeg
    open(dst, 'wb').write(out)

if __name__ == '__main__':
    cmd = sys.argv[1]
    {'decode': decode, 'encode': encode}[cmd](*sys.argv[2:])
