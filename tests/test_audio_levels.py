"""Levels of the audio analysis and colours of the wave effect with synthetic music."""

import unittest
from unittest import mock

import numpy as np

import core.audio_engine as audio_engine
from core.audio_render import WavePulse, dynamic_tick_ripples, vectorized_render_wave
from test_engine_loop import EngineLoopTest

RATE, HOP = 48000, audio_engine.HOP_SIZE


class FakeSource:
    name = "speakers"
    sample_rate = RATE


def tone(seconds, frequency, amplitude, beats=False):
    """beats: two decaying notes per second instead of a steady one"""
    t = np.arange(int(seconds * RATE)) / RATE
    envelope = np.exp(-(t % 0.5) / 0.07) if beats else 1.0
    return amplitude * envelope * np.sin(2 * np.pi * frequency * t)


class TestLevels(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(audio_engine, "_create_source", lambda *_a: FakeSource())
        patcher.start()
        self.addCleanup(patcher.stop)
        self.engine = audio_engine.AudioEngine()

    def play(self, sound, hop=HOP):
        """Returns the bass level, the level of the whole spectrum and their time in seconds."""
        bass, spectrum = [], []
        for start in range(0, len(sound) - hop + 1, hop):
            self.engine._process_block(sound[start:start + hop].astype(np.float32))
            bass.append(self.engine.get_band_energies()["bass"])
            spectrum.append(self.engine.get_spectrum().max())
        return np.array(bass), np.array(spectrum), np.arange(1, len(bass) + 1) * hop / RATE

    def test_quieter_music_soon_reaches_the_full_level_again(self):
        loud, _, _ = self.play(tone(20, 60, 0.5, beats=True))
        enough = loud[-50:].max() * 0.7
        for volume in (0.3, 0.03):
            with self.subTest(volume=volume):
                bass, spectrum, t = self.play(tone(8, 60, 0.5 * volume, beats=True))
                self.assertGreater(bass[t > 4].max(), enough)
                self.assertGreater(spectrum[t > 4].max(), enough)

    def test_noise_that_nobody_hears_stays_dark(self):
        noise = np.random.default_rng(1).normal(size=10 * RATE) * 1e-4      # -80 dB
        bass, spectrum, _ = self.play(noise)
        self.assertLess(bass.max(), 0.05)
        self.assertLess(spectrum.max(), 0.05)

    def test_rest_of_the_bass_is_not_amplified_while_other_instruments_play(self):
        melody = tone(10, 800, 0.2)
        self.play(melody + tone(10, 60, 0.5, beats=True))
        bass, _, t = self.play(melody + tone(10, 60, 0.01, beats=True))
        self.assertLess(bass[t > 0.3].max(), 0.1)

    def test_pause_does_not_change_the_level(self):
        before, _, _ = self.play(tone(20, 60, 0.5, beats=True))
        self.play(np.zeros(5 * RATE))
        after, _, _ = self.play(tone(5, 60, 0.5, beats=True))
        self.assertLess(after.mean(), before[-len(after):].mean() * 1.3)

    def test_beat_is_visible_after_a_short_time(self):
        self.play(tone(10, 60, 0.5, beats=True))
        bass, _, t = self.play(tone(0.5, 60, 0.5, beats=True))
        self.assertLess(t[np.argmax(bass > bass.max() / 2)], 0.035)

    def test_levels_do_not_depend_on_the_time_between_two_analyses(self):
        sound = tone(20, 60, 0.5, beats=True)
        often, _, _ = self.play(sound)
        self.engine = audio_engine.AudioEngine()
        seldom, _, _ = self.play(sound, hop=2048)
        self.assertAlmostEqual(often.mean(), seldom.mean(), delta=seldom.mean() * 0.1)

    def test_sound_from_before_a_pause_is_not_analysed_again(self):
        now = [100.0]
        with mock.patch.object(audio_engine.time, "monotonic", lambda: now[0]):
            self.play(tone(1, 60, 0.5))
            now[0] += 1.0      # no blocks arrive while nothing is playing
            self.engine._process_block(np.zeros(HOP, np.float32))
            self.assertEqual(self.engine.get_raw_fft().max(), 0.0)

    def test_bands_measure_the_mean_power_at_every_sample_rate(self):
        for rate in (16000, 32000, 44100, 48000, 192000, 768000):      # 16 kHz: Bluetooth headset during a call
            with self.subTest(rate=rate), mock.patch.object(FakeSource, "sample_rate", rate):
                engine = audio_engine.AudioEngine()
                sound = np.random.default_rng(2).normal(size=2048).astype(np.float32)
                with mock.patch.object(audio_engine.GainControl, "normalize", autospec=True,
                                       side_effect=lambda _self, levels, _seconds: levels) as normalize:
                    engine._process_block(sound)
                levels = np.concatenate([call.args[1] for call in normalize.call_args_list])
                raw, freqs = engine.get_raw_fft(), engine.fft_freqs
                bands = [raw[(freqs >= low) & (freqs < high)] for low, high in ((20, 250), (250, 2000), (2000, 16000))]
                bands += [raw[a:b] for a, b in audio_engine._build_log_bands(16, 20, 16000, freqs)]
                expected = [np.sqrt(np.mean(band ** 2)) if len(band) else 0.0 for band in bands]
                np.testing.assert_allclose(levels, expected, rtol=1e-5)


class TestBassDetail(EngineLoopTest):
    def test_quieter_music_soon_reaches_the_full_level_again(self):
        volume, levels = [100.0], []
        self.make_engine(audio_enabled=True, audio_mode="bass_detail")
        self.engine._audio_engine.get_raw_fft = lambda: np.full(1025, volume[0] * (self.clock.now % 0.5 < 0.1))
        self.device.send_rgb = lambda _data: levels.append((self.clock.now - 1000, self.engine._bd_smooth.max()))
        self.run_loop(20, (12, lambda: volume.__setitem__(0, 5.0)))
        loud = max(level for t, level in levels if 8 < t < 12)
        quiet = max(level for t, level in levels if 16 < t)
        self.assertGreater(quiet, loud * 0.8)


class TestDynamic(unittest.TestCase):
    def count_ripples(self, raw_bass):
        """raw_bass: level per frame at 35 fps"""
        ripples, count, last, previous = [], 0, 0.0, raw_bass[0]
        for i, level in enumerate(raw_bass):
            spawned = dynamic_tick_ripples(
                ripples, 1 / 35, level, 0.0, 0.0, None, last, 1 + i / 35, raw_bass=level, prev_raw_bass=previous)
            count += spawned != last
            last, previous = spawned, level
        return count

    def test_only_beats_make_ripples(self):
        t = np.arange(350) / 35
        self.assertEqual(self.count_ripples(0.5 + 0.2 * np.sin(2 * np.pi * 2 * t)), 0)      # moving bass line
        self.assertEqual(self.count_ripples(np.exp(-((t + 0.25) % 0.5) / 0.1)), 20)


class TestWave(unittest.TestCase):
    def test_strong_beat_keeps_the_colour(self):
        color = np.array([150, 40, 255], np.float32)
        pulse = WavePulse(energy=1.0)
        pulse.position = 0.5
        leds = vectorized_render_wave(
            np.tile(color, (50, 1)), np.linspace(0, 1, 50), [pulse], 0.0, 1.0, min_brightness_mode="remap")
        self.assertAlmostEqual(leds.max(), 255, delta=1)
        for led in leds[leds.max(axis=1) > 20]:
            np.testing.assert_allclose(led / led.max(), color / color.max(), atol=0.01)


if __name__ == "__main__":
    unittest.main()
