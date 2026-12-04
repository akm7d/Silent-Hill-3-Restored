"""The Python release zip must contain every project module the installers import."""
import modulefinder
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import make_release  # noqa: E402

PATHS = [HERE] + [os.path.join(HERE, p) for p in ('ps2-audio', 'widescreen-pics', 'widescreen-pics/movies')]


class ReleaseFiles(unittest.TestCase):
    def test_zip_has_every_imported_module(self):
        shipped = {os.path.normpath(os.path.join(HERE, f)) for f in make_release.FILES}
        for entry in ('SH3-Restored-Installer.py', 'sh3_mod_install.py'):
            finder = modulefinder.ModuleFinder(path=PATHS + sys.path)
            finder.run_script(os.path.join(HERE, entry))
            ours = {os.path.normpath(m.__file__) for m in finder.modules.values()
                    if m.__file__ and os.path.normpath(m.__file__).startswith(HERE + os.sep)}
            self.assertEqual(sorted(ours - shipped), [], f'{entry} imports files missing from make_release.FILES')


if __name__ == '__main__':
    unittest.main()
