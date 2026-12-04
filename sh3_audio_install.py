#!/usr/bin/env python3
"""Install Reloaded II "FEmulator/AFS" audio packs into Silent Hill 3 (PC) without Reloaded II.

Reloaded's AFS emulator presents the game with a virtual archive: entries in index
order, each padded to 2048 bytes, with a matching offset/size table. This script
writes that same archive to disk, so no mod loader is needed at run time.

    sh3_audio_install.py install --game DIR --pack DIR [--pack DIR ...] [--creature-pitch] [--sound-buffer] [--dry-run]
    sh3_audio_install.py verify  --game DIR
    sh3_audio_install.py restore --game DIR

When several packs are given, later ones win (same as being lower in Reloaded's list).
--creature-pitch also patches sh3.exe (1.0.0.1) so creature sounds get the PS2's random pitch range
(+0..6 % instead of +0..12 %; see ps2-audio/PLAYBACK_SPEC.md); restore puts the original back.
--sound-buffer patches sh3.exe (1.0.0.1) to read sd.afs WAVs into an 8 MB buffer instead of 0xEE800 bytes;
sd.afs WAVs larger than the game's buffer are refused without it.
--runtime-patches leaves sh3.exe untouched: the SH3 dsound.dll plugin applies the creature pitch and the 8 MB buffer
in memory at start-up (SH3Restored.ini [Patches]); WAVs up to 8 MB are accepted.
Needs only Python 3.9+. Originals are kept in "<game folder>_audio_backup"; the game
folder can be moved or renamed afterwards.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import sys
import uuid
from pathlib import Path

SECTOR = 2048
# Fixed scratch buffer the game reads sd.afs WAVs into (documented by sh3r-tools).
SD_WAV_LIMIT = 0xEE800
# CRI's partition table stores each entry's length as a 16-bit sector count.
MAX_SECTORS = 0xFFFF
MANIFEST = "manifest.json"
# Left in the game folder so a moved game still finds its own backup.
MARKER = "sh3_audio_mod.json"


# sh3.exe 1.0.0.1, creature sounds (slots 225-354): pitch offset = rand() & MASK, freq = base * (1 + p/1024).
# The PS2 offsets these sounds by 0..127/128 semitone (max x1.059); mask 0x3F gives max x1.0615 (0x7F: x1.124).
# Checked: `cmp ebp, 0xE1 ... cmp ebp, 0x162; jg` at file 0xEE653 and `and eax, 0x8000007F; jns ...` at 0xEE674.
CREATURE_PITCH_CHECK = (0xEE653, bytes.fromhex("81fde1000000c744241000000000897c24187c2581fd620100007f1d"))
CREATURE_PITCH_SITE = (0xEE674, bytes.fromhex("257f00008079054883c88040"))
CREATURE_PITCH_BYTE = (0xEE675, 0x7F, 0x3F)

# sh3.exe 1.0.0.1, sd.afs WAV buffer: at start-up `push 0xEE83F; call malloc`, the 64-byte-aligned pointer goes to
# [0xBBAFC8] and `mov ecx, 0x3BA00; rep stosd` fills 0xEE800 bytes. The loader (0x4EE440 -> 0x5CEAC0) reads
# floor(size / 2048) + 1 sectors of an entry into it without a size check. --sound-buffer makes it 8 MB.
SOUND_BUFFER_SITE = (0xEEF2F, bytes.fromhex("683fe80e00e8624017008d783f83e7c0a310b5bb00893dc8afbb00b900ba0300"))
SOUND_BUFFER_SIZE = (0xEEF30, 0xEE800, 0x800000)    # malloc argument = size + 0x3F
SOUND_BUFFER_FILL = (0xEEF4B, 0xEE800 // 4, 0x800000 // 4)
SD_WAV_LIMIT_PATCHED = 0x800000


def sd_read_size(length):
    """Bytes the game reads into the sound buffer for an sd.afs entry of `length` bytes."""
    return (length // SECTOR + 1) * SECTOR


class InstallError(Exception):
    pass


def align(n, to=SECTOR):
    return (n + to - 1) // to * to


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- AFS

def read_afs(path):
    """Return [(offset, size), ...] for an AFS archive."""
    total = os.path.getsize(path)
    with open(path, "rb") as f:
        head = f.read(8)
        if len(head) < 8 or head[:4] != b"AFS\0":
            raise InstallError(f"{path} is not an AFS archive")
        count = struct.unpack_from("<I", head, 4)[0]
        if count == 0 or 8 + count * 8 > total:
            raise InstallError(f"{path}: bad entry count {count}")
        table = f.read(count * 8)
    entries = [struct.unpack_from("<II", table, i * 8) for i in range(count)]
    for i, (offset, size) in enumerate(entries):
        if size and offset + size > total:
            raise InstallError(f"{path}: entry {i} runs past the end of the file")
    return entries


def plan_afs(entries, replacements):
    """Return (header bytes, [(offset, size), ...], total size) for the rebuilt archive."""
    count = len(entries)
    cursor = align(8 + 8 * (count + 1))  # table + null attribute pointer
    header = bytearray(cursor)
    struct.pack_into("<4sI", header, 0, b"AFS\0", count)
    layout = []
    for i, (_, size) in enumerate(entries):
        if i in replacements:
            size = os.path.getsize(replacements[i])
        if align(size) // SECTOR > MAX_SECTORS:
            raise InstallError(f"entry {i} is larger than the AFS directory allows")
        # The game sums sector counts from the first entry, so entry 0 always
        # needs a real offset; other empty slots are written as 0 like the emulator.
        offset = cursor if size or i == 0 else 0
        struct.pack_into("<II", header, 8 + i * 8, offset, size)
        layout.append((offset, size))
        cursor += align(size)
    if cursor > 0xFFFFFFFF:
        raise InstallError("rebuilt archive would exceed 4 GiB")
    return bytes(header), layout, cursor


def copy_bytes(src, dst, length):
    while length:
        chunk = src.read(min(length, 1 << 20))
        if not chunk:
            raise InstallError("unexpected end of file while copying")
        dst.write(chunk)
        length -= len(chunk)


def build_afs(source, replacements, output):
    entries = read_afs(source)
    header, layout, total = plan_afs(entries, replacements)
    with open(source, "rb") as src, open(output, "wb") as out:
        out.write(header)
        for i, (offset, size) in enumerate(layout):
            if not size:
                continue
            assert out.tell() == offset
            if i in replacements:
                with open(replacements[i], "rb") as f:
                    copy_bytes(f, out, size)
            else:
                src.seek(entries[i][0])
                copy_bytes(src, out, size)
            out.write(bytes(align(size) - size))
        assert out.tell() == total
        out.flush()
        os.fsync(out.fileno())


def check_afs(source, replacements, built):
    """Re-read the built archive the way the game does and compare every entry."""
    original, rebuilt = read_afs(source), read_afs(built)
    if len(original) != len(rebuilt):
        raise InstallError(f"{built}: entry count changed")
    position = rebuilt[0][0]
    with open(source, "rb") as src, open(built, "rb") as out:
        for i, (offset, size) in enumerate(rebuilt):
            if size and offset != position:
                raise InstallError(f"{built}: entry {i} is out of sector order")
            if i in replacements:
                want = Path(replacements[i]).read_bytes()
            else:
                src.seek(original[i][0])
                want = src.read(original[i][1])
            out.seek(position)
            if out.read(size) != want or size != len(want):
                raise InstallError(f"{built}: entry {i} does not match its source")
            position += align(size)
    if position != os.path.getsize(built):
        raise InstallError(f"{built}: unexpected trailing data")


# ---------------------------------------------------------------- packs

def kind(head):
    if head[:4] == b"RIFF":
        return "wav"
    if head[:2] == b"\x80\x00":
        return "adx"
    if head[:4] == b"AIXF":
        return "aix"
    return "other"


def adx_channels(head):
    return head[7]


def wav_problem(data):
    if data[8:12] != b"WAVE":
        return "is not a WAVE file"
    position, seen = 12, {}
    while position + 8 <= len(data):
        tag, size = data[position:position + 4], struct.unpack_from("<I", data, position + 4)[0]
        if tag in (b"fmt ", b"data"):
            if position + 8 + size > len(data):
                return "is cut short"
            seen[tag] = position + 8
        position += 8 + size + (size & 1)
    if len(seen) < 2:
        return "has no sound data"
    if struct.unpack_from("<H", data, seen[b"fmt "])[0] != 1:
        return "is not PCM, which the game cannot play"
    return None


def audio_problem(data, old):
    """Why `data` cannot replace an entry that starts with `old`, or None."""
    if not data:
        return "is empty"
    if kind(data) == "wav":
        return wav_problem(data)
    if kind(data) == "other" and kind(old) != "other":
        return "is not audio the game can play"
    if kind(data) == "adx" and (len(data) < 20 or struct.unpack_from(">H", data, 2)[0] + 4 >= len(data)):
        return "is cut short"
    return None


def scan_packs(packs):
    """Return ({archive: {index: Path}}, {relative file: Path}) with later packs winning."""
    archives, loose = {}, {}
    for pack in packs:
        roots = sorted(p for p in Path(pack).rglob("*")
                       if p.is_dir() and p.name.lower() == "afs" and p.parent.name.lower() == "femulator")
        if not roots:
            raise InstallError(f"no FEmulator/AFS folder found under {pack}")
        if len(roots) > 1:
            raise InstallError(f"{pack} holds several mods; pass each mod folder with its own --pack:\n  "
                               + "\n  ".join(str(r.parent.parent) for r in roots))
        for folder in sorted(p for p in roots[0].iterdir() if p.is_dir()):
            chosen = {}
            for file in sorted(p for p in folder.rglob("*") if p.is_file()):
                match = re.match(r"\d+", file.name)
                if not match:
                    continue
                index = int(match[0])
                if index in chosen:
                    raise InstallError(f"{folder}: two files for entry {index}")
                chosen[index] = file
            archives.setdefault(folder.name.lower(), {}).update(chosen)
        for redirect in (p for p in roots[0].parent.parent.iterdir()
                         if p.is_dir() and p.name.lower() == "redirector"):
            for file in sorted(p for p in redirect.rglob("*") if p.is_file()):
                loose[file.relative_to(redirect).as_posix().lower()] = file
    return archives, loose


# ---------------------------------------------------------------- game

def find_game(path):
    game = Path(path).resolve()
    if not game.is_dir():
        raise InstallError(f"{game} is not a folder")
    for child in game.iterdir():
        if child.is_dir() and child.name.lower() == "data":
            return game
    raise InstallError(f"{game} has no data folder; pass the folder that contains sh3.exe")


def game_files(game):
    """{lower-case relative path: Path}, so lookups work on case-sensitive filesystems."""
    found = {}
    data = next(p for p in game.iterdir() if p.is_dir() and p.name.lower() == "data")
    for file in data.rglob("*"):
        if file.is_file() and not file.name.endswith(".sh3tmp"):
            key = file.relative_to(game).as_posix().lower()
            if key in found:
                raise InstallError(f"two files differ only by case: {found[key]} and {file}")
            found[key] = file
    return found


def read_json(file):
    try:
        value = json.loads(file.read_text(encoding="utf-8"))
    except ValueError as error:
        raise InstallError(f"{file} is damaged ({error})")
    if not isinstance(value, dict):
        raise InstallError(f"{file} is damaged")
    return value


def write_json(file, value):
    temp = file.with_name(file.name + ".sh3tmp")
    temp.write_text(json.dumps(value, indent=2, sort_keys=True), encoding="utf-8")
    os.replace(temp, file)


def save_manifest(backup, manifest):
    backup.mkdir(parents=True, exist_ok=True)
    write_json(backup / MANIFEST, manifest)


def open_backup(game, override, write=True):
    """Find this game's backup folder and manifest, refusing one that belongs to another game."""
    marker = read_json(game / MARKER) if (game / MARKER).exists() else None
    if marker and not all(isinstance(marker.get(k), str) for k in ("id", "backup", "relative")):
        raise InstallError(f"{game / MARKER} is damaged")
    if override:
        places = [Path(override)]
    else:
        places = [game.with_name(game.name + "_audio_backup")]
        if marker:
            # As recorded first, then relative to the game in case both were moved together.
            places = [Path(marker["backup"]), game / marker["relative"], *places]
    backup = None
    for place in places:
        place = place.resolve()
        if place == game or game in place.parents:
            raise InstallError("keep the backup outside the game folder; the game indexes every file inside it")
        if (place / MANIFEST).exists():
            found = read_json(place / MANIFEST)
            if not marker or found.get("id") == marker["id"] or override:
                backup, manifest = place, found
                break
    if backup is None:
        if marker:
            raise InstallError(f"this game has the audio mod installed, but its backup is not at {marker['backup']}. "
                               "Pass its location with --backup.")
        return places[0].resolve(), {"game": str(game), "id": uuid.uuid4().hex, "files": {}}

    if not manifest["files"]:
        if marker and manifest.get("id") != marker["id"]:
            raise InstallError(f"{backup} is not the backup {game / MARKER} refers to")
        if marker and write:  # a restore that was interrupted right at the end
            (game / MARKER).unlink()
        return backup, {"game": str(game), "id": uuid.uuid4().hex, "files": {}}
    same_path = Path(manifest["game"]) == game
    if marker:
        if manifest.get("id") != marker["id"]:
            raise InstallError(f"{backup} belongs to another game folder ({manifest['game']})")
        other = Path(manifest["game"]) / MARKER
        if not same_path and other.exists() and read_json(other).get("id") == marker["id"]:
            raise InstallError(f"this folder is a copy of {manifest['game']}, which owns the backup. "
                               "Work there, or restore it before copying.")
    elif not same_path:
        raise InstallError(f"{backup} belongs to another game folder ({manifest['game']})")
    if write and (not marker or not same_path or Path(marker["backup"]) != backup):
        manifest["game"] = str(game)
        manifest.setdefault("id", uuid.uuid4().hex)  # installs made before IDs existed
        save_manifest(backup, manifest)
        write_marker(game, backup, manifest)
    return backup, manifest


