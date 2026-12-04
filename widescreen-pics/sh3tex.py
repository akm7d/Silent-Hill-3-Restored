"""Silent Hill 3 PC picture archive and texture reader/writer (own implementation, numpy + Pillow).

data/arc.arc (gzip): u32 magic 0x20030417, 12 bytes, then records {u16 type, u16 length, payload}:
  type 2 = archive {u32 file count, name}, type 3 = file {u16 index, u16 archive, path}.
data/pic.arc: u32 magic 0x20030507, u32 count, u32, u32, then count x {u32 offset, u32 name offset (names blanked),
  u32 size, u32 size}. File i of archive "pic" in arc.arc is entry i.
Picture .tex: 0x40-byte file header, 0x20-byte block header (0xFFFFFFFF, 0, 0x20, u32 bytes after 0x40, 0, u32 flag),
then texture records. Record (at 0x60): u32 0xFFFFFFFF, u32 0, u16 width, u16 height, u8 bits (8 indexed, 0x18 RGBA),
u8 0x30, u16, u32 pixel bytes, u32 record bytes (header + pixels), u32 format flags (0x00011300 indexed), u8 log2 w, u8 log2 h, u16 0x9999;
pixels at record + record bytes - pixel bytes.
  RGBA32 pictures: R, G, B, A with A = 0x80 for opaque (PS2 range).
  Indexed 8-bit: pixels in the PS2 PSMT8 block order (see _psmt8_order), then a 48-byte palette header
  (u32 palette bytes = banks * 1024, ..., u8 banks @12, u8 64 @14) and the palette: 16 rows of 256 bytes; bank b
  starts at (b >> 2) * 4096 + (b & 3) * 64; colour i sits at row (j >> 4), column (j & 15) of its bank,
  j = i with bits 3 and 4 swapped (PS2 CSM1 order); RGBA with A = 0x80 opaque.
"""
import gzip
import io
import struct

import numpy as np
from PIL import Image

REC = 0x60          # first texture record in a picture file


# ---------- archives ----------
def arc_index(game):
    """{path inside data/pic.arc: entry index} from the game's data/arc.arc."""
    d = gzip.open(f'{game}/data/arc.arc').read()
    i, arcs, out = 16, [], {}
    while i + 4 <= len(d):
        t, n = struct.unpack_from('<HH', d, i)
        if n == 0:
            break
        p = d[i + 4:i + n]
        if t == 2:
            arcs.append(p[4:].split(b'\0')[0].decode('latin1'))
        elif t == 3 and arcs and arcs[-1] == 'pic':
            out[p[4:].split(b'\0')[0].decode('latin1')] = struct.unpack_from('<H', p)[0]
        i += n
    return out


class PicArc:
    def __init__(self, game):
        self.index = arc_index(game)
        self.f = open(f'{game}/data/pic.arc', 'rb')
        magic, count = struct.unpack('<II', self.f.read(8))
        assert magic == 0x20030507, 'not a Silent Hill 3 pic.arc'
        self.f.seek(16)
        self.entries = [struct.unpack('<4I', self.f.read(16)) for _ in range(count)]

    def find(self, name):
        """Full path for a bare file name such as 'am11_phh.tex'."""
        hits = [p for p in self.index if p.rsplit('/', 1)[-1] == name]
        if not hits:
            raise KeyError(name)
        return hits[0]

    def read(self, name):
        off, _, size, _ = self.entries[self.index[self.find(name) if '/' not in name else name]]
        self.f.seek(off)
        return self.f.read(size)


# ---------- texture layout ----------
_orders = {}


def _psmt8_order(w, h):
    """addr[y, x] = byte offset of pixel (x, y) in a PSMT8-ordered 8-bit texture."""
    if (w, h) not in _orders:
        y, x = np.mgrid[0:h, 0:w]
        if w <= 96:
            a = y * w + x
        else:
            block = (y & ~15) * w + (x & ~15) * 2
            swap = (((y + 2) >> 2) & 1) * 4
            row = (((y & ~3) >> 1) + (y & 1)) & 7
            a = block + row * w * 2 + ((x + swap) & 7) * 4 + ((y >> 1) & 1) + ((x >> 2) & 2)
        assert len(np.unique(a)) == w * h
        _orders[w, h] = a
    return _orders[w, h]


def _pal_offsets(bank=0):
    i = np.arange(256)
    j = (i & 0xE7) | ((i & 8) << 1) | ((i & 16) >> 1)
    return (bank >> 2) * 4096 + (bank & 3) * 64 + (j >> 4) * 256 + (j & 15) * 4


