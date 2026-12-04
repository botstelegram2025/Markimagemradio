import ast
import asyncio
import contextlib
from pathlib import Path
import unittest

from music_selection import take_next_eligible_track


ROUTES_PATH = Path(__file__).resolve().parents[1] / "routes_radio.py"
ROUTES_TREE = ast.parse(ROUTES_PATH.read_text(encoding="utf-8"))
TESTED_DEFINITIONS = {
    "select_next_ad",
    "preview_next_ad",
    "select_music_track",
    "normalize_radio_jingle_interval",
    "normalize_interval_count",
    "radio_ad_interval_settings",
    "should_insert_radio_jingle",
    "radio_jingle_is_due",
    "due_radio_jingles",
    "increment_radio_jingle_counters",
    "should_play_ad_after_jingle",
    "music_fade_filter",
    "music_playback_duration",
    "music_retirement_threshold",
    "get_radio_broadcaster",
    "strip_mp3_metadata",
    "iter_mp3_stream_chunks",
    "PublicRadioBroadcaster",
    "public_ad_mix_filter",
    "apply_radio_ad_preroll",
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
    "PUBLIC_RADIO_BROADCASTERS": {},
    "DEFAULT_RADIO_JINGLE_INTERVAL_SONGS": 3,
    "MUSIC_FADE_START_OFFSET_SECONDS": 2.0,
    "MUSIC_FADE_DURATION_SECONDS": 1.0,
    "MUSIC_PLAYS_PER_ACTIVE_CLIENT": 40,
    "PUBLIC_RADIO_PREFETCH_TIMEOUT_SECONDS": 8.0,
    "take_next_eligible_track": take_next_eligible_track,
    "PUBLIC_AD_VOICE_GAIN": 1.05,
    "PUBLIC_AD_BACKGROUND_GAIN": 0.06,
}
isolated_module = ast.Module(body=selected_nodes, type_ignores=[])
exec(compile(isolated_module, str(ROUTES_PATH), "exec"), test_namespace)

PublicRadioBroadcaster = test_namespace["PublicRadioBroadcaster"]
public_ad_mix_filter = test_namespace["public_ad_mix_filter"]
apply_radio_ad_preroll = test_namespace["apply_radio_ad_preroll"]
iter_mp3_stream_chunks = test_namespace["iter_mp3_stream_chunks"]
strip_mp3_metadata = test_namespace["strip_mp3_metadata"]
get_radio_broadcaster = test_namespace["get_radio_broadcaster"]
should_insert_radio_jingle = test_namespace["should_insert_radio_jingle"]
radio_jingle_is_due = test_namespace["radio_jingle_is_due"]
due_radio_jingles = test_namespace["due_radio_jingles"]
increment_radio_jingle_counters = test_namespace["increment_radio_jingle_counters"]
should_play_ad_after_jingle = test_namespace["should_play_ad_after_jingle"]
normalize_radio_jingle_interval = test_namespace["normalize_radio_jingle_interval"]
radio_ad_interval_settings = test_namespace["radio_ad_interval_settings"]
music_fade_filter = test_namespace["music_fade_filter"]
music_playback_duration = test_namespace["music_playback_duration"]
music_retirement_threshold = test_namespace["music_retirement_threshold"]
select_music_track = test_namespace["select_music_track"]


def make_mp3_frame():
    # MPEG-1 Layer III, 128 kbps, 44.1 kHz, no padding: 417 bytes per frame.
    return bytes.fromhex("fffb9064") + bytes(413)


class ContinuousMusicFallbackTests(unittest.TestCase):
    def test_prefers_non_recent_tracks_before_fallback(self):
        tracks = {
            "recent": {"id": "recent", "genre": "Pop"},
            "fresh": {"id": "fresh", "genre": "Rock"},
        }
        queue = ["recent", "fresh"]
        selected = select_music_track(
            queue, tracks, {"recent"}, allow_recent_fallback=True
        )
        self.assertEqual(selected["id"], "fresh")
        self.assertEqual(queue, ["recent"])

    def test_falls_back_only_when_continuous_mode_is_enabled(self):
        tracks = {
            "a": {"id": "a", "genre": "Pop"},
            "b": {"id": "b", "genre": "Rock"},
        }
        queue = ["b", "a"]
        self.assertIsNone(select_music_track(queue, tracks, {"a", "b"}))
        self.assertEqual(queue, ["b", "a"])

        selected = select_music_track(
            queue, tracks, {"a", "b"}, allow_recent_fallback=True
        )
        self.assertEqual(selected["id"], "b")
        self.assertEqual(queue, ["a"])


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


