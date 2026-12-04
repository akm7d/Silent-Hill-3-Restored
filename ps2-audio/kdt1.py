"""Konami KDT1 sequence decoder (Silent Hill 3 PS2 `tmid` records).

Layout (cross-checked with Nisto's kdt-tool README/format notes, re-implemented here):
  0x00 'KDT1', 0x04 u32 size, 0x08 u16 ticks per quarter note, 0x0C u16 track count,
  0x10 u16 track sizes[count], then the tracks back to back.
Track stream: alternates a delta time (MIDI-style 7-bit varint) with an event, unless the previous event's
second byte had bit 7 set ("running": next event follows with delta 0).
  byte < 0x80 : note — note number, then velocity (bit 7 = running flag); velocity 0 = note off.
  byte >= 0x80: command (byte & 0x7F) with one parameter byte (bit 7 = running flag), except
                0x4A / 0x4B which have no parameter (running cleared / set).
Commands seen in kdt-tool: 0x07 volume, 0x0A pan, 0x0B expression, 0x46 channel, 0x47/0x4C/0x4D tempo,
0x48 pitch bend, 0x49 program, 0x5B effect depth, 0x7F end of track.
"""
import struct


class Kdt1:
    def __init__(self, data):
        assert data[:4] == b'KDT1', 'not KDT1'
        self.size, = struct.unpack_from('<I', data, 4)
        self.tpqn, = struct.unpack_from('<H', data, 8)
        n, = struct.unpack_from('<H', data, 12)
        sizes = struct.unpack_from('<%dH' % n, data, 16)
        self.tracks = []
        off = 16 + 2 * n
        for s in sizes:
            self.tracks.append(data[off:off + s])
            off += s

    def events(self, t):
        """Yield (tick, kind, a, b) for track t. kind: 'note' (note, velocity) or 'cmd' (command, param)."""
        b = self.tracks[t]
        p, tick, running = 0, 0, False
        while p < len(b):
            if not running:
                d = 0
                while True:
                    c = b[p]; p += 1
                    d = (d << 7) | (c & 0x7F)
                    if not c & 0x80:
                        break
                tick += d
                running = True
                continue
            c = b[p]
            if c & 0x80:
                cmd = c & 0x7F
                if cmd in (0x4A, 0x4B):
                    running = cmd == 0x4B
                    p += 1
                    yield tick, 'cmd', cmd, None
                    continue
                param = b[p + 1]
                running = bool(param & 0x80)
                p += 2
                yield tick, 'cmd', cmd, param & 0x7F
                if cmd == 0x7F:
                    return
            else:
                vel = b[p + 1]
                running = bool(vel & 0x80)
                p += 2
                yield tick, 'note', c, vel & 0x7F


def tmid_records(table):
    """[(se_id, Kdt1)] for every tmid record in an SdDt table (bytes of SD.BIN's table block or a .td)."""
    out, p = [], 0
    while True:
        p = table.find(b'tmid', p)
        if p < 0:
            return out
        size, sid = struct.unpack_from('<II', table, p + 4)
        k = table.find(b'KDT1', p, p + 0x40)
        if k >= 0:
            out.append((sid, Kdt1(table[k:])))
        p += 4
