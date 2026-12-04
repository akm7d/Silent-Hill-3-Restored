#!/usr/bin/env python3
"""Query the analysed Ghidra projects headlessly; prints only the answers.

    gq.py <program> <command> [<command> ...]
programs: sh3.exe (PC 1.0.0.1), LIBSMF2, SD_CALL, LIBSD (PS2 IOP modules, raw images at base 0, MIPS LE).
commands (see Sh3Query.java): decomp:ADDR  dis:ADDR[:N]  xrefs:ADDR  func:ADDR  rename:ADDR:NAME  comment:ADDR:TEXT
          find:HEXBYTES  seed:FILE
e.g.  gq.py sh3.exe decomp:4ee440 xrefs:bbafc8
Setup (once): ghidra/setup.sh. Ghidra lives in ~/.cache/sh3tools/ghidra, projects in ~/sh3-ghidra.
Each call starts a JVM (~10-20 s); batch several commands in one call.
"""
import os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.expanduser('~/.cache/sh3tools')
HEADLESS = os.path.join(TOOLS, 'ghidra', 'ghidra_12.2_PUBLIC', 'support', 'analyzeHeadless')
PROJECTS = {'sh3.exe': 'sh3', 'SLUS_206.22': 'ps2ee', 'LIBSMF2': 'ps2iop', 'SD_CALL': 'ps2iop', 'LIBSD': 'ps2iop'}


def main(argv):
    if len(argv) < 2 or argv[0] not in PROJECTS:
        sys.exit(__doc__)
    prog, cmds = argv[0], argv[1:]
    writes = any(c.startswith(('rename:', 'comment:')) for c in cmds)
    run = [HEADLESS, os.path.expanduser('~/sh3-ghidra'), PROJECTS[prog], '-process', prog, '-noanalysis',
           '-scriptPath', HERE, '-postScript', 'Sh3Query.java', *cmds] + ([] if writes else ['-readOnly'])
    r = subprocess.run(run, capture_output=True, text=True)
    lines = [l.split('@@ ', 1)[1] for l in r.stdout.splitlines() if '@@ ' in l]
    if not lines:
        sys.stderr.write(r.stdout[-3000:] + r.stderr[-2000:])
        sys.exit(1)
    print('\n'.join(lines))


if __name__ == '__main__':
    main(sys.argv[1:])