def write_marker(game, backup, manifest):
    try:
        relative = os.path.relpath(backup, game)
    except ValueError:  # different Windows drives
        relative = str(backup)
    write_json(game / MARKER, {"id": manifest["id"], "backup": str(backup), "relative": relative})


def original_of(game, backup, manifest, key, live):
    """Path of the pristine file: the backup if we already replaced it, else the live file."""
    record = manifest["files"].get(key)
    if not record:
        return live
    saved = backup / record["path"]
    if not saved.exists() or sha256(saved) != record["original"]:
        raise InstallError(f"backup of {record['path']} is missing or damaged in {backup}")
    current = sha256(live)
    if current not in (record["installed"], record["original"]):
        raise InstallError(f"{record['path']} was changed by something else since the last install. "
                           f"Run restore --force first if you want the backed-up original back.")
    return saved


def review(name, source, entries, replacements, wav_limit=SD_WAV_LIMIT):
    """Return (warnings, problems, whether every replacement is already in the archive)."""
    notes, problems, present = [], [], True
    with open(source, "rb") as archive:
        for i, file in sorted(replacements.items()):
            new = file.read_bytes()
            archive.seek(entries[i][0])
            old = archive.read(entries[i][1])
            present = present and new == old
            problem = audio_problem(new, old)
            if problem:
                problems.append(f"{name} entry {i}: {file} {problem}")
                continue
            if name == "sd.afs" and kind(new) == "wav" and sd_read_size(len(new)) > wav_limit:
                hint = " (use --sound-buffer)" if wav_limit < SD_WAV_LIMIT_PATCHED else ""
                problems.append(f"{name} entry {i}: {file} is {len(new)} bytes; the game reads "
                                f"{sd_read_size(len(new))} into its {wav_limit}-byte sound buffer{hint}")
                continue
            if old and kind(new) != kind(old):
                notes.append(f"entry {i}: {kind(old)} replaced by {kind(new)}")
            elif kind(new) == "adx" and len(old) > 7 and adx_channels(new) != adx_channels(old):
                notes.append(f"entry {i}: ADX channels {adx_channels(old)} -> {adx_channels(new)}")
    return notes, problems, present


