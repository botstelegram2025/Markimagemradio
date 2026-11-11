import unittest
from unittest.mock import patch

from music_selection import shuffled_track_ids, take_next_eligible_track


class MusicSelectionTests(unittest.TestCase):
    def test_shuffles_a_deduplicated_copy(self):
        original = ["a", "b", "a", "c"]
        with patch("music_selection.random.shuffle", side_effect=lambda values: values.reverse()):
            shuffled = shuffled_track_ids(original)
        self.assertEqual(shuffled, ["c", "b", "a"])
        self.assertEqual(original, ["a", "b", "a", "c"])

    def test_selects_in_shuffled_deck_order_and_removes_selected_track(self):
        tracks = {
            "track-c": {"id": "track-c", "genre": "Pop"},
            "track-a": {"id": "track-a", "genre": "Rock"},
            "track-b": {"id": "track-b", "genre": "Pop"},
        }
        queue = ["track-c", "track-a", "track-b"]
        selected = take_next_eligible_track(queue, tracks, set())
        self.assertEqual(selected["id"], "track-c")
        self.assertEqual(queue, ["track-a", "track-b"])

    def test_recent_tracks_are_skipped_but_kept_for_later(self):
        tracks = {
            "recent-a": {"id": "recent-a", "genre": "Pop"},
            "fresh": {"id": "fresh", "genre": "Rock"},
            "recent-b": {"id": "recent-b", "genre": "Pop"},
        }
        queue = ["recent-a", "fresh", "recent-b"]
        selected = take_next_eligible_track(queue, tracks, {"recent-a", "recent-b"})
        self.assertEqual(selected["id"], "fresh")
        self.assertEqual(queue, ["recent-a", "recent-b"])

    def test_daypart_genre_is_preferred(self):
        tracks = {
            "pop": {"id": "pop", "genre": "Pop"},
            "rock": {"id": "rock", "genre": "Rock"},
            "mpb": {"id": "mpb", "genre": "MPB"},
        }
        queue = ["pop", "rock", "mpb"]
        selected = take_next_eligible_track(queue, tracks, set(), ["Rock"])
        self.assertEqual(selected["id"], "rock")
        self.assertEqual(queue, ["pop", "mpb"])

    def test_falls_back_to_other_genre_when_no_preferred_track_is_available(self):
        tracks = {
            "recent-rock": {"id": "recent-rock", "genre": "Rock"},
            "pop": {"id": "pop", "genre": "Pop"},
        }
        queue = ["recent-rock", "pop"]
        selected = take_next_eligible_track(queue, tracks, {"recent-rock"}, ["Rock"])
        self.assertEqual(selected["id"], "pop")
        self.assertEqual(queue, ["recent-rock"])

    def test_all_recent_tracks_wait_without_discarding_them(self):
        tracks = {
            "a": {"id": "a", "genre": "Pop"},
            "b": {"id": "b", "genre": "Rock"},
        }
        queue = ["b", "a"]
        selected = take_next_eligible_track(queue, tracks, {"a", "b"})
        self.assertIsNone(selected)
        self.assertEqual(queue, ["b", "a"])

    def test_continuous_station_falls_back_to_next_recent_track_instead_of_silence(self):
        tracks = {
            "a": {"id": "a", "genre": "Pop"},
            "b": {"id": "b", "genre": "Rock"},
        }
        queue = ["b", "a"]
        selected = take_next_eligible_track(
            queue, tracks, {"a", "b"}, allow_recent_fallback=True
        )
        self.assertEqual(selected["id"], "b")
        self.assertEqual(queue, ["a"])

    def test_inactive_tracks_are_removed_from_deck(self):
        tracks = {"active": {"id": "active", "genre": "Pop"}}
        queue = ["deleted", "active"]
        selected = take_next_eligible_track(queue, tracks, set())
        self.assertEqual(selected["id"], "active")
        self.assertEqual(queue, [])


if __name__ == "__main__":
    unittest.main()