def record(data, at=REC):
    w, h, bits = struct.unpack_from('<HHB', data, at + 8)
    size, total = struct.unpack_from('<II', data, at + 16)
    return {'at': at, 'w': w, 'h': h, 'bits': bits, 'size': size, 'pixels': at + total - size, 'end': at + total}


def decode(data, at=REC):
    """Return an RGB PIL image of the texture record at `at`."""
    r = record(data, at)
    w, h = r['w'], r['h']
    if r['size'] == w * h * 4:
        px = np.frombuffer(data, np.uint8, w * h * 4, r['pixels']).reshape(h, w, 4)
        return Image.fromarray(px[..., :3].copy())
    assert r['size'] == w * h, 'only RGBA32 and 8-bit indexed pictures are supported'
    flat = np.frombuffer(data, np.uint8, w * h, r['pixels'])
    idx = flat[_psmt8_order(w, h)]
    pal_at = r['end'] + 48
    pal = np.frombuffer(data, np.uint8, 0x1000, pal_at)
    colours = pal[_pal_offsets()[:, None] + np.arange(4)]
    return Image.fromarray(colours[idx][..., :3].copy())


def quantize(img, colours=255):
    """RGB image -> (indices HxW uint8, palette Nx3) with Floyd-Steinberg dithering."""
    q = img.convert('RGB').quantize(colours, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.FLOYDSTEINBERG)
    pal = np.array(q.getpalette()[:3 * colours], np.uint8).reshape(-1, 3)
    return np.asarray(q, np.uint8), pal


def _put_indexed(out, r, idx, pal):
    w, h = r['w'], r['h']
    flat = np.zeros(w * h, np.uint8)
    flat[_psmt8_order(w, h).ravel()] = idx.ravel()
    out[r['pixels']:r['pixels'] + w * h] = flat.tobytes()
    pal_at = r['end'] + 48
    banks = out[r['end'] + 12]
    out[pal_at:pal_at + banks * 1024] = bytes(banks * 1024)
    table = np.zeros((256, 4), np.uint8)
    table[:len(pal), :3] = pal
    table[:len(pal), 3] = 0x80
    buf = np.frombuffer(bytes(out[pal_at:pal_at + 0x1000]), np.uint8).copy()
    for c in range(4):
        buf[_pal_offsets() + c] = table[:, c]
    out[pal_at:pal_at + 0x1000] = buf.tobytes()


def replace(original, img, at=REC):
    """Same size/format as the record at `at` of `original`, pixels from `img` (resized to fit)."""
    out = bytearray(original)
    r = record(original, at)
    img = img.convert('RGB').resize((r['w'], r['h']), Image.LANCZOS)
    if r['size'] == r['w'] * r['h'] * 4:
        px = np.asarray(img, np.uint8)
        rgba = np.concatenate([px, np.full(px.shape[:2] + (1,), 0x80, np.uint8)], 2)
        out[r['pixels']:r['pixels'] + r['size']] = rgba.tobytes()
    else:
        _put_indexed(out, r, *quantize(img))
    return bytes(out)


def wide(img, w=1024, h=512):
    """New single-record 8-bit indexed picture of w x h (fits a 512x512 RGBA32 picture's replacement slot)."""
    size = w * h
    rec_total = 0x60 + size
    out = bytearray(REC + rec_total + 48 + 0x1000)
    struct.pack_into('<4I', out, 0, 0, 0x40, 0, 0xA7A7A7A7)
    struct.pack_into('<6I', out, 0x40, 0xFFFFFFFF, 0, 0x20, len(out) - 0x40, 0, 1)
    lw = (w - 1).bit_length()
    struct.pack_into('<IIHHBBHIIIBBH', out, REC, 0xFFFFFFFF, 0, w, h, 8, 0x30, 0, size, rec_total, 0x00011300,
                     lw, lw, 0x9999)
    end = REC + rec_total
    struct.pack_into('<I', out, end, 0x1000)
    out[end + 12], out[end + 14], out[end + 15] = 4, 0x40, 0x40
    r = record(out)
    _put_indexed(out, r, *quantize(img.convert('RGB').resize((w, h), Image.LANCZOS)))
    return bytes(out)


def read_dds(data):
    """PS3 HD Collection picture (.tex = DDS, DXT5) -> RGB image."""
    return Image.open(io.BytesIO(data)).convert('RGB')
