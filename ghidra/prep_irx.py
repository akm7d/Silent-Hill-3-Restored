#!/usr/bin/env python3
"""Flatten PS2 IRX modules from the ISO into raw images at base 0 plus function-seed lists for Ghidra.

    prep_irx.py <ps2 iso> <out dir>
Writes <NAME>.bin (loadable segments at their link addresses) and <NAME>.seed ("addr name" lines: every
`addiu sp, sp, -N` prologue that follows a `jr ra` delay slot or starts the module, and the import stubs
named lib_#index).
"""
import os, struct, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'ps2-audio'))
import iso9660


def flatten(d):
    phoff, = struct.unpack_from('<I', d, 0x1c); phn, = struct.unpack_from('<H', d, 0x2c)
    size, segs = 0, []
    for i in range(phn):
        t, off, va, pa, fs, ms = struct.unpack_from('<6I', d, phoff + 32 * i)
        if t == 1:
            segs.append((va, d[off:off + fs])); size = max(size, va + ms)
    img = bytearray(size)
    for va, b in segs:
        img[va:va + len(b)] = b
    return bytes(img)


def seeds(img):
    out, words = [], struct.unpack_from('<%dI' % (len(img) // 4), img)
    for i, w in enumerate(words):
        if w == 0x41E00000 and i + 4 < len(words):          # import table: 0x41E00000, 0, version, name[8], stubs
            lib = img[4 * i + 12:4 * i + 20].rstrip(b'\0').decode('ascii', 'replace')
            j = i + 5
            while j + 1 < len(words) and words[j] == 0x03E00008:
                out.append((4 * j, '%s_%d' % (lib, words[j + 1] & 0xFFFF))); j += 2
        if w & 0xFFFF8000 == 0x27BD8000 and (i == 0 or i >= 2 and words[i - 2] == 0x03E00008):
            out.append((4 * i, None))
    return out


if __name__ == '__main__':
    iso, dst = iso9660.Iso(sys.argv[1]), sys.argv[2]
    os.makedirs(dst, exist_ok=True)
    for name in ('LIBSMF2', 'SD_CALL', 'LIBSD'):
        img = flatten(iso.read('IOP/%s.IRX' % name))
        open(os.path.join(dst, name), 'wb').write(img)
        with open(os.path.join(dst, name + '.seed'), 'w') as f:
            for a, n in seeds(img):
                f.write('%x%s\n' % (a, ' ' + n if n else ''))
        print(name, len(img), 'bytes', len(seeds(img)), 'seeds')
