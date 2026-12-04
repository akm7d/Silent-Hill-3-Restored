"""sh3_mod_install.py: pre-install checks and backup restore (synthetic game folders, no game data)."""
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import sh3_mod_install as m  # noqa: E402

INI = 'Fix2DElements=1\r\nReplaceFiles=1\r\nKonamiWidth=512\r\nKonamiHeight=512\r\nKcetWidth=512\r\n' \
      'KcetHeight=512\r\nLogosIn43=1\r\nFixFMVs=1\r\n'


class Checks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.game = os.path.join(self.tmp.name, 'Silent Hill 3')
        os.makedirs(self.game)
        open(os.path.join(self.game, 'sh3.exe'), 'wb').close()
        with open(os.path.join(self.game, m.STEAM006_INI), 'w', newline='') as f:
            f.write(INI)
        self.backup = m.Backup(self.game).dir

    def tearDown(self):
        self.tmp.cleanup()

    def test_clean_folder_passes(self):
        m.preflight(self.game, ['audio', '2d', 'movies'], self.backup)

    def test_foreign_dsound_is_refused(self):
        with open(os.path.join(self.game, 'dsound.dll'), 'wb') as f:
            f.write(b'MZ other mod')
        with self.assertRaisesRegex(m.Abort, 'another mod'):
            m.preflight(self.game, ['2d'], self.backup)
        m.preflight(self.game, ['movies'], self.backup)             # movies do not install the plugin

    def test_our_dsound_is_accepted(self):
        with open(os.path.join(self.game, 'dsound.dll'), 'wb') as f:
            f.write(b'MZ' + 'SH3 Wide Pictures'.encode('utf-16-le'))
        m.preflight(self.game, ['audio'], self.backup)

    def test_missing_steam006_key_refused_before_building(self):
        with open(os.path.join(self.game, m.STEAM006_INI), 'w') as f:
            f.write(INI.replace('KcetHeight=512\r\n', ''))
        with self.assertRaisesRegex(m.Abort, 'KcetHeight'):
            m.preflight(self.game, ['2d'], self.backup)
        m.preflight(self.game, ['movies'], self.backup)

    def test_set_ini_keeps_steam006_spacing(self):
        text = 'FixFMVs = 1\r\nReplaceFiles = 0\r\n'
        out = m.set_ini(text, 'FixFMVs', 0)
        self.assertEqual(out, 'FixFMVs = 0\r\nReplaceFiles = 0\r\n')
        self.assertEqual(m.get_ini(out, 'ReplaceFiles'), '0')

    def test_set_ini_keeps_crlf(self):
        out = m.set_ini(INI, 'FixFMVs', 0)
        self.assertIn('FixFMVs=0\r\n', out)
        self.assertEqual(out.count('\r\n'), INI.count('\r\n'))

    def test_restore_keeps_backup_when_a_file_is_missing(self):
        b = m.Backup(self.game)
        b.start(['2d'])
        b.put('a.txt', data=b'new')                                   # did not exist: removed on restore
        b.put(m.STEAM006_INI, data=b'changed')                        # existed: backed up
        os.remove(os.path.join(b.dir, m.STEAM006_INI))                # backup copy lost
        with self.assertRaisesRegex(m.Abort, 'could not restore'):
            b.restore()
        self.assertTrue(os.path.isdir(b.dir))
        self.assertFalse(os.path.exists(os.path.join(self.game, 'a.txt')))

    def test_uninstall_restores_only_our_steam006_keys(self):
        b = m.Backup(self.game)
        b.start(['movies'])
        ini = os.path.join(self.game, m.STEAM006_INI)
        text = open(ini, newline='').read()
        b.m['ini'] = {'FixFMVs': m.get_ini(text, 'FixFMVs')}
        b.put(m.STEAM006_INI, data=m.set_ini(text, 'FixFMVs', 0).encode())
        later = open(ini, newline='').read().replace('ReplaceFiles=1', 'ReplaceFiles=0')   # user changes Steam006
        with open(ini, 'w', newline='') as f:
            f.write(later)
        b.restore()
        out = open(ini, newline='').read()
        self.assertIn('FixFMVs=1\r\n', out)
        self.assertIn('ReplaceFiles=0\r\n', out)
        self.assertFalse(os.path.isdir(b.dir))

    def test_audio_overrides_detected(self):
        self.assertEqual(m.audio_overrides(self.game), [])
        d = os.path.join(self.game, 'SH3FixData', 'ReplacementFiles', 'Audio', 'sd.afs')
        os.makedirs(d)
        self.assertEqual(m.audio_overrides(self.game), [])            # an empty folder is harmless
        open(os.path.join(d, '00017.wav'), 'wb').close()
        self.assertEqual(m.audio_overrides(self.game), ['00017.wav'])

    def _installed(self):
        b = m.Backup(self.game)
        b.start(['2d'])
        b.put('x.txt', data=b'mod')
        return b

    def test_moved_game_finds_its_backup(self):
        b = self._installed()
        moved = os.path.join(self.tmp.name, 'Games', 'SH3 moved')
        os.makedirs(os.path.dirname(moved))
        os.rename(self.game, moved)
        b2 = m.Backup(moved)
        self.assertIsNone(b2.problem)
        self.assertTrue(b2.m and b2.moved)
        self.assertEqual(b2.dir, b.dir)
        b2.adopt()
        b2.restore()
        self.assertFalse(os.path.exists(os.path.join(moved, 'x.txt')))
        self.assertFalse(os.path.exists(os.path.join(moved, m.MARKER_FILE)))

    def test_copied_game_is_refused(self):
        self._installed()
        import shutil
        copy = self.game + ' copy'
        shutil.copytree(self.game, copy)
        self.assertRegex(m.Backup(copy).problem, 'copy of')

    def test_missing_backup_is_reported(self):
        b = self._installed()
        import shutil
        shutil.rmtree(b.dir)
        self.assertRegex(m.Backup(self.game).problem, 'backup .* is missing')

    def test_wrong_folder_explained_and_game_suggested(self):
        empty = os.path.join(self.tmp.name, 'empty')
        os.makedirs(empty)
        self.assertRegex(m.folder_problem(empty), 'empty.*sh3.exe')
        self.assertIsNone(m.folder_problem(self.game))
        self.assertEqual(m.suggest_game(self.tmp.name), self.game)               # picked the folder above
        data = os.path.join(self.game, 'data')
        os.makedirs(data)
        self.assertEqual(m.suggest_game(data), os.path.abspath(self.game))       # picked a subfolder
        with self.assertRaisesRegex(m.Abort, 'seems to be in'):
            m.check_game(data)

    def test_symlinked_game_is_not_a_copy(self):
        self._installed()
        link = os.path.join(self.tmp.name, 'link')
        os.symlink(self.game, link)
        b = m.Backup(link)
        self.assertIsNone(b.problem)
        self.assertTrue(b.m)

    def test_default_backup_is_next_to_the_installer(self):
        os.environ['APPIMAGE'] = os.path.join(self.tmp.name, 'dl', 'SH3-Restored-Installer-x86_64.AppImage')
        try:
            self.assertEqual(m.default_backup_dir(self.game),
                             os.path.join(self.tmp.name, 'dl', 'SH3-Restored-Backup (Silent Hill 3)'))
        finally:
            del os.environ['APPIMAGE']

    def test_backup_inside_game_folder_refused(self):
        with self.assertRaisesRegex(m.Abort, 'outside the game folder'):
            m.preflight(self.game, ['2d'], os.path.join(self.game, 'backup'))

    def test_no_backup_install_is_recognised(self):
        import json
        with open(os.path.join(self.game, m.MARKER_FILE), 'w') as f:
            json.dump({'nobackup': True, 'features': ['2d']}, f)
        b = m.Backup(self.game)
        self.assertTrue(b.m['nobackup'])
        with self.assertRaisesRegex(m.Abort, 'without a backup'):
            m.uninstall(type('A', (), {'game': self.game})())

    def _old_style_install(self):
        """An install as v0.2.0 made it: backup '<game>_mod_backup' next to the game, no marker in the game."""
        b = m.Backup(self.game)
        b.start(['2d'])
        b.put('dsound.dll', data=b'plugin')                           # added by the mod
        b.put(m.STEAM006_INI, data=b'changed')                        # replaced
        os.remove(os.path.join(self.game, m.MARKER_FILE))
        return b

    def test_old_style_install_still_recognised(self):
        self._old_style_install()
        b = m.Backup(self.game)
        self.assertIsNone(b.problem)
        self.assertEqual(b.m['features'], ['2d'])

    def test_stale_backup_after_game_reinstall_is_refused(self):
        b = self._old_style_install()
        import shutil
        shutil.rmtree(self.game)                                      # the user reinstalls the game here
        os.makedirs(self.game)
        open(os.path.join(self.game, 'sh3.exe'), 'wb').close()
        with open(os.path.join(self.game, m.STEAM006_INI), 'w', newline='') as f:
            f.write(INI)
        fresh = m.Backup(self.game)
        self.assertIsNone(fresh.m)
        self.assertRegex(fresh.problem, 'earlier install')
        with self.assertRaisesRegex(m.Abort, 'earlier install'):
            m.uninstall(type('A', (), {'game': self.game})())
        self.assertEqual(open(os.path.join(self.game, m.STEAM006_INI), newline='').read(), INI)   # nothing restored
        self.assertTrue(os.path.isfile(os.path.join(b.dir, 'manifest.json')))       # old backup left alone

    def test_one_settings_file(self):
        both = m.restored_ini(True, ['am11_phh.tex', 'sys_title.tex'])
        self.assertIn('[Audio]\r\n; PS2 audio: reverb, volume and pan as on the PS2\r\nEnable=1', both)
        for section in ('[Log]', '[Reverb]', '[Volume]', '[Patches]', '[WidePictures]'):
            self.assertIn(section, both)
        self.assertTrue(both.rstrip().endswith('sys_title.tex'))
        pics_only = m.restored_ini(False, ['am11_phh.tex'])
        self.assertIn('Enable=0', pics_only.split('[Audio]')[1])
        self.assertNotIn('[Reverb]', pics_only)
        self.assertNotIn('[WidePictures]', m.restored_ini(True, []))


if __name__ == '__main__':
    unittest.main()
