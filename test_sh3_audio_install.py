"""Run with: python3 -m unittest -v"""
import contextlib
import hashlib
import io
import json
import random
import shutil
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sh3_audio_install as tool


def make_afs(path, blobs, attributes=True):
    """Archive with a large first offset and a filename table, like CRI's own tools produce."""
    offset = 0x8000
    header, body = bytearray(offset), bytearray()
    struct.pack_into("<4sI", header, 0, b"AFS\0", len(blobs))
    for i, blob in enumerate(blobs):
        struct.pack_into("<II", header, 8 + i * 8, offset + len(body) if blob else 0, len(blob))
        body += blob + bytes(-len(blob) % 2048)
    if attributes:
        struct.pack_into("<II", header, 8 + len(blobs) * 8, offset + len(body), len(blobs) * 48)
        body += bytes(len(blobs) * 48)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + body)


def game_read(path):
    """Independent reader: only the first offset and the sizes are trusted, as in the game."""
    data = path.read_bytes()
    count = struct.unpack_from("<I", data, 4)[0]
    position, result = struct.unpack_from("<I", data, 8)[0], []
    for i in range(count):
        size = struct.unpack_from("<I", data, 12 + i * 8)[0]
        result.append(data[position:position + size])
        position += (size + 2047) // 2048 * 2048
    return result


def adx(size, channels=2):
    return bytes([0x80, 0, 0, 24, 3, 18, 4, channels]) + random.randbytes(size - 8)


def wav(size):
    """PCM WAV of exactly `size` bytes."""
    return (b"RIFF" + struct.pack("<I", size - 8) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 16000, 32000, 2, 16)
            + b"data" + struct.pack("<I", size - 44) + random.randbytes(size - 44))


class Base(unittest.TestCase):
    def setUp(self):
        random.seed(3)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.game, self.pack = self.root / "SH3", self.root / "pack"
        self.sd = [wav(random.randint(44, 9000)) for _ in range(40)]
        self.sd[7] = b""
        self.sd[9] = wav(4096)
        self.bgm = [adx(5000), adx(2048), b"PACK" + random.randbytes(3000)]
        self.sd_path = self.game / "data/sound/sd.afs"
        self.bgm_path = self.game / "data/sound/demo_afs/BGM.AFS"
        make_afs(self.sd_path, self.sd)
        make_afs(self.bgm_path, self.bgm, attributes=False)
        (self.game / "data/pic").mkdir()
        (self.game / "data/pic/konami.bmp").write_bytes(b"old logo")
        self.before = self.snapshot()
        self.backup = self.root / "SH3_audio_backup"

    def add(self, archive, name, data, pack=None):
        file = (pack or self.pack) / "FEmulator/AFS" / archive / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
        return data

    def snapshot(self):
        return {p.relative_to(self.game).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.game.rglob("*") if p.is_file() and p.name != tool.MARKER}

    def run_tool(self, command, *extra, ok=True):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = tool.main([command, "--game", str(self.game), *extra])
        self.assertEqual(code, 0 if ok else 1, out.getvalue())
        return out.getvalue()

    def install(self, *extra, **kw):
        return self.run_tool("install", "--pack", str(self.pack), *extra, **kw)


