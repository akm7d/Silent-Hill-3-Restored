#!/usr/bin/env python3
"""Build SH3-Restored-Installer-Python.zip (for advanced users and other platforms):  make_release.py <out dir>
   make_release.py --controller <out dir>  builds SH3-Restored-Controller-Preset.zip (separate release)

Builds dsound.dll (widescreen-pics/plugin/build.sh, clang + lld) and packs only our own code, docs, the controller
preset and the plugin binary. No game data: the installer makes everything from the user's discs.
"""
import os
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = ['SH3-Restored-Installer.py', 'sh3_mod_install.py', 'discsrc.py', 'sh3_ps2_audio.py', 'sh3_audio_install.py', 'README.md',
         'docs/REVERSE_ENGINEERING.md'] + \
    ['ps2-audio/' + f for f in ('bake.py', 'seqrender.py', 'sh3_slots.py', 'ps2bank.py', 'ps2pitch.py', 'ps2vol.py',
                                'mfa.py', 'iso9660.py', 'kdt1.py', 'slotlist.csv', 'PLAYBACK_SPEC.md')] + \
    ['widescreen-pics/' + f for f in ('sh3tex.py', 'widepics.py', 'fits.csv', 'movies/build_movies.py',
                                      'movies/sh3movie.py', 'movies/ps2movie.py', 'movies/ffmpegpath.py', 'plugin/build.sh',
                                      'plugin/sh3widepics.c', 'plugin/ps2reverb.c', 'plugin/dsound.def',
                                      'plugin/kernel32.def', 'plugin/version.rc', 'plugin/build/dsound.dll')]


def main(out):
    subprocess.run(['sh', os.path.join(HERE, 'widescreen-pics', 'plugin', 'build.sh')], check=True)
    files = FILES + (['LICENSE'] if os.path.exists(os.path.join(HERE, 'LICENSE')) else [])
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, 'SH3-Restored-Installer-Python.zip')
    root = 'SH3-Restored-Installer-Python/'
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        for f in files:
            z.write(os.path.join(HERE, f), root + f)
    print(path, os.path.getsize(path), 'bytes,', len(files), 'files')
    return path


PRESET = ['controller-preset/README.txt', 'controller-preset/sh3input.ini', 'controller-preset/key.ini']


def controller_zip(out):
    """SH3-Restored-Controller-Preset.zip: the preset for ProjectXsent's gamepad fix (a separate file in each release)."""
    os.makedirs(out, exist_ok=True)
    path = os.path.join(out, 'SH3-Restored-Controller-Preset.zip')
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as z:
        for f in PRESET:
            z.write(os.path.join(HERE, f), 'SH3-Restored-Controller-Preset/' + os.path.basename(f))
    print(path, os.path.getsize(path), 'bytes,', len(PRESET), 'files')
    return path


if __name__ == '__main__':
    if sys.argv[1:2] == ['--controller']:
        controller_zip(*sys.argv[2:])
    else:
        main(*sys.argv[1:])
