import ast
import asyncio
import contextlib
import logging
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROUTES_PATH = Path(__file__).resolve().parents[1] / "routes_radio.py"
ROUTES_TREE = ast.parse(ROUTES_PATH.read_text(encoding="utf-8"))
TESTED_DEFINITIONS = {
    "strip_mp3_metadata",
    "iter_mp3_stream_chunks",
    "PublicRadioBroadcaster",
    "build_station_music_filter",
    "build_station_ad_mix_filter",
    "build_station_background_tail_filter",
    "build_station_crossfade_filter",
    "render_station_audio",
    "render_station_music",
    "render_station_ad_with_background",
    "render_station_background_tail",
    "render_station_music_crossfade",
}
selected_nodes = [
    node for node in ROUTES_TREE.body
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    and node.name in TESTED_DEFINITIONS
]
loaded_names = {node.name for node in selected_nodes}
if loaded_names != TESTED_DEFINITIONS:
    raise RuntimeError(f"Definições de streaming ausentes em routes_radio.py: {TESTED_DEFINITIONS - loaded_names}")

test_namespace = {
    "asyncio": asyncio,
    "PUBLIC_STREAM_CHUNK_SECONDS": 1.0,
    "PUBLIC_STREAM_QUEUE_CHUNKS": 48,
    "RADIO_MUSIC_CUTOFF_SECONDS": 240.0,
    "RADIO_MUSIC_FADE_SECONDS": 1.5,
    "RADIO_AD_BED_VOLUME": 0.06,
    "RADIO_BACKGROUND_FADE_IN_SECONDS": 1.5,
    "RADIO_BACKGROUND_TAIL_SECONDS": 6.0,
    "RADIO_BACKGROUND_CROSSFADE_SECONDS": 1.5,
    "RADIO_SAMPLE_RATE": 44100,
    "logger": logging.getLogger("test.radio"),
    "shutil": shutil,
    "subprocess": subprocess,
    "tempfile": tempfile,
    "Path": Path,
}
isolated_module = ast.Module(body=selected_nodes, type_ignores=[])
exec(compile(isolated_module, str(ROUTES_PATH), "exec"), test_namespace)

PublicRadioBroadcaster = test_namespace["PublicRadioBroadcaster"]
iter_mp3_stream_chunks = test_namespace["iter_mp3_stream_chunks"]
strip_mp3_metadata = test_namespace["strip_mp3_metadata"]
build_station_music_filter = test_namespace["build_station_music_filter"]
build_station_ad_mix_filter = test_namespace["build_station_ad_mix_filter"]
build_station_background_tail_filter = test_namespace["build_station_background_tail_filter"]
build_station_crossfade_filter = test_namespace["build_station_crossfade_filter"]
render_station_audio = test_namespace["render_station_audio"]
render_station_music = test_namespace["render_station_music"]
render_station_ad_with_background = test_namespace["render_station_ad_with_background"]
render_station_background_tail = test_namespace["render_station_background_tail"]
render_station_music_crossfade = test_namespace["render_station_music_crossfade"]


def make_mp3_frame():
    # MPEG-1 Layer III, 128 kbps, 44.1 kHz, no padding: 417 bytes per frame.
    return bytes.fromhex("fffb9064") + bytes(413)


class PublicRadioStreamTests(unittest.TestCase):
    def test_strips_id3v2_and_id3v1_tags(self):
        frame = make_mp3_frame()
        id3_payload = b"metadata"
        size = len(id3_payload)
        synchsafe = bytes([
            (size >> 21) & 0x7F,
            (size >> 14) & 0x7F,
            (size >> 7) & 0x7F,
            size & 0x7F,
        ])
        id3 = b"ID3\x04\x00\x00" + synchsafe + id3_payload
        id3v1 = b"TAG" + bytes(125)

        self.assertEqual(strip_mp3_metadata(id3 + frame + id3v1), frame)

    def test_splits_mp3_only_at_complete_frame_boundaries(self):
        frame = make_mp3_frame()
        source = frame * 30
        chunks = list(iter_mp3_stream_chunks(source, target_seconds=0.20))

        self.assertGreater(len(chunks), 1)
        self.assertEqual(b"".join(chunk for chunk, _duration in chunks), source)
        self.assertTrue(all(len(chunk) % len(frame) == 0 for chunk, _ in chunks))
        expected_duration = 30 * 1152 / 44100
        self.assertAlmostEqual(
            sum(duration for _chunk, duration in chunks),
            expected_duration,
            places=6,
        )

    def test_invalid_audio_does_not_emit_corrupt_chunks(self):
        self.assertEqual(list(iter_mp3_stream_chunks(b"not an mp3")), [])


class SharedBroadcasterTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_subscribers_receive_the_same_station_chunks(self):
        broadcaster = PublicRadioBroadcaster("public-token", "business-1")

        async def idle_broadcast():
            await asyncio.Event().wait()

        broadcaster.run = idle_broadcast
        first = await broadcaster.subscribe()
        second = await broadcaster.subscribe()
        try:
            broadcaster.broadcast(b"frame-1")
            broadcaster.broadcast(b"frame-2")

            self.assertEqual(await first.get(), b"frame-1")
            self.assertEqual(await second.get(), b"frame-1")
            self.assertEqual(await first.get(), b"frame-2")
            self.assertEqual(await second.get(), b"frame-2")
            self.assertEqual(len(broadcaster.subscribers), 2)
        finally:
            await broadcaster.unsubscribe(first)
            await broadcaster.unsubscribe(second)
            if broadcaster.task:
                broadcaster.task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await broadcaster.task

    async def test_slow_listener_is_removed_without_blocking_other_listeners(self):
        broadcaster = PublicRadioBroadcaster("public-token", "business-1")

        async def idle_broadcast():
            await asyncio.Event().wait()

        broadcaster.run = idle_broadcast
        slow = await broadcaster.subscribe()
        healthy = await broadcaster.subscribe()
        try:
            for index in range(64):
                broadcaster.broadcast(f"frame-{index}".encode())
                self.assertEqual(await healthy.get(), f"frame-{index}".encode())
            broadcaster.broadcast(b"overflow-frame")

            self.assertNotIn(slow, broadcaster.subscribers)
            self.assertIn(healthy, broadcaster.subscribers)
            self.assertEqual(await healthy.get(), b"overflow-frame")
        finally:
            await broadcaster.unsubscribe(slow)
            await broadcaster.unsubscribe(healthy)
            if broadcaster.task:
                broadcaster.task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await broadcaster.task


class RealFFmpegStationRenderingTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg não está instalado no ambiente de teste")
    def test_ad_mix_tail_and_crossfade_render_valid_continuous_mp3(self):
        with tempfile.TemporaryDirectory(prefix="markimagem-radio-test-") as temp_dir:
            root = Path(temp_dir)

            def make_tone(name, frequency, duration):
                output = root / name
                subprocess.run(
                    [
                        shutil.which("ffmpeg"),
                        "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                        "-f", "lavfi", "-i",
                        f"sine=frequency={frequency}:duration={duration}",
                        "-ar", "44100", "-ac", "2", "-b:a", "128k", str(output),
                    ],
                    check=True,
                    capture_output=True,
                    timeout=15,
                )
                return output.read_bytes()

            voice = make_tone("voice.mp3", 660, 4)
            background = make_tone("background.mp3", 220, 2)
            music = make_tone("music.mp3", 440, 5)

            segments = [
                (render_station_ad_with_background(voice, background, 4), 4.0),
                (render_station_background_tail(background, 4), 7.5),
                (render_station_music_crossfade(background, 11.5, music, 5), 5.0),
            ]

            for audio_data, expected_duration in segments:
                self.assertIsNotNone(audio_data)
                chunks = list(iter_mp3_stream_chunks(audio_data))
                self.assertTrue(chunks, "FFmpeg precisa produzir quadros MP3 válidos")
                rendered_duration = sum(duration for _chunk, duration in chunks)
                self.assertAlmostEqual(
                    rendered_duration,
                    expected_duration,
                    delta=0.30,
                )


class StationAudioTransitionTests(unittest.TestCase):
    def test_music_is_cut_at_four_minutes_with_final_1_5_second_fade(self):
        graph = build_station_music_filter(300)
        self.assertIn("atrim=duration=240.000", graph)
        self.assertIn("afade=t=out:st=238.500:d=1.500", graph)

    def test_short_music_uses_the_same_final_fade(self):
        graph = build_station_music_filter(180)
        self.assertIn("atrim=duration=180.000", graph)
        self.assertIn("afade=t=out:st=178.500:d=1.500", graph)

    def test_ad_background_uses_six_percent_of_voice_level(self):
        graph = build_station_ad_mix_filter(24)
        self.assertIn("volume=0.060", graph)
        self.assertIn("amix=inputs=2:duration=first", graph)

    def test_background_rises_for_1_5_seconds_then_holds_for_six(self):
        graph = build_station_background_tail_filter(42.75)
        self.assertIn("atrim=start=42.750", graph)
        self.assertIn("if(lt(t,1.5),0.060+(0.940*t/1.5),1.0)", graph)

    def test_background_crossfades_into_next_music_and_music_keeps_end_fade(self):
        graph = build_station_crossfade_filter(68.5, 300)
        self.assertIn("atrim=start=68.500", graph)
        self.assertIn("acrossfade=d=1.500:c1=tri:c2=tri", graph)
        self.assertIn("atrim=start=1.500:duration=238.500", graph)
        # The final fade starts at 237s into the post-crossfade remainder (= 238.5s in the song).
        self.assertIn("afade=t=out:st=237.000:d=1.500", graph)


if __name__ == "__main__":
    unittest.main()