class SharedTimelineAndJinglePolicyTests(unittest.TestCase):
    def setUp(self):
        test_namespace["PUBLIC_RADIO_BROADCASTERS"].clear()

    def test_public_and_private_players_resolve_the_same_broadcaster_instance(self):
        public_side = get_radio_broadcaster("business-1")
        private_side = get_radio_broadcaster("business-1")

        self.assertIs(public_side, private_side)
        self.assertIsNone(public_side.token)
        self.assertEqual(len(test_namespace["PUBLIC_RADIO_BROADCASTERS"]), 1)

    def test_different_businesses_keep_separate_station_timelines(self):
        first = get_radio_broadcaster("business-1")
        second = get_radio_broadcaster("business-2")

        self.assertIsNot(first, second)
        self.assertEqual(len(test_namespace["PUBLIC_RADIO_BROADCASTERS"]), 2)

    def test_master_ad_interval_settings_are_normalized_and_station_specific(self):
        first = radio_ad_interval_settings({"music_per_interval": 2, "ads_per_interval": 2})
        second = radio_ad_interval_settings({"music_per_interval": 5, "ads_per_interval": 1})
        self.assertEqual(first, {"music_per_interval": 2, "ads_per_interval": 2})
        self.assertEqual(second, {"music_per_interval": 5, "ads_per_interval": 1})
        self.assertEqual(radio_ad_interval_settings({}), {
            "music_per_interval": 1, "ads_per_interval": 1
        })
        self.assertEqual(
            radio_ad_interval_settings({"music_per_interval": 0, "ads_per_interval": 99}),
            {"music_per_interval": 1, "ads_per_interval": 50},
        )

    def test_jingle_uses_the_customer_song_interval_and_is_independent_of_ads(self):
        self.assertTrue(should_insert_radio_jingle(3, 3, True, True))
        self.assertFalse(should_insert_radio_jingle(2, 3, True, True))
        self.assertTrue(should_insert_radio_jingle(1, 1, True, True))
        self.assertFalse(should_insert_radio_jingle(3, 3, False, True))
        self.assertFalse(should_insert_radio_jingle(3, 3, True, False))
        self.assertEqual(normalize_radio_jingle_interval(0), 1)
        self.assertEqual(normalize_radio_jingle_interval(99), 50)

    def test_each_jingle_has_an_independent_song_interval(self):
        state = {"jingle_song_counters": {"short": 3, "long": 3}}
        jingles = [
            {"id": "short", "interval_songs": 3},
            {"id": "long", "interval_songs": 8},
        ]
        self.assertTrue(radio_jingle_is_due(3, jingles[0]))
        self.assertFalse(radio_jingle_is_due(3, jingles[1]))
        self.assertEqual([row["id"] for row in due_radio_jingles(state, jingles)], ["short"])

    def test_song_counter_advances_each_active_jingle_and_resets_only_selected_jingle(self):
        state = {"jingle_song_counters": {"a": 2, "b": 6, "removed": 9}}
        jingles = [{"id": "a"}, {"id": "b"}]
        counters = increment_radio_jingle_counters(state, jingles)
        self.assertEqual(counters, {"a": 3, "b": 7})
        counters["a"] = 0
        self.assertEqual(counters["b"], 7)

    def test_global_music_retirement_limit_scales_with_active_clients(self):
        self.assertEqual(music_retirement_threshold(1), 40)
        self.assertEqual(music_retirement_threshold(10), 400)
        self.assertEqual(music_retirement_threshold(40), 1600)
        self.assertEqual(music_retirement_threshold(50), 2000)
        self.assertEqual(music_retirement_threshold(0), 0)
        self.assertEqual(music_retirement_threshold(None), 0)

    def test_music_fade_starts_two_seconds_before_end_and_stops_at_fade_completion(self):
        self.assertEqual(
            music_fade_filter(200),
            "afade=t=out:st=198.000:d=1.000",
        )
        self.assertEqual(music_playback_duration(200), 199.0)
        self.assertEqual(music_fade_filter(3), "afade=t=out:st=1.000:d=1.000")
        self.assertEqual(music_playback_duration(3), 2.0)
        self.assertEqual(music_fade_filter(0.5), "afade=t=out:st=0.000:d=0.500")
        self.assertEqual(music_playback_duration(0.5), 0.5)
        self.assertIsNone(music_fade_filter(None))
        self.assertIsNone(music_playback_duration(0))

    def test_jingle_query_is_scoped_to_the_station_business(self):
        preview = next(
            node for node in ROUTES_TREE.body
            if isinstance(node, ast.AsyncFunctionDef)
            and node.name == "preview_next_radio_jingle"
        )
        self.assertIn("business_id", ast.unparse(preview))

    def test_both_authenticated_and_public_endpoints_use_the_same_broadcaster_factory(self):
        endpoint_names = {"authenticated_radio_live", "public_radio_live"}
        endpoints = {
            node.name: node for node in ROUTES_TREE.body
            if isinstance(node, ast.AsyncFunctionDef) and node.name in endpoint_names
        }
        self.assertEqual(set(endpoints), endpoint_names)
        for endpoint in endpoints.values():
            calls = {
                node.func.id for node in ast.walk(endpoint)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            }
            self.assertIn("get_radio_broadcaster", calls)

    def test_broadcast_loop_no_longer_depends_on_public_token_validation(self):
        broadcaster = next(
            node for node in ROUTES_TREE.body
            if isinstance(node, ast.ClassDef) and node.name == "PublicRadioBroadcaster"
        )
        run_method = next(
            node for node in broadcaster.body
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "run"
        )
        calls = {
            node.func.id for node in ast.walk(run_method)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        self.assertIn("ensure_radio_broadcast_access", calls)
        self.assertIn("advance", calls)
        self.assertNotIn("resolve_public_business", calls)


class PublicAdPrefetchTests(unittest.IsolatedAsyncioTestCase):
    async def test_preview_does_not_consume_the_persisted_ad_queue(self):
        state = {"ad_queue": ["ad-2", "ad-1"], "songs_since_break": 1}
        original_queue = list(state["ad_queue"])
        ads = [
            {"id": "ad-1", "title": "Primeiro"},
            {"id": "ad-2", "title": "Próximo"},
        ]

        selected = test_namespace["preview_next_ad"](state, ads)

        self.assertEqual(selected["id"], "ad-2")
        self.assertEqual(state["ad_queue"], original_queue)

    async def test_load_item_audio_uses_matching_prefetched_ad_and_background(self):
        broadcaster = PublicRadioBroadcaster("public-token", "business-1")
        loop = asyncio.get_running_loop()
        task = loop.create_future()
        task.set_result({
            "ad_id": "ad-1",
            "background_id": "bed-1",
            "audio_data": b"prepared-ad-with-bed",
        })
        broadcaster.prefetch_task = task

        audio = await broadcaster.load_item_audio({
            "type": "ad",
            "id": "ad-1",
            "background_music": {"id": "bed-1"},
            "media_url": "/api/media/voice-file",
        })

        self.assertEqual(audio, b"prepared-ad-with-bed")
        self.assertIsNone(broadcaster.prefetch_task)

    async def test_new_prefetch_replaces_a_stale_cached_sequence(self):
        broadcaster = PublicRadioBroadcaster("public-token", "business-1")
        broadcaster.prefetched_sequence = {
            "ad_id": "old-ad",
            "jingle_id": "old-jingle",
            "jingle_audio_data": b"stale-jingle",
        }
        task = asyncio.get_running_loop().create_future()
        task.set_result({
            "ad_id": "new-ad",
            "background_id": None,
            "audio_data": b"new-ad-audio",
            "jingle_id": "new-jingle",
            "jingle_audio_data": b"new-jingle-audio",
        })
        broadcaster.prefetch_task = task

        audio = await broadcaster.load_item_audio({
            "type": "ad",
            "id": "new-ad",
            "media_url": "/api/media/new-ad-file",
        })

        self.assertEqual(audio, b"new-ad-audio")
        self.assertIsNone(broadcaster.prefetched_sequence)
        self.assertIsNone(broadcaster.prefetch_task)

    async def test_prefetched_jingle_keeps_the_same_interval_ad_for_playback_after_it(self):
        broadcaster = PublicRadioBroadcaster("public-token", "business-1")
        loop = asyncio.get_running_loop()
        task = loop.create_future()
        task.set_result({
            "ad_id": "ad-1",
            "background_id": "bed-1",
            "audio_data": b"prepared-ad-with-bed",
            "jingle_id": "jingle-1",
            "jingle_audio_data": b"prepared-jingle",
        })
        broadcaster.prefetch_task = task

        jingle_audio = await broadcaster.load_item_audio({
            "type": "jingle",
            "id": "jingle-1",
            "media_url": "/api/media/jingle-file",
        })
        self.assertEqual(jingle_audio, b"prepared-jingle")
        # The ad from this interval remains cached and is consumed next.
        self.assertEqual(broadcaster.prefetched_sequence["ad_id"], "ad-1")
        self.assertIsNone(broadcaster.prefetch_task)

        ad_audio = await broadcaster.load_item_audio({
            "type": "ad",
            "id": "ad-1",
            "background_music": {"id": "bed-1"},
            "media_url": "/api/media/ad-file",
        })
        self.assertEqual(ad_audio, b"prepared-ad-with-bed")
        self.assertIsNone(broadcaster.prefetched_sequence)

    def test_ad_is_scheduled_after_jingle_only_when_same_interval_has_eligible_ad(self):
        self.assertTrue(should_play_ad_after_jingle("jingle", True))
        self.assertFalse(should_play_ad_after_jingle("jingle", False))
        self.assertFalse(should_play_ad_after_jingle("music", True))
        self.assertFalse(should_play_ad_after_jingle("ad", True))

    def test_jingle_library_endpoints_are_separate_from_music_and_background_routes(self):
        expected = {
            "list_radio_jingles",
            "update_radio_jingle_settings",
            "upload_radio_jingles",
            "patch_radio_jingle",
        }
        found = {
            node.name for node in ROUTES_TREE.body
            if isinstance(node, ast.AsyncFunctionDef)
        }
        self.assertTrue(expected.issubset(found))

    def test_broadcaster_starts_prefetch_during_music_playback(self):
        broadcaster = next(
            node for node in ROUTES_TREE.body
            if isinstance(node, ast.ClassDef) and node.name == "PublicRadioBroadcaster"
        )
        run_method = next(
            node for node in broadcaster.body
            if isinstance(node, ast.AsyncFunctionDef) and node.name == "run"
        )
        self.assertTrue(any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "create_task"
            and node.args
            and isinstance(node.args[0], ast.Call)
            and isinstance(node.args[0].func, ast.Attribute)
            and node.args[0].func.attr == "prefetch_next_ad_audio"
            for node in ast.walk(run_method)
        ))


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



