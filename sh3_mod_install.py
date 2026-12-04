#!/usr/bin/env python3
"""Silent Hill 3 Restored (for Silent Hill 3 PC 1.0.0.1): installer.

Everything is made at install time from your own discs; nothing from Konami ships with this tool.

    python3 sh3_mod_install.py                      ask for everything
    python3 sh3_mod_install.py install --game DIR [--audio] [--2d] [--movies [--movie-audio pc|ps2]]
                               [--ps2-iso ISO] [--ps3 ISO_OR_FOLDER]
    python3 sh3_mod_install.py status    --game DIR
    python3 sh3_mod_install.py uninstall --game DIR

Features
  audio   PS2 sound effects rendered from the PS2 disc (Silent Hill 3 NTSC-U, SLUS-20622) into data/sound/sd.afs,
          plus the dsound.dll plugin's PS2 reverb, volume/pan laws, loop intros and in-memory patches (sh3.exe stays
          unmodified). Settings: SH3Restored.ini.
  2d      HD Collection (PS3, BLUS-30810) pictures shown at 16:9 (examine pictures, title, save screen), the HD
          violence warning picture (16:9) and the HD Konami logo. Needs the Steam006 fix (Silent_Hill_3_PC_Fix).
  movies  HD Collection movies at 1280x720 with the original soundtrack: from the PC files (pc, default) or the
          uncompressed PCM on the PS2 disc (ps2). Needs Steam006 and ffmpeg.
Files that get replaced are kept in "SH3-Restored-Backup (<game folder name>)" next to the installer (or
--backup-dir); uninstall puts everything back. --no-backup keeps none (then uninstall is not possible). Needs Python 3.9+, numpy and Pillow.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
for sub in ('', 'ps2-audio', 'widescreen-pics', os.path.join('widescreen-pics', 'movies')):
    sys.path.insert(0, os.path.join(HERE, sub))

STEAM006_INI = 'Silent_Hill_3_PC_Fix.ini'
PLUGIN = os.path.join(HERE, 'widescreen-pics', 'plugin', 'build', 'dsound.dll')
PIC_DIR = 'SH3FixData/ReplacementFiles/Arc/pic.arc'
MOVIES = ['op', 'ed_n', 'ed_b', 'ed_u', 'henshin', 'huxx', 'muxx']
SETTINGS = 'SH3Restored.ini'


def restored_ini(audio, pictures):
    """The mod's one settings file (read by the dsound.dll plugin). 1 = on, 0 = off."""
    lines = ['; Silent Hill 3 Restored (dsound.dll plugin). 1 = on, 0 = off.',
             '[Log]',
             '; 1 = write SH3PS2Reverb.log and SH3WidePics.log next to sh3.exe (for bug reports)',
             'Enable=0',
             '',
             '[Audio]',
             '; PS2 audio: reverb, volume and pan as on the PS2' + ('' if audio else ' (not installed)'),
             f'Enable={1 if audio else 0}']
    if audio:
        lines += ['', '[Reverb]', 'Enable=1', '; return level in percent of the PS2 level', 'Gain=100',
                  '', '[Volume]', 'SequenceLaw=1', 'PanLaw=1',
                  '', '[Patches]', '; PS2 creature pitch range', 'CreaturePitch=1',
                  '; 8 MB sound buffer for the long PS2 loops', 'SoundBuffer=1']
    if pictures:
        lines += ['', '[WidePictures]', '; pictures shown at 16:9, one per line'] + list(pictures)
    return '\r\n'.join(lines) + '\r\n'


class Abort(Exception):
    pass


# ---------- backup / manifest ----------
def installer_dir():
    """Folder the user started the installer from (next to the AppImage / exe / scripts)."""
    if os.environ.get('APPIMAGE'):
        return os.path.dirname(os.path.abspath(os.environ['APPIMAGE']))
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return HERE


def default_backup_dir(game):
    name = os.path.basename(os.path.normpath(os.path.abspath(game))) or 'game'
    return os.path.join(installer_dir(), f'SH3-Restored-Backup ({name})')


