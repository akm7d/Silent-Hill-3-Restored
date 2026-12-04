#!/usr/bin/env python3
"""PS2 sound effects for Silent Hill 3 PC (1.0.0.1), built from your own PS2 disc.

    sh3_ps2_audio.py install --game "<SH3 folder>" --iso "<SLUS-20622 ISO>" [--keep-buffer | --runtime-patches]
    sh3_ps2_audio.py verify  --game "<SH3 folder>"
    sh3_ps2_audio.py restore --game "<SH3 folder>"

install: checks the ISO (Silent Hill 3 NTSC-U SLUS-20622), renders every sound-effect slot the way the PS2 plays it
(ps2-audio/bake.py), and installs the result with sh3_audio_install.py, together with two small sh3.exe patches:
creature pitch range as on the PS2, and an 8 MB sound buffer for the long PS2 loops. --keep-buffer leaves the
buffer alone and shortens the long loops to fit the game's original 0xEE800-byte buffer instead.
--runtime-patches leaves sh3.exe untouched (better with other mods): the SH3 dsound.dll plugin applies both changes
in memory at start-up, and the PS2 loop intros are kept (the plugin streams those loops; SH3PS2Loops.txt).
Nothing from the disc is stored anywhere except the game's own sd.afs; originals are backed up and `restore` puts
them back. Needs Python 3.9+ and numpy.
"""
import argparse, os, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, 'ps2-audio'))
import sh3_audio_install as installer

ISO_SIZE = 3584229376            # Redump disc 12792, SLUS-20622 v1.02 (other dumps of the same disc may differ in size)


def check_iso(path):
    import iso9660
    iso = iso9660.Iso(path)
    names = {p.upper() for p, _ in iso.files()}
    missing = [n for n in ('SLUS_206.22', 'SD.BIN', 'IOP/LIBSMF2.IRX', 'IOP/LIBSD.IRX') if n not in names]
    if missing:
        raise SystemExit(f'{path} is not the Silent Hill 3 NTSC-U disc (SLUS-20622): missing {", ".join(missing)}')
    if os.path.getsize(path) != ISO_SIZE:
        print(f'note: ISO size {os.path.getsize(path)} differs from the verified dump ({ISO_SIZE}); continuing')


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('cmd', choices=['install', 'verify', 'restore'])
    ap.add_argument('--game', required=True)
    ap.add_argument('--iso')
    ap.add_argument('--keep-buffer', action='store_true')
    ap.add_argument('--runtime-patches', action='store_true')
    ap.add_argument('--backup', help='where originals are kept (default: <game>_audio_backup)')
    args = ap.parse_args(argv)
    loops_file = os.path.join(args.game, 'SH3PS2Loops.txt')
    bk = ['--backup', args.backup] if args.backup else []
    if args.cmd != 'install':
        code = installer.main([args.cmd, '--game', args.game] + bk)
        if args.cmd == 'restore' and code == 0 and os.path.exists(loops_file):
            os.remove(loops_file)
        return code
    if not args.iso:
        ap.error('install needs --iso')
    try:
        import numpy  # noqa: F401
    except ImportError:
        raise SystemExit('numpy is needed: pip install numpy')
    check_iso(args.iso)
    import bake
    with tempfile.TemporaryDirectory(prefix='sh3-ps2-sfx-') as pack:
        print('rendering PS2 sound effects from the disc ...')
        bake.main(args.iso, pack, limit=bake.SD_WAV_LIMIT if args.keep_buffer else bake.SD_WAV_LIMIT_PATCHED,
                  keep_intros=args.runtime_patches)      # PS2 loop intros need the plugin's loop streaming
        extra = (['--runtime-patches'] if args.runtime_patches else
                 ['--creature-pitch'] + ([] if args.keep_buffer else ['--sound-buffer']))
        code = installer.main(['install', '--game', args.game, '--pack', pack] + extra + bk)
        table = os.path.join(pack, 'SH3PS2Loops.txt')
        if code == 0 and os.path.exists(table):
            import shutil
            shutil.copyfile(table, loops_file)
    if code == 0:
        code = installer.main(['verify', '--game', args.game] + bk)
    return code


if __name__ == '__main__':
    sys.exit(main())
