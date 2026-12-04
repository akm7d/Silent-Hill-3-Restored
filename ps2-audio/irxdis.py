"""Disassemble a PS2 IOP module (.IRX) with import stubs named.

IRX modules are relocatable MIPS R3000 ELF files linked at address 0, so code addresses are used as they are.
Import tables in .text start with 0x41E00000, 0, version, an 8-byte library name, then stubs of
`jr $ra; addiu $zero, $zero, <export index>`. Names come from PS2SDK headers (DECLARE_IMPORT(index, name)).

usage: irxdis.py <module.irx> <dir with ps2sdk *.h> [start_hex end_hex]
"""
import os, re, struct, sys
import capstone


def load_import_names(hdir):
    names = {}
    for f in os.listdir(hdir):
        if not f.endswith('.h'):
            continue
        txt = open(os.path.join(hdir, f), errors='replace').read()
        m = re.search(r'DECLARE_IMPORT_TABLE\((\w+)', txt)
        if not m:
            continue
        lib = m.group(1)
        for idx, fn in re.findall(r'DECLARE_IMPORT\((\d+),\s*(\w+)\)', txt):
            names[(lib, int(idx))] = fn
    return names


class Irx:
    def __init__(self, path, hdir):
        self.data = open(path, 'rb').read()
        shoff, = struct.unpack_from('<I', self.data, 0x20)
        shnum, shstrndx = struct.unpack_from('<HH', self.data, 0x30)
        secs = [struct.unpack_from('<IIIIIIIIII', self.data, shoff + 40 * i) for i in range(shnum)]
        strtab = secs[shstrndx]
        def nm(o):
            s = strtab[4] + o
            return self.data[s:self.data.index(b'\0', s)].decode()
        self.sections = {nm(s[0]): s for s in secs}
        t = self.sections['.text']
        self.text = self.data[t[4]:t[4] + t[5]]
        d = self.sections.get('.data')
        self.datasec = (d[3], self.data[d[4]:d[4] + d[5]]) if d else (0, b'')
        ro = self.sections.get('.rodata')
        self.rodata = (ro[3], self.data[ro[4]:ro[4] + ro[5]]) if ro else (0, b'')
        self.names = load_import_names(hdir)
        self.stubs = {}
        self._find_imports()
        self.md = capstone.Cs(capstone.CS_ARCH_MIPS, capstone.CS_MODE_MIPS32 | capstone.CS_MODE_LITTLE_ENDIAN)

    def _find_imports(self):
        t = self.text
        for p in range(0, len(t) - 20, 4):
            if struct.unpack_from('<I', t, p)[0] == 0x41E00000 and struct.unpack_from('<I', t, p + 4)[0] == 0:
                lib = t[p + 12:p + 20].split(b'\0')[0].decode('latin1')
                q = p + 20
                while q + 8 <= len(t):
                    a, b = struct.unpack_from('<II', t, q)
                    if a != 0x03E00008:
                        break
                    idx = b & 0xFFFF
                    self.stubs[q] = '%s:%s' % (lib, self.names.get((lib, idx), '#%d' % idx))
                    q += 8

    def word(self, addr):
        for base, blob in (self.datasec, self.rodata):
            if base <= addr < base + len(blob):
                return struct.unpack_from('<I', blob, addr - base)[0]
        if addr < len(self.text):
            return struct.unpack_from('<I', self.text, addr)[0]
        return None

    def disasm(self, start=0, end=None):
        end = end or len(self.text)
        out = []
        for ins in self.md.disasm(self.text[start:end], start):
            line = '%06x: %-8s %s' % (ins.address, ins.mnemonic, ins.op_str)
            if ins.mnemonic in ('jal', 'j'):
                tgt = int(ins.op_str, 16)
                if tgt in self.stubs:
                    line += '    ; ' + self.stubs[tgt]
            out.append(line)
        return out


if __name__ == '__main__':
    irx = Irx(sys.argv[1], sys.argv[2])
    print('; imports:', len(irx.stubs))
    for a, n in sorted(irx.stubs.items()):
        print('; %06x %s' % (a, n))
    if len(sys.argv) > 4:
        print('\n'.join(irx.disasm(int(sys.argv[3], 16), int(sys.argv[4], 16))))
    else:
        print('\n'.join(irx.disasm()))