MARKER_FILE = 'sh3_restored.json'        # in the game folder: where its backup is, so a moved game finds it


class Backup:
    def __init__(self, game):
        self.game = game
        self.dir = os.path.normpath(os.path.abspath(game)) + '_mod_backup'
        self.m = None
        self.problem = None                      # set when the install state is unclear; nothing may be changed then
        self.moved = False
        marker = None
        try:
            with open(os.path.join(game, MARKER_FILE)) as f:
                marker = json.load(f)
        except (OSError, ValueError):
            pass
        if marker and marker.get('nobackup'):
            self.m = {'features': marker.get('features', []), 'files': {}, 'nobackup': True}
            return
        if marker:
            places = [marker.get('backup', ''), os.path.join(game, marker.get('relative', '')), self.dir]
            found = [p for p in places if p and os.path.isfile(os.path.join(p, 'manifest.json'))]
            if found:
                self.dir = os.path.normpath(found[0])
            else:
                self.problem = (f'the mod is installed in this folder, but its backup ({marker.get("backup")}) is '
                                f'missing. Move the backup folder back to {self.dir} and try again.')
                return
        self.file = os.path.join(self.dir, 'manifest.json')
        if os.path.exists(self.file):
            self.m = json.load(open(self.file))
            if not marker and not self.mod_present():
                self.problem = (f'there is a backup from an earlier install of the mod in {self.dir}, but this game '
                                'folder does not contain the mod (the game was probably reinstalled). That backup '
                                'belongs to the old install: move it somewhere else or delete it, then try again.')
                self.m = None
                return
            owner = self.m.get('game', '')
            if os.path.normcase(os.path.realpath(owner)) != os.path.normcase(os.path.realpath(game)):   # symlinks: same folder
                if os.path.isfile(os.path.join(owner, MARKER_FILE)):
                    self.problem = (f'this folder is a copy of {owner}, which owns the backup in {self.dir}; '
                                    'uninstall there, or reinstall the game here')
                else:
                    self.moved = True             # the game folder was moved or renamed: follow it

    def mod_present(self):
        """Does the game folder still contain what the manifest says the mod put there?"""
        for rel, existed in self.m.get('files', {}).items():
            live = os.path.join(self.game, rel)
            if not existed and os.path.exists(live):
                return True                       # a file the mod added is there
            saved = os.path.join(self.dir, rel)
            if (existed and rel != STEAM006_INI and os.path.isfile(live) and os.path.isfile(saved)
                    and os.path.getsize(live) != os.path.getsize(saved)):
                return True                       # a replaced file differs from its original
        return False

    def adopt(self):
        """After a move or rename: record the game's new place."""
        if self.moved:
            self.m['game'] = os.path.abspath(self.game)
            self.save()
            self.write_marker()
            self.moved = False

    def write_marker(self):
        with open(os.path.join(self.game, MARKER_FILE), 'w') as f:
            json.dump({'backup': self.dir, 'relative': os.path.relpath(self.dir, self.game)
                       if os.path.splitdrive(self.dir)[0] == os.path.splitdrive(os.path.abspath(self.game))[0]
                       else self.dir}, f, indent=1)

    def start(self, features, where=None):
        if where:
            self.dir = os.path.normpath(os.path.abspath(where))
        os.makedirs(self.dir, exist_ok=True)
        self.file = os.path.join(self.dir, 'manifest.json')
        self.m = {'game': os.path.abspath(self.game), 'features': features, 'files': {}}
        self.save()
        self.write_marker()

    def save(self):
        with open(self.file + '.tmp', 'w') as f:
            json.dump(self.m, f, indent=1)
        os.replace(self.file + '.tmp', self.file)

    def original(self, rel):
        """Path of the game's own version of rel (backup copy if we replaced it)."""
        if self.m and self.m['files'].get(rel):
            return os.path.join(self.dir, rel)
        return os.path.join(self.game, rel)

    def put(self, rel, src=None, data=None):
        dst = os.path.join(self.game, rel)
        if rel not in self.m['files']:
            existed = os.path.exists(dst)
            if existed:
                keep = os.path.join(self.dir, rel)
                os.makedirs(os.path.dirname(keep), exist_ok=True)
                shutil.copy2(dst, keep)
            self.m['files'][rel] = existed
            self.save()
        os.makedirs(os.path.dirname(dst) or '.', exist_ok=True)
        tmp = dst + '.sh3mod-tmp'
        if src is not None:
            shutil.copyfile(src, tmp)
        else:
            with open(tmp, 'wb') as f:
                f.write(data)
        os.replace(tmp, dst)

    def restore(self):
        missing = []
        for rel, existed in self.m['files'].items():
            dst = os.path.join(self.game, rel)
            try:
                if rel == STEAM006_INI and self.m.get('ini') and os.path.isfile(dst):
                    text = open(dst, encoding='latin1', newline='').read()   # keep later Steam006 changes
                    for k, v in self.m['ini'].items():
                        text = set_ini(text, k, v)
                    with open(dst, 'wb') as f:
                        f.write(text.encode('latin1'))
                elif existed:
                    shutil.copy2(os.path.join(self.dir, rel), dst)
                elif os.path.exists(dst):
                    os.remove(dst)
            except OSError as e:
                missing.append(f'{rel} ({e.strerror})')
        if missing:                                         # keep the backup so nothing more is lost
            raise Abort('could not restore: ' + ', '.join(missing) + f'; the backup is kept in {self.dir}')
        shutil.rmtree(self.dir)
        try:
            os.remove(os.path.join(self.game, MARKER_FILE))
        except FileNotFoundError:
            pass
        self.m = None


