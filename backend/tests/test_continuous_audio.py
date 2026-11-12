import unittest

from continuous_audio import (
    CHANNELS,
    PCM_BYTES_PER_SECOND,
    PCM_FRAME_BYTES,
    SAMPLE_RATE,
    SAMPLE_WIDTH_BYTES,
    music_pcm_filters,
)


class ContinuousAudioPolicyTests(unittest.TestCase):
    def test_music_fade_starts_four_seconds_before_end_and_trims_after_fade(self):
        audio_filter, playback_duration = music_pcm_filters(210)
        self.assertEqual(audio_filter, "afade=t=out:st=206.000:d=1.500")
        self.assertEqual(playback_duration, 207.5)

    def test_short_music_is_not_faded_or_trimmed(self):
        audio_filter, playback_duration = music_pcm_filters(3.5)
        self.assertIsNone(audio_filter)
        self.assertEqual(playback_duration, 3.5)

    def test_invalid_or_nonpositive_duration_is_rejected(self):
        self.assertEqual(music_pcm_filters("invalid"), (None, None))
        self.assertEqual(music_pcm_filters(0), (None, None))
        self.assertEqual(music_pcm_filters(-5), (None, None))

    def test_station_pcm_format_is_fixed_and_frame_aligned(self):
        self.assertEqual(SAMPLE_RATE, 48_000)
        self.assertEqual(CHANNELS, 2)
        self.assertEqual(SAMPLE_WIDTH_BYTES, 2)
        self.assertEqual(PCM_BYTES_PER_SECOND, 192_000)
        self.assertEqual(PCM_FRAME_BYTES, 3_840)
        self.assertEqual(PCM_FRAME_BYTES % (CHANNELS * SAMPLE_WIDTH_BYTES), 0)


if __name__ == "__main__":
    unittest.main()