class Tests(Base):
    def test_grow_shrink_and_untouched(self):
        want = list(self.sd)
        for i, size in ((0, 50000), (5, 44), (9, 2048), (20, 2049), (39, 70001)):
            want[i] = self.add("sd.afs", f"{i}.wav", wav(size))
        self.install()
        self.assertEqual(game_read(self.sd_path), want)
        self.assertEqual(self.snapshot()["data/sound/demo_afs/BGM.AFS"], self.before["data/sound/demo_afs/BGM.AFS"])

    def test_first_entry_empty(self):
        self.sd[0] = b""
        make_afs(self.sd_path, self.sd)
        self.sd[3] = self.add("sd.afs", "3.wav", wav(9999))
        self.install()
        self.assertEqual(game_read(self.sd_path), self.sd)

    def test_matches_reloaded_emulator_layout(self):
        """Offsets as computed by AfsBuilder.Build in FileEmulationFramework."""
        self.add("sd.afs", "4.wav", wav(12345))
        self.install()
        data, offset = self.sd_path.read_bytes(), tool.align(8 + 8 * 41)
        for i in range(40):
            size = 12345 if i == 4 else len(self.sd[i])
            self.assertEqual(struct.unpack_from("<II", data, 8 + i * 8), (offset if size else 0, size))
            offset += tool.align(size)
        self.assertEqual(len(data), offset)

    def test_names_case_and_prefixes(self):
        self.bgm[1] = self.add("bgm.afs", "1_SH3_ADX_50000.adx", adx(8000))
        self.install()
        self.assertEqual(game_read(self.bgm_path), self.bgm)

    def test_restore_is_exact(self):
        self.add("sd.afs", "1.wav", wav(30000))
        logo = self.pack / "Redirector/data/pic/Konami.bmp"
        logo.parent.mkdir(parents=True)
        logo.write_bytes(b"")
        self.install()
        self.assertEqual((self.game / "data/pic/konami.bmp").read_bytes(), b"")
        self.run_tool("verify")
        self.run_tool("restore")
        self.assertEqual(self.snapshot(), self.before)

    def test_reinstall_starts_from_originals(self):
        self.add("sd.afs", "1.wav", wav(30000))
        self.install()
        first = self.snapshot()
        self.install()
        self.assertEqual(self.snapshot(), first)
        self.run_tool("restore")
        self.assertEqual(self.snapshot(), self.before)

    def test_later_pack_wins(self):
        self.add("bgm.afs", "0.adx", adx(100))
        self.bgm[1] = self.add("bgm.afs", "1.adx", adx(200))
        self.bgm[0] = self.add("bgm.afs", "000_voice.adx", adx(300), self.root / "voice")
        self.install("--pack", str(self.root / "voice"))
        self.assertEqual(game_read(self.bgm_path), self.bgm)

    def test_dry_run_writes_nothing(self):
        self.add("sd.afs", "1.wav", wav(30000))
        self.install("--dry-run")
        self.assertEqual(self.snapshot(), self.before)
        self.assertFalse(self.backup.exists())

    def test_refusals_leave_game_alone(self):
        self.add("sd.afs", "40.wav", wav(100))
        self.assertIn("40", self.install(ok=False))
        self.assertEqual(self.snapshot(), self.before)
        self.install("--backup", str(self.game / "bak"), ok=False)
        self.assertEqual(self.snapshot(), self.before)

    def test_foreign_change_is_not_overwritten(self):
        self.add("sd.afs", "1.wav", wav(30000))
        self.install()
        self.sd_path.write_bytes(self.sd_path.read_bytes() + b"x")
        changed = self.snapshot()
        self.install(ok=False)
        self.run_tool("verify", ok=False)
        self.run_tool("restore", ok=False)
        self.assertEqual(self.snapshot(), changed)
        self.run_tool("restore", "--force")
        self.assertEqual(self.snapshot(), self.before)

    def test_damaged_backup_blocks_restore(self):
        self.add("sd.afs", "1.wav", wav(30000))
        self.install()
        (self.root / "SH3_audio_backup/data/sound/sd.afs").write_bytes(b"junk")
        installed = self.snapshot()
        self.run_tool("restore", ok=False)
        self.assertEqual(self.snapshot(), installed)

    def test_warnings(self):
        self.add("sd.afs", "2.adx", adx(100))
        self.add("bgm.afs", "0.adx", adx(100, channels=1))
        out = self.install()
        for text in ("wav replaced by adx", "channels 2 -> 1"):
            self.assertIn(text, out)

    def test_wav_over_the_sound_buffer_is_refused(self):
        self.assertEqual(tool.sd_read_size(4096), 6144)        # the game reads one sector more than whole sectors
        self.add("sd.afs", "1.wav", wav(tool.SD_WAV_LIMIT))   # a whole buffer of sectors + 1 more
        self.assertIn("use --sound-buffer", self.install(ok=False))
        self.add("sd.afs", "1.wav", wav(tool.SD_WAV_LIMIT - 1))
        self.install()