def get_ini(text, key):
    for line in text.splitlines():
        if line.split('=', 1)[0].strip() == key and not line.lstrip().startswith(('#', ';')):
            return line.split('=', 1)[1].strip()
    return None


def set_ini(text, key, value):
    lines, found = text.splitlines(keepends=True), False
    for i, line in enumerate(lines):
        if line.split('=', 1)[0].strip() == key and not line.lstrip().startswith(('#', ';')):
            body = line.rstrip('\r\n')
            end = line[len(body):] or '\n'                  # keep the file's own line endings (CRLF)
            head = body[:body.index('=') + 1]
            space = ' ' if body[len(head):].startswith(' ') else ''   # and its 'Key = Value' spacing
            lines[i] = f'{head}{space}{value}{end}'
            found = True
    if not found:
        raise Abort(f'{STEAM006_INI} has no {key}= line; update the Steam006 fix')
    return ''.join(lines)


# ---------- checks ----------
def suggest_game(path):
    """For a folder without sh3.exe: a nearby folder that has it (the parent, a subfolder, or one level deeper)."""
    if not path or not os.path.isdir(path):
        return None
    parent = os.path.dirname(os.path.normpath(os.path.abspath(path)))
    if os.path.isfile(os.path.join(parent, 'sh3.exe')):
        return parent
    try:
        subs = [os.path.join(path, d) for d in sorted(os.listdir(path))][:300]
    except OSError:
        return None
    for depth in (1, 2):
        for p in subs:
            if os.path.isfile(os.path.join(p, 'sh3.exe')):
                return p
        if depth == 1:
            deeper = []
            for p in subs:
                try:
                    if os.path.isdir(p):
                        deeper += [os.path.join(p, d) for d in sorted(os.listdir(p))][:50]
                except OSError:
                    pass
            subs = deeper
    return None


def folder_problem(path):
    """Plain-language reason why path is not a Silent Hill 3 folder (None if it is)."""
    if os.path.isfile(os.path.join(path, 'sh3.exe')):
        return None
    if not os.path.isdir(path):
        return 'This folder does not exist.'
    try:
        empty = not os.listdir(path)
    except OSError:
        empty = False
    return (('This folder is empty. ' if empty else '') +
            'It is not the Silent Hill 3 folder: sh3.exe is not in it. Choose the folder the PC game is installed '
            'in, the one that contains sh3.exe and the data folder.')


