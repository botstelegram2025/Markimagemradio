import ast
import asyncio
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import AsyncMock, patch


ROUTES_PATH = Path(__file__).resolve().parents[1] / "routes_radio.py"
ROUTES_TREE = ast.parse(ROUTES_PATH.read_text(encoding="utf-8"))
TESTED_DEFINITIONS = {
    "strip_mp3_metadata",
    "iter_mp3_stream_chunks",
    "PublicRadioBroadcaster",
    "build_public_ad_mix_filter",
    "render_public_ad_with_background",
}
selected_nodes = [
    node for node in ROUTES_TREE.body
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
    and node.name in TESTED_DEFINITIONS
]
loaded_names = {node.name for node in selected_nodes}
if loaded_names != TESTED_DEFINITIONS:
    raise RuntimeError(
        f"Definições de streaming ausentes em routes_radio.py: {TESTED_DEFINITIONS - loaded_names}"
    )

test_namespace = {
    "asyncio": asyncio,
    "PUBLIC_STREAM_CHUNK_SECONDS": 1.0,
    "PUBLIC_STREAM_QUEUE_CHUNKS": 48,
    "RADIO_MUSIC_CUTOFF_SECONDS": 240.0,
    "RADIO_TRANSITION_GAP_SECONDS": 1.5,
    "RADIO_AD_BED_VOLUME": 0.06,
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
build_public_ad_mix_filter = test_namespace["build_public_ad_mix_filter"]
render_public_ad_with_background = test_namespace["render_public_ad_with_background"]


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

    def test_limits_music_to_four_minutes_without_reencoding(self):
        frame = make_mp3_frame()
        source = frame * 10000
        chunks = list(iter_mp3_stream_chunks(source, max_duration_seconds=240))
        streamed = b"".join(chunk for chunk, _duration in chunks)
        durations = sum(duration for _chunk, duration in chunks)

        self.assertTrue(streamed)
        self.assertLess(len(streamed), len(source))
        self.assertLessEqual(durations, 240)
        self.assertGreater(durations, 239.9)

    def test_short_duration_limit_stops_on_complete_mp3_frames(self):
        frame = make_mp3_frame()
        source = frame * 30
        chunks = list(iter_mp3_stream_chunks(source, max_duration_seconds=0.20))
        streamed = b"".join(chunk for chunk, _duration in chunks)
        duration = sum(value for _chunk, value in chunks)

        self.assertTrue(streamed)
        self.assertEqual(len(streamed) % len(frame), 0)
        self.assertLessEqual(duration, 0.20)
        self.assertGreater(duration, 0.15)

    def test_invalid_audio_does_not_emit_corrupt_chunks(self):
        self.assertEqual(list(iter_mp3_stream_chunks(b"not an mp3")), [])


class PublicRadioArchitectureTests(unittest.TestCase):
    def test_public_broadcaster_keeps_ad_background_but_has_no_transition_renderers(self):
        broadcaster = next(
            node for node in ROUTES_TREE.body
            if isinstance(node, ast.ClassDef) and node.name == "PublicRadioBroadcaster"
        )
        run_method = next(
            node for node in broadcaster.body
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "run"
        )
        called_names = {
            node.func.id
            for node in ast.walk(run_method)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        self.assertNotIn("render_station_background_tail", called_names)
        self.assertNotIn("render_station_music_crossfade", called_names)

        advance_call = next(
            node for node in ast.walk(run_method)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "advance"
        )
        kwargs = {keyword.arg: keyword.value for keyword in advance_call.keywords}
        self.assertIsInstance(kwargs["include_background_music"], ast.Constant)
        self.assertTrue(kwargs["include_background_music"].value)

        program_method = next(
            node for node in broadcaster.body
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "broadcast_program_item"
        )
        uses_simple_ad_mix = any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "to_thread"
            and node.args
            and isinstance(node.args[0], ast.Name)
            and node.args[0].id == "render_public_ad_with_background"
            for node in ast.walk(program_method)
        )
        self.assertTrue(uses_simple_ad_mix)

    def test_transition_gap_is_exactly_one_and_a_half_seconds(self):
        self.assertEqual(test_namespace["RADIO_TRANSITION_GAP_SECONDS"], 1.5)


class PublicRadioTransitionTests(unittest.IsolatedAsyncioTestCase):
    async def test_music_is_passed_through_without_rendering_and_waits_1_5_seconds(self):
        broadcaster = PublicRadioBroadcaster(None, "business-1")
        audio = make_mp3_frame() * 10
        broadcaster.load_item_audio = AsyncMock(return_value=(audio, None))
        broadcaster.broadcast_audio = AsyncMock()

        with patch("asyncio.sleep", new_callable=AsyncMock) as sleep, \
             patch("asyncio.to_thread", new_callable=AsyncMock) as to_thread:
            await broadcaster.broadcast_program_item({"type": "music"})

        broadcaster.load_item_audio.assert_awaited_once_with({"type": "music"})
        broadcaster.broadcast_audio.assert_awaited_once_with(
            audio,
            max_duration_seconds=240.0,
        )
        to_thread.assert_not_awaited()
        sleep.assert_awaited_once_with(1.5)

    async def test_ad_uses_only_simple_voice_and_bed_mix_then_1_5_second_gap(self):
        broadcaster = PublicRadioBroadcaster(None, "business-1")
        voice = make_mp3_frame() * 10
        background = make_mp3_frame() * 20
        mixed = make_mp3_frame() * 15
        broadcaster.load_item_audio = AsyncMock(return_value=(voice, background))
        broadcaster.broadcast_audio = AsyncMock()

        with patch("asyncio.sleep", new_callable=AsyncMock) as sleep, \
             patch("asyncio.to_thread", new_callable=AsyncMock, return_value=mixed) as to_thread:
            await broadcaster.broadcast_program_item({"type": "ad"})

        to_thread.assert_awaited_once_with(
            render_public_ad_with_background,
            voice,
            background,
        )
        broadcaster.broadcast_audio.assert_awaited_once_with(
            mixed,
            max_duration_seconds=None,
        )
        sleep.assert_awaited_once_with(1.5)

    async def test_ad_without_background_still_plays_voice_and_advances(self):
        broadcaster = PublicRadioBroadcaster(None, "business-1")
        voice = make_mp3_frame() * 10
        broadcaster.load_item_audio = AsyncMock(return_value=(voice, None))
        broadcaster.broadcast_audio = AsyncMock()

        with patch("asyncio.sleep", new_callable=AsyncMock) as sleep, \
             patch("asyncio.to_thread", new_callable=AsyncMock) as to_thread:
            await broadcaster.broadcast_program_item({"type": "ad"})

        to_thread.assert_not_awaited()
        broadcaster.broadcast_audio.assert_awaited_once_with(
            voice,
            max_duration_seconds=None,
        )
        sleep.assert_awaited_once_with(1.5)

    def test_ad_mix_keeps_voice_full_and_background_at_six_percent(self):
        graph = build_public_ad_mix_filter()
        self.assertIn("volume=0.060", graph)
        self.assertIn("amix=inputs=2:duration=first", graph)
        self.assertIn("normalize=0", graph)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg não está instalado no ambiente de teste")
    def test_real_ffmpeg_mix_produces_usable_ad_audio_with_separate_bed(self):
        with tempfile.TemporaryDirectory(prefix="markimagem-radio-ad-test-") as temp_dir:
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

            voice = make_tone("voice.mp3", 660, 3)
            background = make_tone("background.mp3", 220, 1)
            mixed = render_public_ad_with_background(voice, background)

            self.assertIsNotNone(mixed)
            chunks = list(iter_mp3_stream_chunks(mixed))
            self.assertTrue(chunks)
            duration = sum(seconds for _chunk, seconds in chunks)
            self.assertAlmostEqual(duration, 3.0, delta=0.30)

    async def test_stopped_station_does_not_wait_for_another_transition(self):
        broadcaster = PublicRadioBroadcaster(None, "business-1")
        broadcaster.stopped = True
        broadcaster.load_item_audio = AsyncMock(return_value=(make_mp3_frame(), None))
        broadcaster.broadcast_audio = AsyncMock()

        with patch("asyncio.sleep", new_callable=AsyncMock) as sleep:
            await broadcaster.broadcast_program_item({"type": "music"})

        broadcaster.broadcast_audio.assert_awaited_once()
        sleep.assert_not_awaited()

    async def test_all_subscribers_receive_the_same_station_chunks(self):
        broadcaster = PublicRadioBroadcaster(None, "business-1")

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
                try:
                    await broadcaster.task
                except asyncio.CancelledError:
                    pass

    async def test_slow_listener_is_removed_without_blocking_other_listeners(self):
        broadcaster = PublicRadioBroadcaster(None, "business-1")

        async def idle_broadcast():
            await asyncio.Event().wait()

        broadcaster.run = idle_broadcast
        slow = await broadcaster.subscribe()
        healthy = await broadcaster.subscribe()
        try:
            for index in range(48):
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
                try:
                    await broadcaster.task
                except asyncio.CancelledError:
                    pass


if __name__ == "__main__":
    unittest.main()