def put(game, backup, manifest, key, live, source, write):
    """Back up `live` if needed, then atomically replace it using write(temp path)."""
    relative = live.relative_to(game).as_posix()
    saved = backup / relative
    if key not in manifest["files"]:
        if saved.exists() and sha256(saved) != sha256(live):
            raise InstallError(f"{saved} already exists but is not in the manifest; move it aside first")
        saved.parent.mkdir(parents=True, exist_ok=True)
        partial = saved.with_name(saved.name + ".sh3tmp")
        shutil.copy2(live, partial)
        digest = sha256(partial)
        if digest != sha256(live):
            raise InstallError(f"backup of {relative} does not match the original")
        os.replace(partial, saved)
        manifest["files"][key] = {"path": relative, "original": digest, "installed": digest}
        save_manifest(backup, manifest)
        if not (game / MARKER).exists():  # only once the manifest it points to exists
            write_marker(game, backup, manifest)
        source = saved
    temp = live.with_name(live.name + ".sh3tmp")
    try:
        write(source, temp)
        digest = sha256(temp)
        # Record the new hash first: if we stop before the swap, the live file is
        # still the original, which is accepted as well.
        manifest["files"][key]["installed"] = digest
        save_manifest(backup, manifest)
        os.replace(temp, live)
    finally:
        temp.unlink(missing_ok=True)