def check_game(game):
    problem = folder_problem(game)
    if problem:
        near = suggest_game(game)
        raise Abort(f'{game}: {problem}' + (f' The game seems to be in {near}.' if near else ''))
    if os.path.exists(os.path.join(game, 'SH3WidePics_backup', 'installed.txt')):
        raise Abort('an older SH3 Wide Pictures install (SH3WidePics_backup folder) is present; restore the files it '
                    'lists in installed.txt from that folder, or reinstall the game, before installing this mod')


def has_steam006(game):
    return os.path.isfile(os.path.join(game, STEAM006_INI))


INI_KEYS = {'2d': ['Fix2DElements', 'ReplaceFiles', 'KonamiWidth', 'KonamiHeight', 'KcetWidth', 'KcetHeight',
                   'LogosIn43'], 'movies': ['FixFMVs']}
SPACE = {'audio': 0.7, '2d': 0.2, 'movies': 2.5}            # GB needed next to the game while installing


def ours(path):
    """True if path is our dsound.dll (its version resource names SH3 Wide Pictures)."""
    data = open(path, 'rb').read()
    return 'SH3 Wide Pictures'.encode('utf-16-le') in data or b'SH3 Wide Pictures' in data


def audio_overrides(game):
    """Steam006 per-sound replacement files: they are played instead of the PS2 sounds in sd.afs."""
    d = os.path.join(game, 'SH3FixData', 'ReplacementFiles', 'Audio', 'sd.afs')
    return sorted(os.listdir(d)) if os.path.isdir(d) else []


def warn_overrides(game):
    found = audio_overrides(game)
    if found:
        print(f'warning: {len(found)} replacement sound file(s) in SH3FixData/ReplacementFiles/Audio/sd.afs '
              f'(e.g. {found[0]}) are played instead of the PS2 sounds; remove them for the full PS2 audio.')


def preflight(game, feats, backup_dir):
    """Everything that can be checked before a long build: refuse early with a clear reason."""
    dll = os.path.join(game, 'dsound.dll')
    if {'audio', '2d'} & set(feats) and os.path.isfile(dll) and not ours(dll):
        raise Abort('the game folder already has a dsound.dll from another mod (for example DSOAL). This mod '
                    'installs its own dsound.dll, which would replace it. Remove the other dsound.dll first, or '
                    'install without PS2 audio and HD 2D.')
    if {'2d', 'movies'} & set(feats):
        text = open(os.path.join(game, STEAM006_INI), encoding='latin1', newline='').read()
        for f in feats:
            for k in INI_KEYS.get(f, []):
                set_ini(text, k, 0)                         # raises Abort if this Steam006 version lacks the key
    g, bd = os.path.realpath(game), os.path.realpath(backup_dir)
    if bd == g or bd.startswith(g + os.sep):
        raise Abort('choose a backup folder outside the game folder (the game reads every file inside it)')
    if os.path.isfile(os.path.join(backup_dir, 'manifest.json')):
        raise Abort(f'{backup_dir} already holds a backup; choose another backup folder')
    parent = os.path.dirname(bd)
    os.makedirs(parent, exist_ok=True)
    for target in (game, parent):
        probe = os.path.join(target, '.sh3restored-write-test')
        try:
            open(probe, 'wb').close()
            os.remove(probe)
        except OSError as e:
            raise Abort(f'cannot write to {target} ({e.strerror}). Move the game to a folder you own, or run the '
                        'installer as administrator.')
    need = sum(SPACE[f] for f in feats)
    free = min(shutil.disk_usage(parent).free, shutil.disk_usage(game).free) / 1e9
    if free < need:
        raise Abort(f'not enough free disk space: {free:.1f} GB free, about {need:.1f} GB needed')


