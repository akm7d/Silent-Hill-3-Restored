#!/bin/sh
# Builds dist/SH3-Restored-Installer.exe (one file, no Python needed) with Windows Python 3.12 + PyInstaller under
# Wine, in its own prefix (default ~/.cache/sh3tools/wine-build). Bundles Tk, numpy, Pillow and a static ffmpeg.
set -e
cd "$(dirname "$0")/.."
export WINEPREFIX="${WINEPREFIX:-$HOME/.cache/sh3tools/wine-build}" WINEDEBUG=-all
PYVER=3.12.10
PY="$WINEPREFIX/drive_c/Python312/python.exe"
sh widescreen-pics/plugin/build.sh
mkdir -p dist
if [ ! -f "$PY" ]; then
  mkdir -p "$WINEPREFIX"
  dl="$HOME/.cache/sh3tools/dl/python-$PYVER-amd64.exe"
  mkdir -p "$(dirname "$dl")"
  [ -f "$dl" ] || curl -sSLo "$dl" "https://www.python.org/ftp/python/$PYVER/python-$PYVER-amd64.exe"
  wine "$dl" /quiet InstallAllUsers=0 TargetDir='C:\Python312' Include_tcltk=1 Include_pip=1 Include_test=0 \
       Include_launcher=0 Shortcuts=0 AssociateFiles=0
  wine "$PY" -m pip install -q pyinstaller numpy pillow imageio-ffmpeg
fi
. packaging/pyinstaller_args.sh
# shellcheck disable=SC2086
wine "$PY" -m PyInstaller $PYI_ARGS --onefile --distpath dist --workpath packaging/build/win --specpath . \
     SH3-Restored-Installer.py
ls -la dist/SH3-Restored-Installer.exe
