"""Helpers for randomized per-station music rotation."""

import random


def shuffled_track_ids(track_ids):
    """Return a deduplicated copy of track IDs in a freshly shuffled order."""
    shuffled = list(dict.fromkeys(track_ids))
    random.shuffle(shuffled)
    return shuffled


def take_next_eligible_track(queue, tracks_by_id, recent_ids, genres=None, allow_recent_fallback=False):
    """Pop the next shuffled track that is active and not in the recent-play window.

    Recently played IDs remain in the deck, so they can be selected after they age
    out of the three-hour protection window. IDs for inactive/deleted tracks are
    discarded. Matching daypart genres are preferred, with any eligible genre
    used as a fallback if no preferred track is currently available.

    Continuous stations may set allow_recent_fallback=True so an exhausted deck
    reuses its next shuffled active track instead of leaving the broadcast silent.
    """
    queue[:] = [track_id for track_id in queue if track_id in tracks_by_id]
    preferred_genres = set(genres or [])

    if preferred_genres:
        for index, track_id in enumerate(queue):
            if track_id in recent_ids:
                continue
            track = tracks_by_id[track_id]
            if track.get("genre") in preferred_genres:
                queue.pop(index)
                return track

    for index, track_id in enumerate(queue):
        if track_id in recent_ids:
            continue
        track = tracks_by_id[track_id]
        queue.pop(index)
        return track

    if allow_recent_fallback and queue:
        # A continuous station must not stall after an ad when every song is
        # still inside the no-repeat window. The shuffled deck is the fallback.
        return tracks_by_id[queue.pop(0)]

    return None