def check_ffmpeg():
    from ffmpegpath import FFMPEG
    try:
        dec = subprocess.run([FFMPEG, '-hide_banner', '-decoders'], capture_output=True, text=True).stdout
        enc = subprocess.run([FFMPEG, '-hide_banner', '-encoders'], capture_output=True, text=True).stdout
    except OSError:
        raise Abort('ffmpeg is needed for the movies (https://ffmpeg.org), and must be on PATH')
    for need, where in (('binkvideo', dec), ('mpeg1video', enc), ('mp2', enc)):
        if need not in where:
            raise Abort(f'this ffmpeg lacks {need}; use a full build')


def check_python_modules():
    import importlib.util
    missing = [m for m in ('numpy', 'PIL') if importlib.util.find_spec(m) is None]
    if missing:
        raise Abort('missing Python modules: ' + ', '.join({'PIL': 'Pillow'}.get(m, m) for m in missing) +
                    '   (pip install numpy Pillow)')


def plugin_path():
    if not os.path.isfile(PLUGIN):
        build = os.path.join(HERE, 'widescreen-pics', 'plugin', 'build.sh')
        print('building dsound.dll (clang + lld) ...')
        subprocess.run(['sh', build], check=True)
    return PLUGIN


# ---------- features ----------
def install_2d(b, ps3, tmp):
    import widepics
    from discsrc import Ps3Disc
    disc = Ps3Disc(ps3)
    out = os.path.join(tmp, 'pics')
    print('building pictures from the HD Collection ...')
    widepics.main([ps3, b.game, out])
    for n in sorted(os.listdir(out)):
        if n.endswith('.tex'):
            b.put(f'{PIC_DIR}/{n}', os.path.join(out, n))
    b.m['pictures'] = [l.strip() for l in open(os.path.join(out, 'SH3WidePics.txt'))
                       if l.strip() and not l.startswith('#')]
    widepics.konami_logo(disc, os.path.join(tmp, 'konami.bmp'))
    widepics.kcet_logo(b.original('data/pic/kcet.bmp'), os.path.join(tmp, 'kcet.bmp'))
    for n in ('konami.bmp', 'kcet.bmp'):
        b.put('data/pic/' + n, os.path.join(tmp, n))
    return {'Fix2DElements': 1, 'ReplaceFiles': 1, 'KonamiWidth': 1280, 'KonamiHeight': 720, 'KcetWidth': 1280,
            'KcetHeight': 720, 'LogosIn43': 0}


def install_movies(b, ps3, audio, ps2_iso, tmp):
    import build_movies
    from discsrc import Ps3Disc
    disc = Ps3Disc(ps3)
    src = os.path.join(tmp, 'pc')                         # originals, as build_movies expects <dir>/data/movie
    os.makedirs(os.path.join(src, 'data', 'movie'))
    out = os.path.join(tmp, 'movies')
    os.makedirs(out)
    for n in MOVIES:
        rel = f'data/movie/{n}.000'
        if os.name == 'nt':
            shutil.copyfile(b.original(rel), os.path.join(src, rel))
        else:
            os.symlink(os.path.abspath(b.original(rel)), os.path.join(src, rel))
        print(f'building movie {n} (HD picture, {audio} audio) ...', flush=True)
        build_movies.build(n, disc, src, out, ps2_iso if audio == 'ps2' else None)
        b.put(rel, os.path.join(out, n + '.000'))
        os.remove(os.path.join(out, n + '.000'))
    return {'FixFMVs': 0}


def install_audio(b, ps2_iso):
    import sh3_ps2_audio
    print('rendering PS2 audio (several minutes) ...', flush=True)
    b.m['audio_backup'] = os.path.join(b.dir, 'audio')
    b.save()
    if sh3_ps2_audio.main(['install', '--game', b.game, '--iso', ps2_iso, '--runtime-patches',
                           '--backup', b.m['audio_backup']]) != 0:
        raise Abort('PS2 audio install failed (see above)')


