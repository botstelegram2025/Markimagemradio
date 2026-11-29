import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

# Keep unit tests independent from Mutagen's optional parser implementation.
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
    def test_adaptive_bitrate_selects_highest_rate_that_fits(self):
        # 30 minutes fits at 160 kbps with the 10% safety margin, not 192 kbps.
        self.assertEqual(conversion._select_output_bitrate(30 * 60), 160)
        self.assertEqual(conversion._select_output_bitrate(40 * 60), 112)

    def test_audio_too_long_for_minimum_bitrate_is_rejected(self):
        with self.assertRaisesRegex(conversion.AudioNormalizationError, "qualidade mínima de 96 kbps"):
            conversion._select_output_bitrate(2 * 60 * 60)

    def test_mp3_is_validated_and_passed_through(self):
        payload = b"mp3-payload"
        with patch.object(conversion, "MP3", return_value=SimpleNamespace(info=SimpleNamespace(length=12.0))):
            result = conversion.normalize_audio(payload, "track.mp3")
        self.assertIs(result["data"], payload)
        self.assertFalse(result["converted"])
        self.assertEqual(result["duration"], 12.0)

    def test_m4a_uses_seekable_temp_files_and_preserves_metadata(self):
        mp4 = SimpleNamespace(tags={"\xa9nam": ["Title"], "\xa9ART": ["Artist"], "\xa9gen": ["Pop"]})

        def fake_run(command, **kwargs):
            if command[0] == "/usr/bin/ffprobe":
                return subprocess.CompletedProcess(command, 0, "12.0\n", b"")
            self.assertNotIn("pipe:0", command)
            self.assertNotIn("pipe:1", command)
            self.assertEqual(command[command.index("-b:a") + 1], "192k")
            Path(command[-1]).write_bytes(b"converted-mp3")
            return subprocess.CompletedProcess(command, 0, b"", b"")

        with (
            patch.object(conversion, "MP4", return_value=mp4),
            patch.object(conversion.shutil, "which", side_effect=lambda name: f"/usr/bin/{name}"),
            patch.object(conversion.subprocess, "run", side_effect=fake_run),
            patch.object(conversion, "MP3", return_value=SimpleNamespace(info=SimpleNamespace(length=12.0))),
        ):
            result = conversion.normalize_audio(b"m4a-payload", "track.m4a")

        self.assertEqual(result["data"], b"converted-mp3")
        self.assertTrue(result["converted"])
        self.assertEqual(result["title"], "Title")
        self.assertEqual(result["artist"], "Artist")
        self.assertEqual(result["genre"], "Pop")

    def test_missing_ffmpeg_is_reported(self):
        with (
            patch.object(conversion, "MP4", return_value=SimpleNamespace(tags={})),
            patch.object(conversion.shutil, "which", side_effect=lambda name: None if name == "ffmpeg" else "/usr/bin/ffprobe"),
        ):
            with self.assertRaisesRegex(conversion.AudioNormalizationError, "FFmpeg"):
                conversion.normalize_audio(b"m4a", "track.m4a")

    def test_missing_ffprobe_is_reported(self):
        with (
            patch.object(conversion, "MP4", return_value=SimpleNamespace(tags={})),
            patch.object(conversion.shutil, "which", side_effect=lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None),
        ):
            with self.assertRaisesRegex(conversion.AudioNormalizationError, "FFprobe"):
                conversion.normalize_audio(b"m4a", "track.m4a")

    def test_invalid_extension_is_rejected(self):
        with self.assertRaises(conversion.AudioNormalizationError):
            conversion.normalize_audio(b"payload", "track.wav")

    def test_ffmpeg_failure_is_rejected(self):
        def fake_run(command, **kwargs):
            if command[0] == "/usr/bin/ffprobe":
                return subprocess.CompletedProcess(command, 0, "12.0", b"")
            return subprocess.CompletedProcess(command, 1, b"", b"conversion failed")

        with (
            patch.object(conversion, "MP4", return_value=SimpleNamespace(tags={})),
            patch.object(conversion.shutil, "which", side_effect=lambda name: f"/usr/bin/{name}"),
            patch.object(conversion.subprocess, "run", side_effect=fake_run),
        ):
            with self.assertRaisesRegex(conversion.AudioNormalizationError, "Falha ao converter"):
                conversion.normalize_audio(b"m4a", "track.m4a")

    def test_short_m4a_is_rejected_before_conversion(self):
        def fake_run(command, **kwargs):
            return subprocess.CompletedProcess(command, 0, "2.0", b"")

        with (
            patch.object(conversion, "MP4", return_value=SimpleNamespace(tags={})),
            patch.object(conversion.shutil, "which", side_effect=lambda name: f"/usr/bin/{name}"),
            patch.object(conversion.subprocess, "run", side_effect=fake_run),
        ):
            with self.assertRaisesRegex(conversion.AudioNormalizationError, "5 segundos"):
                conversion.normalize_audio(b"m4a", "track.m4a")

    def test_ffmpeg_timeout_is_reported(self):
        def fake_run(command, **kwargs):
            if command[0] == "/usr/bin/ffprobe":
                return subprocess.CompletedProcess(command, 0, "12.0", b"")
            raise subprocess.TimeoutExpired("ffmpeg", 180)

        with (
            patch.object(conversion, "MP4", return_value=SimpleNamespace(tags={})),
            patch.object(conversion.shutil, "which", side_effect=lambda name: f"/usr/bin/{name}"),
            patch.object(conversion.subprocess, "run", side_effect=fake_run),
        ):
            with self.assertRaisesRegex(conversion.AudioNormalizationError, "Tempo limite"):
                conversion.normalize_audio(b"m4a", "track.m4a")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg/FFprobe not installed")
    def test_real_m4a_fixture_converts_with_ffmpeg(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "generated.m4a"
            generated = subprocess.run(
                [shutil.which("ffmpeg"), "-nostdin", "-hide_banner", "-loglevel", "error",
                 "-f", "lavfi", "-i", "sine=frequency=440:duration=6.5",
                 "-c:a", "aac", "-b:a", "128k", str(source)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
            )
            self.assertEqual(generated.returncode, 0, generated.stderr.decode(errors="replace"))
            mp4 = SimpleNamespace(info=SimpleNamespace(length=0.0), tags={})

            with (
                patch.object(conversion, "MP4", return_value=mp4),
                patch.object(conversion, "MP3", return_value=SimpleNamespace(info=SimpleNamespace(length=6.5))),
            ):
                result = conversion.normalize_audio(source.read_bytes(), "generated.m4a")

            self.assertTrue(result["converted"])
            output = Path(temp_dir) / "result.mp3"
            output.write_bytes(result["data"])
            probe = subprocess.run(
                [shutil.which("ffprobe"), "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", str(output)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, check=False,
            )
            self.assertEqual(probe.returncode, 0, probe.stderr)
            self.assertGreater(float(probe.stdout.strip()), 5.0)


if __name__ == "__main__":
    unittest.main()
