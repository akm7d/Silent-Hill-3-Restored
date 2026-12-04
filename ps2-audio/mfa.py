"""Konami Silent Hill 3 (PS2) .MFA archive reader.

An MFA is a chain of segments. Each segment is 2048-aligned: a header area of 0x800 bytes, then its data.
Header: (first segment only) a shell-script preamble from Konami's `mfar` tool ending in 'exit\\n\\x0c\\n' and
spaces; then u32 count, u32 dataSize, u32 namesSize and count records {u32 offset, u32 unixMode (0100664),
u32 size, u32 namePointer}. Name pointers are relative to the segment start. Quirk: a record's name pointer
names the *next* record; the first record's name is the last string of the name block.
File data: segment start + 0x800 + offset. The next segment starts at segment start + 0x800 + dataSize.
Most MFAs have one segment; XBG0.MFA chains ~60 (models, then data/sound/*.hd/.bd/.td banks).
"""
import struct

MODE = 0o100664


def _name(buf, ptr):
    if not 0 <= ptr < len(buf):
        return None
    end = buf.find(b'\0', ptr, ptr + 160)
    return buf[ptr:end].decode('latin1') if end > ptr else None


def _segment(buf, start):
    """Parse the segment at `start`; return (entries, next segment start or None)."""
    i = start
    if buf[start:start + 2] == b'#!':
        i = buf.find(b'exit\n', start) + 7
        while buf[i] == 0x20:
            i += 1
    else:
        # header follows padding; records begin 12 bytes after it with mode 0100664 at +4
        for i in range(start, start + 0x100, 4):
            if struct.unpack_from('<I', buf, i + 16)[0] == MODE:
                break
    count, total, _ = struct.unpack_from('<III', buf, i)
    if not 0 < count < 4096:
        return [], None
    recs = [struct.unpack_from('<IIII', buf, i + 12 + 16 * k) for k in range(count)]
    if sum(r[1] == MODE for r in recs) < max(1, count // 2):
        return [], None
    seg = buf[start:start + 0x800]
    ptrs = [r[3] for r in recs]
    valid = [p for p in ptrs if _name(seg, p)]
    last = max(valid)
    first = _name(seg, seg.find(b'\0', last) + 1)
    names = [first] + [_name(seg, p) for p in ptrs[:-1]]
    data = start + 0x800
    out = [(names[k], data + recs[k][0], recs[k][2]) for k in range(count)]
    nxt = data + ((total + 0x7FF) & ~0x7FF)
    return out, nxt


def entries(buf, chain=True):
    """Return [(name, absolute offset, size)]. `buf` may be just the header (chain=False) or the whole file."""
    out, start = [], 0
    while start is not None and start + 0x800 <= len(buf):
        seg, nxt = _segment(buf, start)
        if not seg:
            if not chain:
                break
            start = _next_header(buf, start + 0x800)   # resynchronise on the next segment header
            continue
        out += seg
        if not chain or nxt <= start:
            break
        start = nxt
    return out


def _next_header(buf, pos):
    """Find the next 2048-aligned position whose header holds a record with mode 0100664."""
    pos = (pos + 0x7FF) & ~0x7FF
    mode = struct.pack('<I', MODE)
    while pos + 0x800 <= len(buf):
        j = buf.find(mode, pos)
        if j < 0:
            return None
        start = j & ~0x7FF
        if j - start < 0x100 and start >= pos:
            return start
        pos = start + 0x800
    return None


if __name__ == '__main__':
    import sys
    for p in sys.argv[1:]:
        with open(p, 'rb') as f:
            for e in entries(f.read()):
                print(*e)
