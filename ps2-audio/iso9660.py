"""Minimal read-only ISO9660 access (enough for PS2 DVD images): locate a file and read byte ranges."""
import struct

SECTOR = 2048


class Iso:
    def __init__(self, path):
        self.f = open(path, 'rb')
        self.f.seek(16 * SECTOR)
        pvd = self.f.read(SECTOR)
        if pvd[1:6] != b'CD001':
            raise ValueError('not an ISO9660 image')
        self.root = self._record(pvd, 156)

    @staticmethod
    def _record(buf, at):
        n = buf[at]
        extent = struct.unpack_from('<I', buf, at + 2)[0]
        size = struct.unpack_from('<I', buf, at + 10)[0]
        flags = buf[at + 25]
        name_len = buf[at + 32]
        name = buf[at + 33:at + 33 + name_len].decode('latin1')
        return {'len': n, 'extent': extent, 'size': size, 'dir': bool(flags & 2), 'name': name.split(';')[0]}

    def _list(self, rec):
        self.f.seek(rec['extent'] * SECTOR)
        data = self.f.read(rec['size'])
        out, pos = [], 0
        while pos < len(data):
            if data[pos] == 0:                       # records never cross sectors
                pos = (pos // SECTOR + 1) * SECTOR
                continue
            r = self._record(data, pos)
            if r['name'] not in ('\x00', '\x01'):
                out.append(r)
            pos += r['len']
        return out

    def find(self, path):
        rec = self.root
        for part in path.strip('/\\').replace('\\', '/').split('/'):
            match = [r for r in self._list(rec) if r['name'].upper() == part.upper()]
            if not match:
                raise FileNotFoundError(path)
            rec = match[0]
        return rec['extent'] * SECTOR, rec['size']

    def read(self, path, offset=0, size=None):
        start, total = self.find(path)
        size = total - offset if size is None else size
        self.f.seek(start + offset)
        return self.f.read(size)

    def files(self, rec=None, prefix=''):
        rec = rec or self.root
        for r in self._list(rec):
            p = prefix + r['name']
            if r['dir']:
                yield from self.files(r, p + '/')
            else:
                yield p, r['size']
