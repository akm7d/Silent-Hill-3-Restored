#!/bin/bash
# One-time Ghidra setup for this project (Ghidra 12.2 in ~/.cache/sh3tools/ghidra, needs Java >= 25).
# Projects go to ~/sh3-ghidra (Ghidra refuses project paths with a dot-folder such as .cache).
#   setup.sh <sh3.exe 1.0.0.1 (unpatched)> <PS2 ISO>
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
H=~/.cache/sh3tools/ghidra/ghidra_12.2_PUBLIC/support/analyzeHeadless
P=~/sh3-ghidra
mkdir -p "$P/bin"
cp "$1" "$P/bin/sh3.exe"
python3 "$HERE/prep_irx.py" "$2" "$P/bin"
"$H" "$P" sh3 -import "$P/bin/sh3.exe" -overwrite > "$P/import-sh3exe.log" 2>&1
for m in LIBSMF2 SD_CALL LIBSD; do
  "$H" "$P" ps2iop -import "$P/bin/$m" -overwrite -loader BinaryLoader -loader-baseAddr 0 \
      -processor MIPS:LE:32:default -cspec default -scriptPath "$HERE" \
      -preScript Sh3Query.java "seed:$P/bin/$m.seed" > "$P/import-$m.log" 2>&1
done
grep -h "functions seeded\|ERROR" "$P"/import-*.log || true
