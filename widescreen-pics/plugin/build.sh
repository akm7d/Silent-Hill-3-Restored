#!/bin/sh
# Builds dsound.dll (SH3 Wide Pictures) with clang + lld; no C runtime.
set -e
cd "$(dirname "$0")"
mkdir -p build
llvm-dlltool -m i386 -d kernel32.def -l build/kernel32.lib -k
for f in sh3widepics ps2reverb; do
  clang --target=i686-pc-windows-msvc -O2 -ffreestanding -fno-stack-protector -fno-builtin -c $f.c -o build/$f.obj
done
llvm-rc /fo build/version.res version.rc
lld-link /dll /nodefaultlib /entry:DllMain /safeseh:no /def:dsound.def /out:build/dsound.dll build/sh3widepics.obj build/ps2reverb.obj build/version.res build/kernel32.lib