def install(a):
    game = a.game
    check_game(game)
    check_python_modules()
    b = Backup(game)
    if b.problem:
        raise Abort(b.problem)
    if b.m:
        raise Abort(f'already installed ({", ".join(b.m["features"])}); uninstall first to change features')
    feats = [f for f, on in (('audio', a.audio), ('2d', a.twod), ('movies', a.movies)) if on]
    if not feats:
        raise Abort('no feature chosen (--audio, --2d, --movies)')
    if ('2d' in feats or 'movies' in feats) and not has_steam006(game):
        raise Abort('the 2D pictures and movies need the Steam006 fix (Silent_Hill_3_PC_Fix) installed in the game '
                    'folder; install it first (see README)')
    if 'movies' in feats:
        check_ffmpeg()
    if ('audio' in feats or a.movie_audio == 'ps2' and 'movies' in feats) and not a.ps2_iso:
        raise Abort('choose your PS2 disc (Silent Hill 3 ISO, SLUS-20622): PS2 audio and the PS2 movie '
                    'soundtrack are built from it (command line: --ps2-iso)')
    if ('2d' in feats or 'movies' in feats) and not a.ps3:
        raise Abort('choose your PS3 disc (Silent Hill HD Collection, BLUS-30810, ISO or folder): the HD pictures '
                    'and movies are built from it (command line: --ps3)')
    try:
        if a.ps2_iso:
            import sh3_ps2_audio
            sh3_ps2_audio.check_iso(a.ps2_iso)
        if a.ps3:
            from discsrc import Ps3Disc
            Ps3Disc(a.ps3)
    except SystemExit as e:                                 # the disc readers report a wrong disc this way
        raise Abort(str(e.code))
    except Exception as e:                                  # not an ISO, truncated file, unreadable folder ...
        raise Abort(f'cannot read the disc image: {e}. Choose the ISO file itself (or the extracted folder).')
    where = getattr(a, 'backup_dir', None) or default_backup_dir(game)
    preflight(game, feats, where)
    if 'audio' in feats:
        warn_overrides(game)
    plugin = plugin_path() if {'audio', '2d'} & set(feats) else None
    b.start(feats, where)
    ini_changes = {}
    try:
        with tempfile.TemporaryDirectory(prefix='build-', dir=b.dir) as tmp:
            if 'audio' in feats:
                b.m['audio'] = True
                b.save()
                install_audio(b, a.ps2_iso)
            if '2d' in feats:
                ini_changes.update(install_2d(b, a.ps3, tmp))
            if 'movies' in feats:
                ini_changes.update(install_movies(b, a.ps3, a.movie_audio, a.ps2_iso, tmp))
        if plugin:
            b.put('dsound.dll', plugin)
            b.put(SETTINGS, data=restored_ini('audio' in feats, b.m.get('pictures', [])).encode())
        if ini_changes:
            text = open(b.original(STEAM006_INI), encoding='latin1', newline='').read()
            b.m['ini'] = {k: get_ini(text, k) for k in ini_changes}     # uninstall puts back only these
            b.save()
            for k, v in ini_changes.items():
                text = set_ini(text, k, v)
            b.put(STEAM006_INI, data=text.encode('latin1'))
    except BaseException as e:
        print('install failed; undoing what was done ...', file=sys.stderr)
        uninstall_backup(b)
        if isinstance(e, PermissionError):
            raise Abort(f'a game file is in use or protected ({e.filename}). Close Silent Hill 3 (and its '
                        'config tool) and try again; nothing was changed.')
        raise
    if getattr(a, 'no_backup', False):                   # the user chose no backup: drop it, remember the features
        shutil.rmtree(b.dir, ignore_errors=True)
        for f in (os.path.join(game, 'sh3_audio_mod.json'),):
            if os.path.exists(f):
                os.remove(f)
        with open(os.path.join(game, MARKER_FILE), 'w') as f:
            json.dump({'nobackup': True, 'features': feats}, f, indent=1)
        print(f'installed: {", ".join(feats)}. No backup was kept, so uninstall cannot restore the game.')
        return
    print(f'installed: {", ".join(feats)}. Originals are in {b.dir}')


def uninstall_backup(b):
    if b.m and b.m.get('audio'):
        import sh3_ps2_audio
        sh3_ps2_audio.main(['restore', '--game', b.game] +
                           (['--backup', b.m['audio_backup']] if b.m.get('audio_backup') else []))
    if b.m:
        b.restore()


