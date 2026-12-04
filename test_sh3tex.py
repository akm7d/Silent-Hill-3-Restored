"""sh3tex: texture layout and encode/decode round trips on synthetic images (no game data)."""
import os
import sys
import unittest

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'widescreen-pics'))
import sh3tex  # noqa: E402


def picture(w, h, seed=1):
    rng = np.random.default_rng(seed)
    pal = rng.integers(0, 256, (200, 3), np.uint8)
    return Image.fromarray(pal[rng.integers(0, 200, (h, w))])


class Sh3Tex(unittest.TestCase):
    def test_psmt8_order_is_a_permutation(self):
        for w, h in ((512, 512), (1024, 512), (64, 32)):
            a = sh3tex._psmt8_order(w, h)
            self.assertEqual(len(np.unique(a)), w * h)

    def test_palette_offsets_distinct_and_in_bank0(self):
        o = sh3tex._pal_offsets()
        self.assertEqual(len(set(o.tolist())), 256)
        self.assertTrue((o % 256 < 64).all())

    def test_wide_round_trip(self):
        img = picture(1024, 512)
        data = sh3tex.wide(img)
        self.assertEqual(len(data), 528624)                 # same size as the textures tested in game
        r = sh3tex.record(data)
        self.assertEqual((r['w'], r['h'], r['bits'], r['pixels']), (1024, 512, 8, 0xC0))
        np.testing.assert_array_equal(np.asarray(sh3tex.decode(data)), np.asarray(img))

    def test_replace_keeps_layout(self):
        base = sh3tex.wide(picture(1024, 512, 2))
        out = sh3tex.replace(base, picture(1024, 512, 3))
        self.assertEqual(len(out), len(base))
        self.assertEqual(out[:0xC0], base[:0xC0])
        np.testing.assert_array_equal(np.asarray(sh3tex.decode(out)), np.asarray(picture(1024, 512, 3)))


if __name__ == '__main__':
    unittest.main()
