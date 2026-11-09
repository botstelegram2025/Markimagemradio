"""Small, testable policies for the advertisement background-music library."""
import random

MAX_BACKGROUND_MUSIC_SECONDS = 5 * 60 * 60
MAX_BACKGROUND_MUSIC_FILE_BYTES = 30 * 1024 * 1024


def background_pool_duration(tracks):
    """Count active and paused tracks toward the five-hour storage quota."""
    total = 0.0
    for track in tracks:
        if track.get("status") not in ("ativa", "pausada"):
            continue
        try:
            total += max(0.0, float(track.get("duration") or 0))
        except (TypeError, ValueError, OverflowError):
            continue
    return round(total, 2)


def can_add_background_duration(current_seconds, incoming_seconds):
    """Return whether an incoming track fits without exceeding the library quota."""
    try:
        current = max(0.0, float(current_seconds))
        incoming = float(incoming_seconds)
    except (TypeError, ValueError, OverflowError):
        return False
    return incoming > 0 and current + incoming <= MAX_BACKGROUND_MUSIC_SECONDS


def choose_background_track(tracks, last_track_id=None, chooser=None):
    """Pick an active track, avoiding the previous track when another is available."""
    active = [track for track in tracks if track.get("status") == "ativa" and track.get("file_id")]
    if not active:
        return None
    alternatives = [track for track in active if track.get("id") != last_track_id]
    candidates = alternatives or active
    return (chooser or random.choice)(candidates)
