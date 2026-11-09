import unittest

from background_music_policy import (
    MAX_BACKGROUND_MUSIC_SECONDS,
    background_pool_duration,
    can_add_background_duration,
    choose_background_track,
)


class BackgroundMusicPolicyTests(unittest.TestCase):
    def test_library_limit_is_five_hours(self):
        self.assertEqual(MAX_BACKGROUND_MUSIC_SECONDS, 18000)

    def test_active_and_paused_tracks_count_toward_quota(self):
        tracks = [
            {"duration": 3600, "status": "ativa"},
            {"duration": 1800, "status": "pausada"},
            {"duration": 7200, "status": "excluida"},
        ]
        self.assertEqual(background_pool_duration(tracks), 5400)

    def test_accepts_exact_five_hour_boundary_and_rejects_overflow(self):
        self.assertTrue(can_add_background_duration(17900, 100))
        self.assertFalse(can_add_background_duration(17900, 101))
        self.assertFalse(can_add_background_duration(18000, 1))

    def test_random_selection_uses_active_tracks_and_avoids_immediate_repeat(self):
        tracks = [
            {"id": "a", "status": "ativa", "file_id": "fa"},
            {"id": "b", "status": "ativa", "file_id": "fb"},
            {"id": "c", "status": "pausada", "file_id": "fc"},
        ]
        selected = choose_background_track(tracks, "a", chooser=lambda choices: choices[0])
        self.assertEqual(selected["id"], "b")

    def test_single_available_track_can_repeat(self):
        tracks = [{"id": "a", "status": "ativa", "file_id": "fa"}]
        selected = choose_background_track(tracks, "a", chooser=lambda choices: choices[0])
        self.assertEqual(selected["id"], "a")

    def test_empty_library_returns_none(self):
        self.assertIsNone(choose_background_track([], None))


if __name__ == "__main__":
    unittest.main()