class PublicAdMixGainTests(unittest.TestCase):
    def test_ad_mix_uses_configured_volume_and_one_shared_preroll_timeline(self):
        self.assertEqual(test_namespace["PUBLIC_AD_VOICE_GAIN"], 1.05)
        self.assertEqual(test_namespace["PUBLIC_AD_BACKGROUND_GAIN"], 0.06)
        mix_filter = public_ad_mix_filter()
        self.assertIn("volume=1.050,adelay=3000|3000[voice]", mix_filter)
        self.assertIn("volume=0.060,afade=t=in:st=0:d=3.000", mix_filter)
        self.assertIn("afade=t=out:st=30.000:d=3.000", mix_filter)
        self.assertIn("duration=longest", mix_filter)
        self.assertIn("normalize=0[mix]", mix_filter)

    def test_ad_mix_filter_honors_station_specific_values(self):
        mix_filter = public_ad_mix_filter(
            pre_roll_seconds=5,
            volume_percent=12,
            fade_out_seconds=2,
            voice_duration=10,
        )
        self.assertIn("adelay=5000|5000", mix_filter)
        self.assertIn("volume=0.120", mix_filter)
        self.assertIn("afade=t=in:st=0:d=5.000", mix_filter)
        self.assertIn("afade=t=out:st=13.000:d=2.000", mix_filter)

    def test_preroll_is_added_to_ad_timeline_only_once(self):
        item = {"type": "ad", "duration": 12}
        self.assertEqual(apply_radio_ad_preroll(item, 3), 3)
        self.assertEqual(item["duration"], 15)
        self.assertEqual(apply_radio_ad_preroll(item, 3), 0)
        self.assertEqual(item["duration"], 15)

    def test_preroll_does_not_change_music_or_disabled_ads(self):
        music = {"type": "music", "duration": 120}
        self.assertEqual(apply_radio_ad_preroll(music, 3), 0)
        self.assertEqual(music["duration"], 120)
        ad = {"type": "ad", "duration": 12}
        self.assertEqual(apply_radio_ad_preroll(ad, 0), 0)
        self.assertEqual(ad["duration"], 12)

