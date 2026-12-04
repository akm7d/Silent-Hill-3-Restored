"""Set SH3_GAME to a game folder to also test against real, unpatched programs (copied, never modified)."""
import contextlib
import hashlib
import io
import os
import random
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import sh3_noregistry as tool


def fake(name, required):
    """A program with the same shape as the real ones, without shipping any game code."""
    data = bytearray(random.randbytes(4096))
    patches = [tool.Patch(at, n, hashlib.sha256(data[at:at + n]).hexdigest(), code)
               for at, n, code in ((512, 425, tool.GAME_PATH), (2048, 96, tool.CONFIG_PRESENT))]
    context = [(3000, data[3000:3008].hex())]
    return tool.Program(name, required, context, patches), bytes(data)


class Tests(unittest.TestCase):
    def setUp(self):
        random.seed(5)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.dir = Path(temp.name)
        (a, self.game), (b, self.config) = fake("sh3.exe", True), fake("SH3Config.exe", False)
        (self.dir / "SH3.EXE").write_bytes(self.game)
        (self.dir / "SH3Config.exe").write_bytes(self.config)
        patcher = mock.patch.object(tool, "PROGRAMS", [a, b])
        patcher.start()
        self.addCleanup(patcher.stop)
        self.program = a

    def run_tool(self, *args, ok=True):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = tool.main([str(self.dir), *args])
        self.assertEqual(code, 0 if ok else 1, out.getvalue())
        return out.getvalue()

    def files(self):
        return {p.name: p.read_bytes() for p in self.dir.iterdir()}

    def test_apply_and_restore(self):
        before = self.files()
        self.run_tool()
        new = (self.dir / "SH3.EXE").read_bytes()
        changed = {i for i, (x, y) in enumerate(zip(self.game, new)) if x != y}
        self.assertTrue(changed <= set(range(512, 937)) | set(range(2048, 2144)))
        self.assertIn("does not need", self.run_tool("--status"))
        self.assertIn("already patched", self.run_tool())
        self.run_tool("--restore")
        self.assertEqual(self.files(), before)

    def test_unknown_version_is_left_alone(self):
        for at in (600, 3001):  # inside the replaced code; in what it relies on
            data = bytearray(self.game)
            data[at] ^= 1
            (self.dir / "SH3.EXE").write_bytes(data)
            before = self.files()
            self.assertIn("not a version", self.run_tool(ok=False))
            self.assertEqual(self.files(), before)

    def test_config_is_optional(self):
        (self.dir / "SH3Config.exe").write_bytes(b"something else")
        self.assertIn("left alone", self.run_tool())
        self.assertEqual((self.dir / "SH3Config.exe").read_bytes(), b"something else")
        (self.dir / "SH3Config.exe").unlink()
        self.run_tool("--restore")
        self.assertEqual((self.dir / "SH3.EXE").read_bytes(), self.game)

    def test_foreign_backup_is_not_overwritten(self):
        (self.dir / ("SH3.EXE" + tool.BACKUP)).write_bytes(b"mine")
        before = self.files()
        self.run_tool(ok=False)
        self.assertEqual(self.files(), before)

    def test_any_backup_conflict_changes_nothing(self):
        (self.dir / ("SH3Config.exe" + tool.BACKUP)).write_bytes(b"mine")
        before = self.files()
        self.assertIn("Nothing was changed", self.run_tool(ok=False))
        self.assertEqual(self.files(), before)

    def test_interrupted_backup_is_not_left_half_written(self):
        with mock.patch.object(tool.os, "replace", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                tool.main([str(self.dir)])
        self.assertEqual(set(self.files()), {"SH3.EXE", "SH3Config.exe"})
        self.run_tool()
        self.run_tool("--restore")
        self.assertEqual((self.dir / "SH3.EXE").read_bytes(), self.game)

    def test_restore_refuses_bad_backup_or_other_changes(self):
        self.run_tool()
        good = (self.dir / "SH3.EXE").read_bytes()
        (self.dir / "SH3.EXE").write_bytes(b"X" + good[1:])
        before = self.files()
        self.run_tool("--restore", ok=False)
        self.assertEqual(self.files(), before)
        (self.dir / "SH3.EXE").write_bytes(good)
        (self.dir / ("SH3.EXE" + tool.BACKUP)).write_bytes(b"junk")
        before = self.files()
        self.run_tool("--restore", ok=False)
        self.assertEqual(self.files(), before)

    def test_no_game(self):
        (self.dir / "SH3.EXE").unlink()
        self.assertIn("no sh3.exe", self.run_tool(ok=False))


class Layout(unittest.TestCase):
    def test_code_fits(self):
        for program in tool.PROGRAMS:
            for p in program.patches:
                self.assertEqual(len(p.new), p.length)

    @unittest.skipUnless(os.environ.get("SH3_GAME"), "SH3_GAME not set")
    def test_real_programs(self):
        with tempfile.TemporaryDirectory() as temp:
            for name in ("sh3.exe", "SH3Config.exe"):
                shutil.copy2(Path(os.environ["SH3_GAME"]) / name, temp)
            before = {p.name: p.read_bytes() for p in Path(temp).iterdir()}
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(tool.main([temp]), 0)
                self.assertTrue(all(s == "patched" for *_, s in tool.load(Path(temp))))
                self.assertEqual(tool.main([temp, "--restore"]), 0)
            self.assertEqual({p.name: p.read_bytes() for p in Path(temp).iterdir()}, before)


if __name__ == "__main__":
    unittest.main()