def find_exe(game):
    for child in game.iterdir():
        if child.is_file() and child.name.lower() == "sh3.exe":
            return child
    raise InstallError(f"{game} has no sh3.exe")


def creature_pitch_state(data):
    """'original', 'patched', or None when the bytes are not the ones this patch was made for."""
    at, check = CREATURE_PITCH_CHECK
    site, expect = CREATURE_PITCH_SITE
    offset, old, new = CREATURE_PITCH_BYTE
    if data[at:at + len(check)] != check:
        return None
    body = bytearray(data[site:site + len(expect)])
    value = body[offset - site]
    body[offset - site] = old
    if bytes(body) != expect or value not in (old, new):
        return None
    return "original" if value == old else "patched"


def sound_buffer_state(data):
    """'original', 'patched', or None when the bytes are not the ones this patch was made for."""
    site, expect = SOUND_BUFFER_SITE
    body = bytearray(data[site:site + len(expect)])
    if len(body) != len(expect):
        return None
    values = []
    for at, old, new, extra in ((*SOUND_BUFFER_SIZE, 0x3F), (*SOUND_BUFFER_FILL, 0)):
        values.append(int.from_bytes(body[at - site:at - site + 4], "little") - extra)
        body[at - site:at - site + 4] = (old + extra).to_bytes(4, "little")
    if bytes(body) != expect:
        return None
    if values == [SOUND_BUFFER_SIZE[1], SOUND_BUFFER_FILL[1]]:
        return "original"
    if values == [SOUND_BUFFER_SIZE[2], SOUND_BUFFER_FILL[2]]:
        return "patched"
    return None


