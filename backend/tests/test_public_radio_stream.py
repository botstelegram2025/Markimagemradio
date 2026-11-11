import ast
import asyncio
import contextlib
from pathlib import Path
import unittest


ROUTES_PATH = Path(__file__).resolve().parents[1] / "routes_radio.py"
ROUTES_TREE = ast.parse(ROUTES_PATH.read_text(encoding="utf-8"))
TESTED_DEFINITIONS = {
    "strip_mp3_metadata",
    "iter_mp3_stream_chunks",
    "PublicRadioBroadcaster",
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
    "PUBLIC_STREAM_CHUNK_SECONDS": 0.25,
    "PUBLIC_STREAM_QUEUE_CHUNKS": 64,
}
isolated_module = ast.Module(body=selected_nodes, type_ignores=[])
exec(compile(isolated_module, str(ROUTES_PATH), "exec"), test_namespace)

PublicRadioBroadcaster = test_namespace["PublicRadioBroadcaster"]
iter_mp3_stream_chunks = test_namespace["iter_mp3_stream_chunks"]
strip_mp3_metadata = test_namespace["strip_mp3_metadata"]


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


if __name__ == "__main__":
    unittest.main()
