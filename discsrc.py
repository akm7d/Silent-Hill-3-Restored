"""Read files from the user's PS3 Silent Hill HD Collection (BLUS-30810): a decrypted ISO or an extracted folder."""
import os
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'ps2-audio'))
import iso9660  # noqa: E402

SH3 = 'PS3_GAME/USRDIR/SH3/DATA/'


class Ps3Disc:
    def __init__(self, path):
        self.path = path
        self.iso = None
        files = {}
        if os.path.isdir(path):
            for root, _, names in os.walk(path):
                for n in names:
                    full = os.path.join(root, n)
                    files[os.path.relpath(full, path).replace(os.sep, '/').upper()] = full
        else:
            self.iso = iso9660.Iso(path)
            files = {p.upper(): p for p, _ in self.iso.files()}
        # accept a folder that is PS3_GAME itself or the disc root
        self.files = {}
        for k, v in files.items():
            i = k.find('USRDIR/SH3/DATA/')
            if i >= 0:
                self.files[SH3 + k[i + len('USRDIR/SH3/DATA/'):]] = v
        if SH3 + 'PIC/SY/SYS_TITLE.TEX' not in self.files:
            raise SystemExit(f'{path}: no Silent Hill 3 data (PS3_GAME/USRDIR/sh3/data) found; '
                             'need the Silent Hill HD Collection (BLUS-30810), decrypted ISO or extracted folder')
        if self.read(SH3 + 'PIC/SY/SYS_TITLE.TEX')[:4] != b'DDS ':
            raise SystemExit(f'{path}: the game files in this PS3 ISO are unreadable (it is probably encrypted). This '
                             'installer only reads a decrypted ISO or a folder copied from the disc.')

    def read(self, key):
        v = self.files[key]
        if self.iso:
            return self.iso.read(v)
        with open(v, 'rb') as f:
            return f.read()

    def extract(self, key, dst):
        v = self.files[key]
        if not self.iso:
            return v
        start, size = self.iso.find(v)
        with open(dst, 'wb') as out:
            self.iso.f.seek(start)
            left = size
            while left:
                chunk = self.iso.f.read(min(left, 1 << 24))
                out.write(chunk)
                left -= len(chunk)
        return dst

    def pictures(self):
        """{lower-case file name: key} for data/pic/**.tex."""
        return {k.rsplit('/', 1)[-1].lower(): k for k in self.files if k.startswith(SH3 + 'PIC/') and k.endswith('.TEX')}

    def movie(self, name):
        return SH3 + f'MOVIE/{name.upper()}.BIK'