def apply_creature_pitch(data):
    offset, _, new = CREATURE_PITCH_BYTE
    data[offset] = new


def apply_sound_buffer(data):
    for at, _, new, extra in ((*SOUND_BUFFER_SIZE, 0x3F), (*SOUND_BUFFER_FILL, 0)):
        data[at:at + 4] = (new + extra).to_bytes(4, "little")


# name -> (state function, apply function, description)
EXE_PATCHES = {
    "creature-pitch": (creature_pitch_state, apply_creature_pitch,
                       "creature pitch range +0..12.4 % -> +0..6.2 % (PS2: +0..5.9 %)"),
    "sound-buffer": (sound_buffer_state, apply_sound_buffer,
                     f"sd.afs sound buffer {SD_WAV_LIMIT} -> {SD_WAV_LIMIT_PATCHED} bytes"),
}


def patch_exe(source, temp, names):
    data = bytearray(source.read_bytes())
    for name in names:
        state, apply, _ = EXE_PATCHES[name]
        if state(data) != "original":
            raise InstallError(f"{source} is not the sh3.exe 1.0.0.1 code the {name} patch expects")
        apply(data)
    temp.write_bytes(data)


# ---------------------------------------------------------------- commands

def install(args):
    game = find_game(args.game)
    backup, manifest = open_backup(game, args.backup, write=not args.dry_run)
    archives, loose = scan_packs(args.pack)
    files = game_files(game)
    jobs, missing, problems, fresh, need = [], [], [], [], 0

    for name, replacements in sorted(archives.items()):
        targets = [k for k in files if k.rsplit("/", 1)[-1] == name]
        if not targets:
            missing.append(name)
        for key in targets:
            source = original_of(game, backup, manifest, key, files[key])
            entries = read_afs(source)
            extra = sorted(i for i in replacements if i >= len(entries))
            if extra:
                raise InstallError(f"{files[key]} has {len(entries)} entries but the pack replaces {extra}. "
                                   "This is probably not the archive the pack was made for.")
            _, _, total = plan_afs(entries, replacements)
            need += total + (0 if key in manifest["files"] else source.stat().st_size)
            print(f"{key}: {len(replacements)} of {len(entries)} entries, "
                  f"{source.stat().st_size / 1e6:.1f} -> {total / 1e6:.1f} MB")
            limit = SD_WAV_LIMIT_PATCHED if args.sound_buffer or args.runtime_patches else SD_WAV_LIMIT
            notes, bad, present = review(name, source, entries, replacements, limit)
            problems += bad
            if key not in manifest["files"]:
                fresh.append(present)
            for note in notes:
                print(f"  warning: {note}")
            jobs.append((key, source, replacements))

    exe = None
    patches = [n for n in EXE_PATCHES if getattr(args, n.replace("-", "_"), False)]
    if patches:
        live = find_exe(game)
        key = live.relative_to(game).as_posix().lower()
        source = original_of(game, backup, manifest, key, live)
        data = source.read_bytes()
        for n in patches:
            state = EXE_PATCHES[n][0](data)
            if state == "patched":
                raise InstallError(f"{live} already has the {n} change but there is no record of the "
                                   "original, so it cannot be backed up. Put the unpatched sh3.exe back first.")
            if state is None:
                raise InstallError(f"{live} is not sh3.exe 1.0.0.1 as the {n} patch expects; nothing was changed")
            print(f"{key}: {EXE_PATCHES[n][2]}")
        need += 0 if key in manifest["files"] else source.stat().st_size
        exe = (key, live, source)

    for name in missing:
        print(f"skipped {name}: no such archive in the game")
    if not jobs:
        raise InstallError("none of the pack's archives exist in this game folder")

    if problems:
        raise InstallError("the pack has files that cannot be used; nothing was changed:\n  " + "\n  ".join(problems))
    if not manifest["files"] and all(fresh):
        raise InstallError("this game already has the pack's sounds but there is no record of the originals, so "
                           "they cannot be backed up. If you have the old backup folder, pass it with --backup.")

    logos = []
    for key, file in sorted(loose.items()):
        if args.no_loose:
            continue
        if key not in files:
            print(f"skipped {key}: no such file in the game")
            continue
        original_of(game, backup, manifest, key, files[key])
        print(f"{key}: replaced by {file.stat().st_size} bytes")
        logos.append((key, file))

    # Archives this run no longer touches but an earlier run replaced.
    planned = {key for key, *_ in jobs} | {key for key, _ in logos} | ({exe[0]} if exe else set())
    stale = sorted(set(manifest["files"]) - planned)
    if stale:
        raise InstallError("an earlier install changed files this one does not: " + ", ".join(stale)
                           + "\nRun restore first.")
    if args.dry_run:
        print("dry run: nothing was written")
        return

    backup.mkdir(parents=True, exist_ok=True)
    for folder in (game, backup):
        if shutil.disk_usage(folder).free < need + (64 << 20):
            raise InstallError(f"not enough free space on {folder} (need about {need / 1e6:.0f} MB)")

    for key, source, replacements in jobs:
        def write(src, temp, replacements=replacements):
            build_afs(src, replacements, temp)
            check_afs(src, replacements, temp)
        put(game, backup, manifest, key, files[key], source, write)
    for key, file in logos:
        put(game, backup, manifest, key, files[key], None, lambda _, temp, file=file: shutil.copyfile(file, temp))
    if exe:
        put(game, backup, manifest, exe[0], exe[1], exe[2], lambda src, temp: patch_exe(src, temp, patches))
    print(f"installed {len(jobs)} archives and {len(logos)} loose files"
          f"{' and the sh3.exe patches ' + ', '.join(patches) if exe else ''}; originals are in {backup}")


