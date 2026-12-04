"""Run with: python3 -m unittest -v test_bake   (from ps2-audio/)"""
import os, struct, sys, tempfile, unittest, wave
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import bake
import sh3_audio_install


def frame(value_nibble, flags):
    """One PS-ADPCM frame, filter 0, shift 0: every sample = value_nibble << 12."""
    b = (value_nibble & 15) | (value_nibble & 15) << 4
    return bytes([0x00, flags]) + bytes([b]) * 14


class FakeBank:
    """Two samples: 0 = 3 frames one-shot; 1 = 4 frames looping from frame 2 (flags 4 ... 3)."""
    def __init__(self):
        self.bd = frame(1, 0) + frame(1, 0) + frame(1, 1) + frame(2, 0) + frame(2, 0) + frame(3, 4) + frame(3, 3)
        self.bd_base = 0
        self.vagi = [(0, 22050, 0), (48, 22050, 0)]
        self.smpl = [struct.pack('<H', v) + bytes(16) + struct.pack('<HH', 0x00FF, 0x1FCC) + bytes(22) for v in (0, 1)]

    def sample(self, k):
        import ps2bank
        pcm, ls = ps2bank.decode_adpcm(self.bd, self.bd_base + self.vagi[k][0])
        return self.vagi[k][1], pcm, ls


def row(vag, rates, voll, volr):
    return {'bank': 'X', 'vag': vag, 'ps2_rate': rates, 'ps2_voll': voll, 'ps2_volr': volr}


class Bake(unittest.TestCase):
    def test_envelope_instant_attack_held(self):
        env = bake.envelope(0x00FF, 0x1FCC, 1000)
        self.assertLess(np.argmax(env >= 1.0), 8)            # AR 0: full level within a few 48 kHz samples
        self.assertTrue(np.all(env[10:] == 1.0))              # SL 15, SR 0x7F: held

    def test_envelope_slow_attack_is_exponential_ramp(self):
        env = bake.envelope(0x28FF, 0x1FCC, 48000)   # AR 0x28: shift 10
        self.assertEqual(env[0], env.min())
        self.assertTrue(np.all(np.diff(env) >= 0))
        self.assertGreater(np.argmax(env >= 1.0), 1755)        # linear to 0x6000, then 4x slower

    def test_one_shot_gain_and_mono(self):
        rate, nch, data, resampled, notes, _ = bake.bake_slot({'X': FakeBank()}, row('0', '22050.0', '8192', '8192'), False)
        pcm = np.frombuffer(data, '<i2')
        self.assertEqual((rate, nch, len(pcm), resampled), (22050, 1, 84, False))
        self.assertAlmostEqual(pcm[len(pcm) // 2] / 32767, (1 << 12) / 32768 * 0.5, places=3)  # nibble 1 << 12, gain 0.5 (mid: filter edges)

    def test_loop_keeps_only_loop_body(self):
        _, _, data, _, notes, _ = bake.bake_slot({'X': FakeBank()}, row('1', '22050.0', '16384', '16384'), True)
        self.assertEqual(len(data) // 2, 56)                  # frames 3-4 (from the loop-start flag)
        self.assertEqual(notes, [])

    def test_panned_voices_give_stereo_and_mixed_rates_resample(self):
        rate, nch, data, resampled, _, _ = bake.bake_slot(
            {'X': FakeBank()}, row('0;0', '22050.0;44100.0', '16384;0', '0;16384'), False)
        self.assertEqual((rate, nch, resampled), (44100, 2, True))

    def test_multi_voice_loop_gets_a_common_region(self):
        rate, nch, data, _, notes, start = bake.bake_slot(
            {'X': FakeBank()}, row('1;1', '22050.0;27783.0', '8192;8192', '8192;8192'), True)
        self.assertEqual(len(data) // 2, int(bake.MULTI_LOOP_S * 27783))   # both voices loop through the region
        self.assertEqual(start, 0)
        self.assertTrue(any('different periods' in n for n in notes))

    def test_envelope_release_after_key_off(self):
        env = bake.envelope(0x00FF, 0x1FCC, 20000, koff=1000)  # RR 12 linear: -8 every 2 samples -> 8,192 samples
        self.assertTrue(np.all(env[10:1000] == 1.0))
        self.assertTrue(np.all(np.diff(env[1000:]) <= 0))
        self.assertTrue(8000 < np.argmax(env[1000:] == 0) < 8400)
        self.assertTrue(np.array_equal(bake.envelope(0x00FF, 0x1FCC, 3000), bake.envelope(0x00FF, 0x1FCC, 3000, None)))

    def test_gaussian_table_matches_pcsx2(self):
        import seqrender
        self.assertEqual(seqrender.GAUSS[0].tolist(), [0x12C7, 0x59B3, 0x1307, -1])   # interpolate_table.h row 0
        self.assertTrue(all(32639 <= s <= 32641 for s in seqrender.GAUSS.sum(1)))

    def test_tick_accumulator(self):
        import kdt1, seqrender
        trk = bytes([0x00, 0xCC, 120, 0x83, 0x60, 0xFF, 0x00])        # tempo 0x4C 120 at 0, end of track at 480
        k = kdt1.Kdt1(b'KDT1' + struct.pack('<IHHHHH', 0, 480, 0, 1, 0, len(trk)) + trk)
        calls, length = seqrender.tick_calls(k)
        self.assertEqual(length, 480)
        self.assertEqual(calls[0][480] - calls[0][1], 479 * 256 // 120 + 1)  # one tick per accumulator overflow
        self.assertAlmostEqual(seqrender.call_time(calls[0][480]) - seqrender.call_time(calls[0][0]),
                               480 * 256 / 120 / 4 * seqrender.WAKE * seqrender.TICK_STRETCH, delta=100)

    def test_band_limited_resample_keeps_tone(self):
        import seqrender
        x = np.sin(2 * np.pi * 50 * np.arange(4800) / 4800).astype(np.float32)
        y = seqrender.resample(x, 2205)
        self.assertEqual(len(y), 2205)
        self.assertLess(np.abs(y - np.sin(2 * np.pi * 50 * np.arange(2205) / 2205)).max(), 1e-3)

    def test_random_lfo_steps(self):
        import seqrender
        table = list(range(256))
        out = seqrender.random_lfo(table, 23, 4, 5, 20)            # 23 per update: overflow (> 0x7E) every 5-6 updates
        self.assertEqual([i for i in range(1, 20) if out[i] != out[i - 1]], [5, 11, 16])
        self.assertEqual(out[5], 5)                                 # tz(table[5] * 4, 4)
        self.assertTrue(all(v == 0 for v in seqrender.random_lfo(table, 0, 90, 0, 10)))

    def test_output_passes_installer_checks(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, '1.wav')
            bake.write_wav(path, 22050, 1, bytes(200))
            data = open(path, 'rb').read()
            self.assertIsNone(sh3_audio_install.audio_problem(data, b'RIFF'))


if __name__ == '__main__':
    unittest.main()
