#!/usr/bin/env python3
"""Make Silent Hill 3 (PC) run without its installer's registry entries.

sh3.exe normally stops with "The game is not properly installed" unless
HKLM\\SOFTWARE\\KONAMI\\SILENT HILL 3 tells it where its files are. This replaces that
lookup, in sh3.exe and SH3Config.exe, with the folder the program is in. Saves and
settings go to its "savedata" folder. Nothing else in the programs changes.

    python3 sh3_noregistry.py [GAME FOLDER]             apply
    python3 sh3_noregistry.py [GAME FOLDER] --status
    python3 sh3_noregistry.py [GAME FOLDER] --restore

Put this file in the game folder and the folder argument can be left out.
Originals are kept next to the programs as *.registry. Needs only Python 3.8+.
The machine code below is built from noregistry.s.
"""
import argparse
import hashlib
import os
import shutil
import sys
from pathlib import Path

BACKUP = ".registry"

# The replaced function starts with this code; the rest is filled with int3.
GAME_PATH = bytes.fromhex(
    "53565789c36810080000e8bc21070083c40485c0746189c68dbe100400006800040000576a00ff15"
    "b4a1680085c0744b3d0004000073446a005456680004000057ff15b0a168005a85c0742f3d000400"
    "00732885d27424c6020081fb7c8869007513c70273617665c742046461746166c742085c0089f05f"
    "5e5bc331c0ebf8")
CONFIG_PATH = bytes.fromhex(
    "5356578b5c24106810080000e80622000083c40485c0746189c68dbe100400006800040000576a00"
    "ff152462420085c0744b3d0004000073446a005456680004000057ff15286242005a85c0742f3d00"
    "040000732885d27424c6020081fb947242007513c70273617665c742046461746166c742085c0089"
    "f05f5e5bc331c0ebf8")
CONFIG_PRESENT = bytes.fromhex("b801000000c3")  # mov eax, 1 / ret


class PatchError(Exception):
    pass


class Patch:
    def __init__(self, offset, length, original, code):
        self.offset, self.length, self.original = offset, length, original
        self.new = code + b"\xcc" * (length - len(code))

    def state(self, data):
        block = data[self.offset:self.offset + self.length]
        if block == self.new:
            return "patched"
        return "original" if hashlib.sha256(block).hexdigest() == self.original else "unknown"


class Program:
    def __init__(self, name, required, context, patches):
        # context: bytes the new code relies on (imports, malloc, the "save" string)
        self.name, self.required, self.context, self.patches = name, required, context, patches

    def state(self, data):
        if any(data[at:at + len(want) // 2] != bytes.fromhex(want) for at, want in self.context):
            return "unknown"
        states = {p.state(data) for p in self.patches}
        return states.pop() if len(states) == 1 else "unknown"

    def apply(self, data):
        out = bytearray(data)
        for p in self.patches:
            out[p.offset:p.offset + p.length] = p.new
        return bytes(out)


PROGRAMS = [
    Program("sh3.exe", True, [
        (0x28A1B0, "2ef32a0042f32a00"),                  # GetFullPathNameA, GetModuleFileNameA
        (0x262F9B, "ff353c9a0e07ff742408e8c5ffffff59"),  # malloc
        (0x29887C, "7361766500"),                        # "save"
    ], [
        Patch(0x1F0DD0, 0x1A9, "a9b484698080ecdd2e8ded177fb338904034639b7498f2f810b1588f69782ddf", GAME_PATH),
    ]),
    Program("SH3Config.exe", False, [
        (0x26224, "02030300ee020300"),                   # GetModuleFileNameA, GetFullPathNameA
        (0x0BA7F, "ff352c824300ff742408e8c5ffffff59"),   # malloc
        (0x27294, "7361766500"),                         # "save"
    ], [
        Patch(0x9868, 0x154, "182c680f9886f4876c2c899f594563d101a15412548f61d29e2bd36936b5035a", CONFIG_PATH),
        Patch(0x97EF, 0x60, "51fa4e62cca90ccfe1923d0e8956cc558988e6e2b07eb96991c7e81590f9a5fe", CONFIG_PRESENT),
    ]),
]


def find(folder, name):
    return next((p for p in sorted(folder.iterdir()) if p.is_file() and p.name.lower() == name.lower()), None)


def replace(path, data, like=None):
    """Write next to the target and swap, so it is never left half-written."""
    temp = path.with_name(path.name + ".tmp")
    try:
        temp.write_bytes(data)
        shutil.copystat(like, temp) if like else shutil.copymode(path, temp)
        if temp.read_bytes() != data:
            raise PatchError(f"could not write {temp}")
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def load(folder):
    found = []
    for program in PROGRAMS:
        path = find(folder, program.name)
        if path is None:
            if program.required:
                raise PatchError(f"no {program.name} in {folder}")
            continue
        data = path.read_bytes()
        found.append((program, path, data, program.state(data)))
    return found


def status(folder):
    for _, path, _, state in load(folder):
        print(f"{path.name}: " + {"original": "needs the registry", "patched": "does not need the registry",
                                  "unknown": "unrecognised version, cannot be patched"}[state])


def apply(folder):
    found = load(folder)
    # Decide everything before writing anything.
    for program, path, _, state in found:
        if state == "unknown" and program.required:
            raise PatchError(f"{path.name} is not a version this patch was made for; nothing was changed")
    todo = []
    for program, path, data, state in found:
        if state == "patched":
            print(f"{path.name}: already patched")
            continue
        if state == "unknown":
            print(f"{path.name}: unrecognised version, left alone")
            continue
        backup = path.with_name(path.name + BACKUP)
        if backup.exists() and backup.read_bytes() != data:
            raise PatchError(f"{backup.name} already exists and differs from {path.name}; move it aside first. "
                             "Nothing was changed")
        new = program.apply(data)
        if program.state(new) != "patched" or len(new) != len(data):
            raise PatchError(f"internal error patching {path.name}; nothing was changed")
        todo.append((path, backup, data, new))
    for path, backup, data, new in todo:
        if not backup.exists():
            replace(backup, data, like=path)
        replace(path, new)
        print(f"{path.name}: patched, original kept as {backup.name}")


def restore(folder):
    todo = []
    for program, path, data, state in load(folder):
        backup = path.with_name(path.name + BACKUP)
        if state != "patched":
            print(f"{path.name}: not patched")
            continue
        if not backup.exists() or program.state(backup.read_bytes()) != "original":
            raise PatchError(f"{backup.name} is missing or damaged; nothing was restored")
        if program.apply(backup.read_bytes()) != data:
            raise PatchError(f"{path.name} has other changes that {backup.name} lacks; nothing was restored")
        todo.append((path, backup))
    for path, backup in todo:
        replace(path, backup.read_bytes(), like=backup)
        backup.unlink()
        print(f"{path.name}: restored")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("game", nargs="?", default=Path(__file__).resolve().parent, help="folder with sh3.exe")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--status", action="store_true")
    group.add_argument("--restore", action="store_true")
    args = parser.parse_args(argv)
    folder = Path(args.game).resolve()
    try:
        if not folder.is_dir():
            raise PatchError(f"{folder} is not a folder")
        (status if args.status else restore if args.restore else apply)(folder)
    except (PatchError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
