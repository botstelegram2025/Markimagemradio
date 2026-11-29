import subprocess
import sys
import types
import unittest
from types import SimpleNamespace
from unittest.mock import patch

# The converter classes are mocked in every test; keep this unit suite independent
# from the runtime Mutagen package installation.
mutagen = types.ModuleType("mutagen")
mutagen_mp3 = types.ModuleType("mutagen.mp3")
mutagen_mp4 = types.ModuleType("mutagen.mp4")
mutagen_mp3.MP3 = object
mutagen_mp4.MP4 = object
sys.modules.setdefault("mutagen", mutagen)
sys.modules["mutagen.mp3"] = mutagen_mp3
sys.modules["mutagen.mp4"] = mutagen_mp4

import audio_conversion as conversion


class AudioConversionTests(unittest.TestCase):
    def test_mp3_is_validated_and_passed_through(self):
        payload = b"mp3-payload"
        with patch.object(conversion, "MP3", return_value=SimpleNamespace(info=SimpleNamespace(length=12.0))):
            result = conversion.normalize_audio(payload, "track.mp3")
        self.assertIs(result["data"], payload)
        self.assertFalse(result["converted"])
        self.assertEqual(result["duration"], 12.0)

    def test_m4a_is_converted_and_metadata_is_read(self):
        output = b"converted-mp3"
        mp4 = SimpleNamespace(
            info=SimpleNamespace(length=12.0),
            tags={"\xa9nam": ["Title"], "\xa9ART": ["Artist"], "\xa9gen": ["Pop"]},
        )
        completed = subprocess.CompletedProcess([], 0, output, b"")
        with patch.object(conversion, "MP4", return_value=mp4), \
             patch.object(conversion.shutil, "which", return_value="/usr/bin/ffmpeg"), \
             patch.object(conversion.subprocess, "run", return_value=completed) as run, \
             patch.object(conversion, "MP3", return_value=SimpleNamespace(info=SimpleNamespace(length=12.0))):
            result = conversion.normalize_audio(b"m4a-payload", "track.m4a")
        self.assertEqual(result["data"], output)
        self.assertTrue(result["converted"])
        self.assertEqual(result["title"], "Title")
        self.assertEqual(result["artist"], "Artist")
        self.assertEqual(result["genre"], "Pop")
        run.assert_called_once()

    def test_missing_ffmpeg_is_reported(self):
        mp4 = SimpleNamespace(info=SimpleNamespace(length=12.0), tags={})
        with patch.object(conversion, "MP4", return_value=mp4), \
             patch.object(conversion.shutil, "which", return_value=None):
            with self.assertRaisesRegex(conversion.AudioNormalizationError, "FFmpeg"):
                conversion.normalize_audio(b"m4a", "track.m4a")

    def test_invalid_extension_is_rejected(self):
        with self.assertRaises(conversion.AudioNormalizationError):
            conversion.normalize_audio(b"payload", "track.wav")

    def test_ffmpeg_failure_is_rejected(self):
        mp4 = SimpleNamespace(info=SimpleNamespace(length=12.0), tags={})
        failed = subprocess.CompletedProcess([], 1, b"", b"conversion failed")
        with patch.object(conversion, "MP4", return_value=mp4), \
             patch.object(conversion.shutil, "which", return_value="/usr/bin/ffmpeg"), \
             patch.object(conversion.subprocess, "run", return_value=failed):
            with self.assertRaisesRegex(conversion.AudioNormalizationError, "Falha ao converter"):
                conversion.normalize_audio(b"m4a", "track.m4a")

    def test_short_m4a_is_rejected_before_conversion(self):
        mp4 = SimpleNamespace(info=SimpleNamespace(length=2.0), tags={})
        with patch.object(conversion, "MP4", return_value=mp4):
            with self.assertRaisesRegex(conversion.AudioNormalizationError, "5 segundos"):
                conversion.normalize_audio(b"m4a", "track.m4a")

    def test_ffmpeg_timeout_is_reported(self):
        mp4 = SimpleNamespace(info=SimpleNamespace(length=12.0), tags={})
        with patch.object(conversion, "MP4", return_value=mp4), \
             patch.object(conversion.shutil, "which", return_value="/usr/bin/ffmpeg"), \
             patch.object(conversion.subprocess, "run", side_effect=subprocess.TimeoutExpired("ffmpeg", 180)):
            with self.assertRaisesRegex(conversion.AudioNormalizationError, "Tempo limite"):
                conversion.normalize_audio(b"m4a", "track.m4a")

    def test_converted_output_must_be_valid_mp3(self):
        mp4 = SimpleNamespace(info=SimpleNamespace(length=12.0), tags={})
        completed = subprocess.CompletedProcess([], 0, b"not-an-mp3", b"")
        with patch.object(conversion, "MP4", return_value=mp4), \
             patch.object(conversion.shutil, "which", return_value="/usr/bin/ffmpeg"), \
             patch.object(conversion.subprocess, "run", return_value=completed), \
             patch.object(conversion, "MP3", side_effect=Exception("invalid")):
            with self.assertRaisesRegex(conversion.AudioNormalizationError, "MP3 inválido"):
                conversion.normalize_audio(b"m4a", "track.m4a")


if __name__ == "__main__":
    unittest.main()
