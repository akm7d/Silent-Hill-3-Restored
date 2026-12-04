# Shared PyInstaller options for the release installers (sourced by build_linux.sh / build_windows.sh).
PYI_ARGS="--noconfirm --clean --windowed --name SH3-Restored-Installer \
 --paths . --paths ps2-audio --paths widescreen-pics --paths widescreen-pics/movies \
 --add-data ps2-audio/slotlist.csv:. \
 --add-data widescreen-pics/plugin/build/dsound.dll:widescreen-pics/plugin/build \
 --add-data LICENSE:. --add-data README.md:. \
 --collect-all imageio_ffmpeg \
 --hidden-import sh3_mod_install --hidden-import sh3_ps2_audio --hidden-import sh3_audio_install \
 --hidden-import bake --hidden-import seqrender --hidden-import sh3_slots --hidden-import widepics \
 --hidden-import sh3tex --hidden-import build_movies --hidden-import ps2movie --hidden-import sh3movie \
 --hidden-import discsrc --hidden-import ffmpegpath --icon packaging/icon.png"
