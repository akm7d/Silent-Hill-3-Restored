#!/bin/sh
# Builds dist/SH3-Restored-Installer-x86_64.AppImage inside an Ubuntu 22.04 container (glibc 2.35), so it runs on
# Linux systems from about 2022 on, SteamOS included. Needs Docker. Bundles Python, Tk, numpy, Pillow and a static
# ffmpeg (imageio-ffmpeg); the user needs nothing installed.
set -e
cd "$(dirname "$0")/.."
sh widescreen-pics/plugin/build.sh
mkdir -p dist packaging/build
docker run --rm --network host -v "$PWD":/src -w /src -e HOST_UID="$(id -u)" -e HOST_GID="$(id -g)" -e MIRROR="${UBUNTU_MIRROR:-http://mirrors.edge.kernel.org/ubuntu}" ubuntu:22.04 sh -ec '
  export DEBIAN_FRONTEND=noninteractive
  sed -i "s#http://[a-z.]*ubuntu.com/ubuntu#$MIRROR#g" /etc/apt/sources.list
  apt-get update -qq
  apt-get install -y -qq python3 python3-venv python3-tk libpython3.10 binutils file curl ca-certificates >/dev/null
  python3 -m venv /venv
  /venv/bin/pip install -q pyinstaller numpy pillow imageio-ffmpeg
  . packaging/pyinstaller_args.sh
  /venv/bin/pyinstaller $PYI_ARGS --distpath /tmp/pyi --workpath /tmp/work --specpath . SH3-Restored-Installer.py
  A=/tmp/AppDir; mkdir -p $A/usr/bin
  cp -a /tmp/pyi/SH3-Restored-Installer $A/usr/bin/
  # use the fontconfig and freetype of the desktop: the 2022 copies cannot read newer font configs
  find $A/usr/bin -name "libfontconfig.so*" -delete -o -name "libfreetype.so*" -delete
  cp packaging/icon.png $A/sh3-restored.png
  printf "[Desktop Entry]\nType=Application\nName=Silent Hill 3 Restored Installer\nExec=SH3-Restored-Installer\nIcon=sh3-restored\nCategories=Game;\nTerminal=false\n" > $A/sh3-restored.desktop
  printf "#!/bin/sh\nHERE=\"\$(dirname \"\$(readlink -f \"\$0\")\")\"\nexec \"\$HERE/usr/bin/SH3-Restored-Installer/SH3-Restored-Installer\" \"\$@\"\n" > $A/AppRun
  chmod +x $A/AppRun
  curl -sSLo /tmp/appimagetool https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
  chmod +x /tmp/appimagetool
  ARCH=x86_64 /tmp/appimagetool --appimage-extract-and-run $A dist/SH3-Restored-Installer-x86_64.AppImage >/dev/null
  chown $HOST_UID:$HOST_GID dist/SH3-Restored-Installer-x86_64.AppImage
'
ls -la dist/SH3-Restored-Installer-x86_64.AppImage
