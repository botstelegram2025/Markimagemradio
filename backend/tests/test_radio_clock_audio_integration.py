import struct
import unittest
from datetime import datetime

from radio_clock_policy import (
    clock_time_text,
    clock_announcement_text,
    classic_tick_pcm,
    should_insert_clock_before_break,
    clock_audio_is_current,
)
from continuous_audio import (
    SOURCE_LOUDNESS_FILTER,
    crossfade_pcm_frame,
    crossfade_pcm,
    PCM_FRAME_BYTES,
)


class RadioClockIntegrationTests(unittest.TestCase):

    def test_clock_formats_a_valid_time(self):
        result = clock_time_text(datetime(2026, 12, 3, 14, 5))
        self.assertIsInstance(result, str)
        self.assertTrue(result.strip())

    def test_clock_announcement_includes_business_name(self):
        result = clock_announcement_text(
            datetime(2026, 12, 3, 14, 5),
            business_name="Radio Teste",
        )
        self.assertIsInstance(result, str)
        self.assertIn("Radio Teste", result)

    def test_classic_tick_generates_valid_pcm(self):
        result = classic_tick_pcm(volume=25)
        self.assertIsInstance(result, bytes)
        self.assertGreater(len(result), 0)
        self.assertEqual(len(result) % 4, 0)

    def test_clock_is_inserted_when_interval_and_break_are_due(self):
        self.assertTrue(should_insert_clock_before_break(
            songs_completed=3,
            interval_songs=3,
            enabled=True,
            has_ad_break=True,
            voice_ready=True,
        ))

    def test_clock_is_not_inserted_when_disabled(self):
        self.assertFalse(should_insert_clock_before_break(
            songs_completed=3,
            interval_songs=3,
            enabled=False,
            has_ad_break=True,
            voice_ready=True,
        ))

    def test_clock_is_not_inserted_without_ad_break(self):
        self.assertFalse(should_insert_clock_before_break(
            songs_completed=3,
            interval_songs=3,
            enabled=True,
            has_ad_break=False,
            voice_ready=True,
        ))


    def test_preloaded_clock_is_valid_for_same_minute(self):
        current = datetime(2026, 12, 4, 14, 5, 30)
        self.assertTrue(
            clock_audio_is_current(b"audio", "202612041405", current)
        )

    def test_preloaded_clock_is_rejected_after_minute_rollover(self):
        current = datetime(2026, 12, 4, 14, 6, 0)
        self.assertFalse(
            clock_audio_is_current(b"audio", "202612041405", current)
        )

    def test_failed_prefetch_is_not_playable(self):
        current = datetime(2026, 12, 4, 14, 5, 30)
        self.assertFalse(
            clock_audio_is_current(None, "202612041405", current)
        )


class RadioAudioTransitionTests(unittest.TestCase):

    def test_source_loudness_filter_uses_configured_true_peak(self):
        self.assertIn("loudnorm", SOURCE_LOUDNESS_FILTER)
        self.assertIn("TP=-1.5", SOURCE_LOUDNESS_FILTER)

    def test_crossfade_frame_preserves_pcm_frame_size(self):
        current = struct.pack("<8h", *([12000] * 8))
        following = struct.pack("<8h", *([-12000] * 8))
        result = crossfade_pcm_frame(current, following, 5, 10)
        self.assertIsInstance(result, bytes)
        self.assertEqual(len(result), len(current))
        self.assertEqual(len(result) % 4, 0)

    def test_crossfade_returns_two_valid_aligned_pcm_segments(self):
        current = struct.pack("<h", 1000) * (48000 * 2)
        following = struct.pack("<h", -1000) * (48000 * 2)
        first, second = crossfade_pcm(current, following, 0.1)
        self.assertIsInstance(first, bytes)
        self.assertIsInstance(second, bytes)
        self.assertGreater(len(first), 0)
        self.assertGreater(len(second), 0)
        self.assertEqual(len(first) % 4, 0)
        self.assertEqual(len(second) % 4, 0)
        self.assertEqual(len(first) + len(second), len(current) + len(following) - 19200)

    def test_pcm_frame_size_is_expected(self):
        self.assertEqual(PCM_FRAME_BYTES, 3840)


if __name__ == "__main__":
    unittest.main()