class BackupIdentity(Base):
    """A backup must always be found, and never used for the wrong game."""

    def setUp(self):
        super().setUp()
        self.add("sd.afs", "1.wav", wav(30000))

    def move(self, name="Moved"):
        self.game = self.game.rename(self.root / name)

    def test_moved_game_keeps_its_originals(self):
        self.install()
        installed = self.snapshot()
        self.move()
        self.run_tool("verify")
        self.install()
        self.assertEqual(self.snapshot(), installed)
        self.assertFalse((self.root / "Moved_audio_backup").exists())
        self.move("Again")
        self.run_tool("restore")
        self.assertEqual(self.snapshot(), self.before)

    def test_game_and_backup_moved_together(self):
        self.install()
        self.root = self.root.rename(self.root.with_name(self.root.name + "x"))
        self.addCleanup(shutil.rmtree, self.root)
        self.game = self.root / "SH3"
        self.run_tool("restore")
        self.assertEqual(self.snapshot(), self.before)

    def test_missing_backup_is_reported_not_replaced(self):
        self.install()
        installed = self.snapshot()
        self.backup.rename(self.root / "elsewhere")
        for command in ("verify", "restore"):
            self.assertIn("--backup", self.run_tool(command, ok=False))
        self.install(ok=False)
        self.assertFalse(self.backup.exists())
        self.assertEqual(self.snapshot(), installed)
        self.run_tool("restore", "--backup", str(self.root / "elsewhere"))
        self.assertEqual(self.snapshot(), self.before)

    def test_modded_files_are_never_taken_as_originals(self):
        """Even with every record lost."""
        self.install()
        installed = self.snapshot()
        (self.game / tool.MARKER).unlink()
        self.move()
        self.assertIn("no record of the originals", self.install(ok=False))
        self.assertEqual(self.snapshot(), installed)

    def test_two_games_cannot_share_a_backup(self):
        shared = ("--backup", str(self.root / "shared"))
        self.install(*shared)
        first, saved = self.game, {p: p.read_bytes() for p in (self.root / "shared").rglob("*") if p.is_file()}
        self.game = self.root / "Two"
        make_afs(self.game / "data/sound/sd.afs", [wav(3000) for _ in range(40)])
        second = self.snapshot()
        self.assertIn("another game", self.install(*shared, ok=False))
        self.run_tool("verify", *shared, ok=False)
        self.run_tool("restore", "--force", *shared, ok=False)
        self.assertEqual(self.snapshot(), second)
        self.install()  # with its own backup this is fine
        self.run_tool("restore", "--force", *shared, ok=False)
        self.assertEqual({p: p.read_bytes() for p in (self.root / "shared").rglob("*") if p.is_file()}, saved)
        self.game = first
        self.run_tool("restore", *shared)
        self.assertEqual(self.snapshot(), self.before)

    def test_copy_of_an_installed_game_cannot_use_up_the_backup(self):
        self.install()
        original, self.game = self.game, self.root / "Copy"
        shutil.copytree(original, self.game)
        self.assertIn("copy of", self.run_tool("restore", "--force", ok=False))
        self.game = original
        self.run_tool("restore")
        self.assertEqual(self.snapshot(), self.before)

    def test_install_from_before_ids_is_adopted(self):
        self.install()
        (self.game / tool.MARKER).unlink()
        manifest = json.loads((self.backup / tool.MANIFEST).read_text())
        del manifest["id"]
        (self.backup / tool.MANIFEST).write_text(json.dumps(manifest))
        self.run_tool("verify")
        self.move()
        self.run_tool("restore")
        self.assertEqual(self.snapshot(), self.before)

    def test_restore_leaves_nothing_behind(self):
        self.install()
        self.run_tool("restore")
        self.assertFalse(self.backup.exists())
        self.assertFalse((self.game / tool.MARKER).exists())
        self.install()

    def test_interruption_at_every_step(self):
        """Kill install and restore at each file operation; a rerun must always recover."""
        for command in ("install", "restore"):
            for step in range(60):
                with self.subTest(command=command, step=step):
                    if command == "restore":
                        self.install()
                    finished = self.interrupt(command, step)
                    self.run_tool("install", "--pack", str(self.pack))
                    self.run_tool("verify")
                    self.run_tool("restore")
                    self.assertEqual(self.snapshot(), self.before)
                    self.assertFalse(self.backup.exists())
                if finished:
                    break
            else:
                self.fail("never ran to completion")

    def interrupt(self, command, step):
        class Killed(BaseException):
            pass
        count = 0

        def wrap(real):
            def call(*a, **k):
                nonlocal count
                count += 1
                if count > step:
                    raise Killed
                return real(*a, **k)
            return call

        def partial_copy(src, dst, **k):  # dies halfway through a copy
            nonlocal count
            count += 1
            if count > step:
                data = Path(src).read_bytes()
                Path(dst).write_bytes(data[:len(data) // 2])
                raise Killed
            return real_copy(src, dst, **k)
        real_copy = tool.shutil.copy2
        with mock.patch.object(tool.os, "replace", wrap(tool.os.replace)), \
                mock.patch.object(tool.shutil, "copy2", partial_copy), \
                mock.patch.object(Path, "unlink", wrap(Path.unlink)):
            try:
                args = ["--pack", str(self.pack)] if command == "install" else []
                with contextlib.redirect_stdout(io.StringIO()):
                    tool.main([command, "--game", str(self.game), *args])
                return True
            except Killed:
                return False


class BadAudio(Base):
    def test_unusable_files_stop_the_install(self):
        good = wav(5000)
        bad = {"empty": b"", "other": b"not audio at all", "short": good[:3000], "header": good[:40],
               "float": good[:20] + b"\x03" + good[21:], "riff": b"RIFF\0\0\0\0AVI " + bytes(50)}
        for name, data in bad.items():
            with self.subTest(name):
                self.add("sd.afs", "1.wav", data)
                self.add("sd.afs", "2.wav", good)
                self.assertIn("entry 1", self.install(ok=False))
                self.assertEqual(self.snapshot(), self.before)
                self.assertFalse(self.backup.exists())

    def test_short_adx(self):
        self.add("bgm.afs", "0.adx", adx(60)[:20])
        self.assertIn("cut short", self.install(ok=False))

    def test_non_audio_entries_can_still_be_replaced(self):
        self.bgm[2] = self.add("bgm.afs", "2.pack", b"PACK" + random.randbytes(500))
        self.install()
        self.assertEqual(game_read(self.bgm_path), self.bgm)


class CreaturePitch(Base):
    def setUp(self):
        super().setUp()
        exe = bytearray(random.randbytes(0xF0000))
        for at, code in (tool.CREATURE_PITCH_CHECK, tool.CREATURE_PITCH_SITE):
            exe[at:at + len(code)] = code
        self.exe = self.game / "sh3.exe"
        self.exe.write_bytes(exe)
        self.original = bytes(exe)
        self.before = self.snapshot()
        self.add("sd.afs", "1.wav", wav(3000))

    def test_patch_changes_one_byte_and_restores(self):
        self.install("--creature-pitch")
        new = self.exe.read_bytes()
        diff = [i for i in range(len(new)) if new[i] != self.original[i]]
        self.assertEqual(diff, [0xEE675])
        self.assertEqual(new[0xEE675], 0x3F)
        self.run_tool("verify")
        self.install("--creature-pitch")                      # reinstall starts from the backed-up original
        self.assertEqual(self.exe.read_bytes(), new)
        self.run_tool("restore")
        self.assertEqual(self.snapshot(), self.before)

    def test_dry_run_and_no_flag_leave_exe_alone(self):
        self.install("--creature-pitch", "--dry-run")
        self.install()
        self.assertEqual(self.exe.read_bytes(), self.original)

    def test_dropping_the_flag_later_needs_a_restore(self):
        self.install("--creature-pitch")
        self.assertIn("Run restore first", self.install(ok=False))

    def test_unknown_or_already_patched_exe_is_refused(self):
        for offset, value in ((0xEE654, 0x00), (0xEE675, 0x3F)):
            exe = bytearray(self.original)
            exe[offset] = value
            self.exe.write_bytes(exe)
            self.install("--creature-pitch", ok=False)
            self.assertEqual(self.exe.read_bytes(), exe)
            self.assertFalse(self.backup.exists())


class SoundBuffer(Base):
    def setUp(self):
        super().setUp()
        exe = bytearray(random.randbytes(0xF0000))
        for at, code in (tool.CREATURE_PITCH_CHECK, tool.CREATURE_PITCH_SITE, tool.SOUND_BUFFER_SITE):
            exe[at:at + len(code)] = code
        self.exe = self.game / "sh3.exe"
        self.exe.write_bytes(exe)
        self.original = bytes(exe)
        self.before = self.snapshot()

    def test_big_wav_needs_and_gets_the_patch(self):
        self.add("sd.afs", "1.wav", wav(3 << 20))
        self.install(ok=False)
        self.assertEqual(self.exe.read_bytes(), self.original)
        self.install("--sound-buffer", "--creature-pitch")
        new = self.exe.read_bytes()
        diff = [i for i in range(len(new)) if new[i] != self.original[i]]
        self.assertEqual(diff, [0xEE675, 0xEEF31, 0xEEF32, 0xEEF4C, 0xEEF4D])
        self.assertEqual(int.from_bytes(new[0xEEF30:0xEEF34], "little"), 0x800000 + 0x3F)
        self.assertEqual(int.from_bytes(new[0xEEF4B:0xEEF4F], "little"), 0x200000)
        self.assertEqual(tool.sound_buffer_state(new), "patched")
        self.run_tool("verify")
        self.run_tool("restore")
        self.assertEqual(self.snapshot(), self.before)

    def test_runtime_patches_accept_big_wav_and_leave_exe_alone(self):
        self.add("sd.afs", "1.wav", wav(3 << 20))
        self.install("--runtime-patches")
        self.assertEqual(self.exe.read_bytes(), self.original)
        self.run_tool("verify")

    def test_unknown_or_already_patched_exe_is_refused(self):
        self.add("sd.afs", "1.wav", wav(3000))
        for offset, value in ((0xEEF36, 0x00), (0xEEF32, 0x80)):
            exe = bytearray(self.original)
            exe[offset] = value
            self.exe.write_bytes(exe)
            self.install("--sound-buffer", ok=False)
            self.assertEqual(self.exe.read_bytes(), exe)
            self.assertFalse(self.backup.exists())


if __name__ == "__main__":
    unittest.main()
