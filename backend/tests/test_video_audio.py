import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import video_audio


class VideoAudioExtractionTests(unittest.TestCase):
    def test_rejects_unsupported_extension(self):
        with self.assertRaisesRegex(ValueError, "Formato de vídeo não permitido"):
            video_audio.extract_mp3_from_video(b"video", "anuncio.txt")

    def test_rejects_empty_upload(self):
        with self.assertRaisesRegex(ValueError, "está vazio"):
            video_audio.extract_mp3_from_video(b"", "anuncio.mp4")

    def test_rejects_upload_over_size_limit(self):
        with patch.object(video_audio, "MAX_VIDEO_BYTES", 4):
            with self.assertRaisesRegex(ValueError, "200 MB"):
                video_audio.extract_mp3_from_video(b"12345", "anuncio.mp4")

    @patch("video_audio.shutil.which", side_effect=["/usr/bin/ffmpeg", "/usr/bin/ffprobe"])
    @patch("video_audio.subprocess.run")
    def test_rejects_video_without_audio_stream(self, run, _which):
        run.return_value = SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"format": {"duration": "12"}, "streams": [{"codec_type": "video"}]}),
            stderr="",
        )
        with self.assertRaisesRegex(ValueError, "não possui uma faixa de áudio"):
            video_audio.extract_mp3_from_video(b"video", "anuncio.mp4")
        run.assert_called_once()

    @patch("video_audio.shutil.which", side_effect=["/usr/bin/ffmpeg", "/usr/bin/ffprobe"])
    @patch("video_audio.subprocess.run")
    def test_rejects_video_over_duration_limit(self, run, _which):
        run.return_value = SimpleNamespace(
            returncode=0,
            stdout=json.dumps({"format": {"duration": "601"}, "streams": [{"codec_type": "audio"}]}),
            stderr="",
        )
        with self.assertRaisesRegex(ValueError, "no máximo 10 minutos"):
            video_audio.extract_mp3_from_video(b"video", "anuncio.mp4")
        run.assert_called_once()

    @patch("video_audio.shutil.which", side_effect=["/usr/bin/ffmpeg", "/usr/bin/ffprobe"])
    @patch("video_audio.subprocess.run")
    def test_extracts_first_audio_stream_to_mp3(self, run, _which):
        def fake_run(command, **_kwargs):
            if command[0].endswith("ffprobe"):
                return SimpleNamespace(
                    returncode=0,
                    stdout=json.dumps({"format": {"duration": "30"}, "streams": [{"codec_type": "audio"}]}),
                    stderr="",
                )
            Path(command[-1]).write_bytes(b"fake-mp3")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        run.side_effect = fake_run
        audio = video_audio.extract_mp3_from_video(b"video", "anuncio.MP4")
        self.assertEqual(audio, b"fake-mp3")
        self.assertEqual(run.call_count, 2)
        convert_command = run.call_args_list[1].args[0]
        self.assertIn("libmp3lame", convert_command)
        self.assertIn("-vn", convert_command)


if __name__ == "__main__":
    unittest.main()
