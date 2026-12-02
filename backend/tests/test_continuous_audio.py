import unittest
import struct

from continuous_audio import (
    CHANNELS,
    PCM_BYTES_PER_SECOND,
    PCM_FRAME_BYTES,
    SAMPLE_RATE,
    SAMPLE_WIDTH_BYTES,
    MP3_BITRATE,
    MP3_OUTPUT_READ_BYTES,
    music_pcm_filters,
    advertisement_pcm_filters,
    source_loudness_pcm_filters,
    crossfade_pcm,
)


class ContinuousAudioPolicyTests(unittest.TestCase):
    def test_advertisements_use_consistent_loudness_and_true_peak_limit(self):
        self.assertEqual(advertisement_pcm_filters(), "loudnorm=I=-16:TP=-1.5:LRA=11")
        self.assertEqual(source_loudness_pcm_filters(), "loudnorm=I=-16:TP=-1.5:LRA=11")

    def test_music_fade_starts_two_seconds_before_end_and_stops_when_fade_finishes(self):
        audio_filter, playback_duration = music_pcm_filters(210)
        self.assertEqual(audio_filter, "afade=t=out:st=208.000:d=1.000")
        self.assertEqual(playback_duration, 209.0)

    def test_short_music_uses_the_same_fade_window_without_a_silent_tail(self):
        audio_filter, playback_duration = music_pcm_filters(3.5)
        self.assertEqual(audio_filter, "afade=t=out:st=1.500:d=1.000")
        self.assertEqual(playback_duration, 2.5)

    def test_very_short_music_clamps_fade_to_available_duration(self):
        audio_filter, playback_duration = music_pcm_filters(0.5)
        self.assertEqual(audio_filter, "afade=t=out:st=0.000:d=0.500")
        self.assertEqual(playback_duration, 0.5)

    def test_invalid_or_nonpositive_duration_is_rejected(self):
        self.assertEqual(music_pcm_filters("invalid"), (None, None))
        self.assertEqual(music_pcm_filters(0), (None, None))
        self.assertEqual(music_pcm_filters(-5), (None, None))

    def test_stream_uses_efficient_bitrate_and_small_first_audio_packet(self):
        self.assertEqual(MP3_BITRATE, "96k")
        self.assertEqual(MP3_OUTPUT_READ_BYTES, 4096)

    def test_station_pcm_format_is_fixed_and_frame_aligned(self):
        self.assertEqual(SAMPLE_RATE, 48_000)
        self.assertEqual(CHANNELS, 2)
        self.assertEqual(SAMPLE_WIDTH_BYTES, 2)
        self.assertEqual(PCM_BYTES_PER_SECOND, 192_000)
        self.assertEqual(PCM_FRAME_BYTES, 3_840)
        self.assertEqual(PCM_FRAME_BYTES % (CHANNELS * SAMPLE_WIDTH_BYTES), 0)


    def test_crossfade_blends_overlap_and_returns_unplayed_next_audio(self):
        samples = PCM_FRAME_BYTES // SAMPLE_WIDTH_BYTES * 3
        current = struct.pack("<" + "h" * samples, *([12000] * samples))
        following = struct.pack("<" + "h" * samples, *([-12000] * samples))
        combined, remaining = crossfade_pcm(current, following, 0.04)
        self.assertEqual(len(combined), len(current))
        self.assertEqual(len(remaining), len(following) - int(0.04 * PCM_BYTES_PER_SECOND))
        first = struct.unpack("<h", combined[-int(0.04 * PCM_BYTES_PER_SECOND):][:2])[0]
        last = struct.unpack("<h", combined[-2:])[0]
        self.assertGreater(first, 0)
        self.assertLess(last, 0)

    def test_zero_duration_crossfade_preserves_both_sources(self):
        current = bytes(PCM_FRAME_BYTES * 2)
        following = bytes([1]) * (PCM_FRAME_BYTES * 2)
        combined, remaining = crossfade_pcm(current, following, 0)
        self.assertEqual(combined, current)
        self.assertEqual(remaining, following)

if __name__ == "__main__":
    unittest.main()