def verify(args):
    game = find_game(args.game)
    backup, manifest = open_backup(game, args.backup)
    records, bad = manifest["files"], 0
    if not records:
        print("nothing is installed")
        return
    for record in records.values():
        live, saved = game / record["path"], backup / record["path"]
        state = []
        if not live.exists() or sha256(live) != record["installed"]:
            state.append("game file differs from what was installed")
        if not saved.exists() or sha256(saved) != record["original"]:
            state.append("backup is missing or damaged")
        if state:
            bad += 1
            print(f"{record['path']}: {'; '.join(state)}")
    if bad:
        raise InstallError(f"{bad} of {len(records)} files have problems")
    print(f"{len(records)} installed files and their backups are intact")


def restore(args):
    game = find_game(args.game)
    backup, manifest = open_backup(game, args.backup)
    if not manifest["files"]:
        print("nothing to restore")
        return
    # Check everything before touching anything.
    for record in manifest["files"].values():
        saved, live = backup / record["path"], game / record["path"]
        if not saved.exists() or sha256(saved) != record["original"]:
            raise InstallError(f"backup of {record['path']} is missing or damaged; nothing was restored")
        if live.exists() and not args.force and sha256(live) not in (record["installed"], record["original"]):
            raise InstallError(f"{record['path']} was changed by something else; use --force to overwrite it")
    count = len(manifest["files"])
    for key, record in list(manifest["files"].items()):
        saved, live = backup / record["path"], game / record["path"]
        temp = live.with_name(live.name + ".sh3tmp")
        try:
            shutil.copy2(saved, temp)
            if sha256(temp) != record["original"]:
                raise InstallError(f"could not copy {record['path']} back")
            os.replace(temp, live)
        finally:
            temp.unlink(missing_ok=True)
        del manifest["files"][key]
        save_manifest(backup, manifest)
        saved.unlink()
    # Nothing is left to protect: forget this install and tidy up empty folders.
    (game / MARKER).unlink(missing_ok=True)
    (backup / MANIFEST).unlink()
    for folder in sorted((p for p in backup.rglob("*") if p.is_dir()), reverse=True) + [backup]:
        if not any(folder.iterdir()):
            folder.rmdir()
    print(f"restored {count} files")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    for name, function in (("install", install), ("verify", verify), ("restore", restore)):
        sub = commands.add_parser(name)
        sub.set_defaults(run=function)
        sub.add_argument("--game", required=True, help="folder that contains sh3.exe")
        sub.add_argument("--backup", help="where originals are kept (default: <game>_audio_backup)")
        if name == "install":
            sub.add_argument("--pack", required=True, action="append",
                             help="extracted mod folder; repeat for several, later ones win")
            sub.add_argument("--no-loose", action="store_true", help="skip the pack's startup logos")
            sub.add_argument("--creature-pitch", action="store_true",
                             help="patch sh3.exe so creature sounds vary in pitch as on the PS2")
            sub.add_argument("--sound-buffer", action="store_true",
                             help="patch sh3.exe so sd.afs sounds up to 8 MB fit its sound buffer")
            sub.add_argument("--runtime-patches", action="store_true",
                             help="leave sh3.exe alone; the SH3 dsound.dll plugin patches pitch and buffer in memory")
            sub.add_argument("--dry-run", action="store_true", help="report what would change and stop")
        if name == "restore":
            sub.add_argument("--force", action="store_true", help="overwrite files changed since the install")
    args = parser.parse_args(argv)
    try:
        args.run(args)
    except (InstallError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