def uninstall(a):
    b = Backup(a.game)
    if b.problem:
        raise Abort(b.problem)
    if not b.m:
        raise Abort('not installed (no backup found for this folder)')
    if b.m.get('nobackup'):
        raise Abort('the mod was installed without a backup, so the original files cannot be put back. '
                    'Reinstall the game (and the Steam006 fix) to remove the mod.')
    b.adopt()
    uninstall_backup(b)
    print('uninstalled; the game is as it was before')


def status(a):
    b = Backup(a.game)
    if b.problem:
        raise Abort(b.problem)
    print('installed: ' + ', '.join(b.m['features']) if b.m else 'not installed')
    if b.m and b.m.get('nobackup'):
        print('installed without a backup (uninstall is not possible)')
        return 0
    if b.m and b.m.get('audio'):
        warn_overrides(a.game)
        import sh3_ps2_audio
        return sh3_ps2_audio.main(['verify', '--game', a.game] +
                                  (['--backup', b.m['audio_backup']] if b.m.get('audio_backup') else []))
    return 0


# ---------- interactive ----------
def ask(q, default=None):
    s = input(f'{q}' + (f' [{default}]' if default else '') + ': ').strip().strip('"\'')
    return s or default


def yes(q, default=True):
    s = input(f'{q} [{"Y/n" if default else "y/N"}]: ').strip().lower()
    return default if not s else s.startswith('y')


def interactive():
    print(__doc__.split('\n\n')[0] + '\n')
    a = argparse.Namespace(cmd='install', ps2_iso=None, ps3=None, movie_audio='pc')
    a.game = ask('Silent Hill 3 PC folder (contains sh3.exe)')
    check_game(a.game)
    if Backup(a.game).m:
        if yes('The mod is installed. Uninstall it?'):
            uninstall(a)
        return 0
    steam006 = has_steam006(a.game)
    print('Steam006 fix: ' + ('found' if steam006 else 'not found (needed for the 2D pictures and movies)'))
    a.audio = yes('Install PS2 audio (needs the PS2 disc)?')
    a.twod = steam006 and yes("Install HD Collection 2D: 16:9 pictures, warning screen, Konami logo (needs the PS3 disc and Steam006's fix)?")
    a.movies = steam006 and yes("Install HD Collection movies (needs the PS3 disc and Steam006's fix; not recommended: several HD movies "
                                 'are just the 4:3 originals stretched to 16:9)?', False)
    if a.movies and yes('Use the PS2 disc\'s uncompressed movie audio instead of the PC copy (same mix)?', False):
        a.movie_audio = 'ps2'
    if a.audio or a.movie_audio == 'ps2':
        a.ps2_iso = ask('PS2 Silent Hill 3 ISO (SLUS-20622)')
    if a.twod or a.movies:
        a.ps3 = ask('PS3 Silent Hill HD Collection (BLUS-30810): decrypted ISO or extracted folder')
    a.no_backup = not yes('Keep a backup of the original files, so the mod can be uninstalled?')
    a.backup_dir = None if a.no_backup else ask('Backup folder', default_backup_dir(a.game))
    install(a)
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        if not argv:
            return interactive()
        ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
        ap.add_argument('cmd', choices=['install', 'uninstall', 'status'])
        ap.add_argument('--game', required=True)
        ap.add_argument('--audio', action='store_true')
        ap.add_argument('--2d', dest='twod', action='store_true')
        ap.add_argument('--movies', action='store_true')
        ap.add_argument('--movie-audio', choices=['pc', 'ps2'], default='pc')
        ap.add_argument('--ps2-iso')
        ap.add_argument('--ps3')
        ap.add_argument('--backup-dir', help='where originals are kept (default: next to the installer)')
        ap.add_argument('--no-backup', action='store_true', help='keep no backup (uninstall will not be possible)')
        a = ap.parse_args(argv)
        return {'install': install, 'uninstall': uninstall, 'status': status}[a.cmd](a) or 0
    except Abort as e:
        print('error:', e, file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
