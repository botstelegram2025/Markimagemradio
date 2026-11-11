import asyncio
import logging
import shutil
import subprocess
import tempfile
from pathlib import Path
from datetime import datetime, timedelta

from music_selection import shuffled_track_ids, take_next_eligible_track
from background_music_policy import choose_background_track

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field

from core import (db, now, now_iso, new_id, local_now, get_current_user, require_roles, STAFF, ROLE_CLIENT,
                  ROLE_SUPER, AD_PLAYABLE, read_file, subscription_access, ad_is_eligible, audit, log_error)

router = APIRouter()
logger = logging.getLogger(__name__)
P = {"_id": 0}
DEFAULT_RULES = {
    "ads_paused": False,
    "dayparts": [],
    "enabled": True,
}
RULE_KEYS = tuple(DEFAULT_RULES)

async def get_rules(business_id):
    g = await db.programming_rules.find_one({"scope": "global"}, P) or {}
    rules = {**DEFAULT_RULES, **{k: g[k] for k in RULE_KEYS if k in g}}
    o = await db.programming_rules.find_one({"scope": "business", "business_id": business_id}, P)
    if o and o.get("enabled"):
        rules.update({k: o[k] for k in RULE_KEYS if k in o and k != "enabled"})
    return rules


def media_url(fid):
    return f"/api/media/{fid}" if fid else None


def ad_publication_order_key(ad):
    """Mais recente primeiro, usando criação como desempate e fallback legado."""
    return (
        str(ad.get("published_at") or ad.get("approved_at") or ad.get("created_at") or ""),
        str(ad.get("created_at") or ""),
        str(ad.get("id") or ""),
    )


async def eligible_ads(business_id, dt):
    """Retorna anúncios válidos, sem limite de repetições ou de execuções por hora."""
    ads = await db.ads.find(
        {"business_id": {"$in": [business_id, None]}, "status": {"$in": list(AD_PLAYABLE)}},
        P,
    ).to_list(500)
    ads = [ad for ad in ads if ad_is_eligible(ad, dt)]
    ads.sort(key=ad_publication_order_key, reverse=True)
    return ads


def select_next_ad(state, ads):
    """Percorre os anúncios elegíveis em rodízio; um único anúncio pode repetir sempre."""
    if not ads:
        state["ad_queue"] = []
        return None

    by_id = {ad["id"]: ad for ad in ads}
    queue = []
    seen = set()

    # Aproveita a fila gravada, removendo anúncios que deixaram de ser elegíveis.
    for ad_id in state.get("ad_queue") or []:
        if ad_id in by_id and ad_id not in seen:
            queue.append(ad_id)
            seen.add(ad_id)

    # Inclui anúncios novos na ordem da publicação.
    for ad in ads:
        if ad["id"] not in seen:
            queue.append(ad["id"])
            seen.add(ad["id"])

    selected_id = queue.pop(0)
    queue.append(selected_id)
    state["ad_queue"] = queue
    return by_id[selected_id]

async def next_track(state, rules, dt, business_id, allow_recent_fallback=False):
    pl = await db.playlists.find_one({"active": True}, P)
    if not pl or not pl.get("items"):
        return None, state

    if state.get("playlist_id") != pl["id"]:
        state["playlist_id"], state["pos"] = pl["id"], 0
        state["music_queue"] = []

    items = pl["items"]
    n = len(items)
    if not n:
        return None, state

    genres = []
    for dp in rules.get("dayparts") or []:
        if int(dp.get("start_hour", 0)) <= dt.hour < int(dp.get("end_hour", 24)) and dp.get("genres"):
            genres = dp["genres"]
            break

    tracks = {
        t["id"]: t
        for t in await db.tracks.find(
            {"id": {"$in": items}, "status": "ativa"}, P
        ).to_list(50000)
    }

    # Evita repetir músicas tocadas nas últimas três horas neste estabelecimento;
    # a ordem da seleção é definida pelo baralho aleatório persistido por estação.
    cutoff = (now() - timedelta(hours=3)).isoformat()
    recent = await db.playback_history.find(
        {
            "business_id": business_id,
            "type": "music",
            "started_at": {"$gte": cutoff},
        },
        {"ref_id": 1, "_id": 0},
    ).to_list(50000)
    recent_ids = {r["ref_id"] for r in recent if r.get("ref_id")}

    # Cada estabelecimento mantém sua própria ordem aleatória. O baralho só é
    # renovado quando todas as faixas ativas da playlist já foram selecionadas.
    # Faixas tocadas nas últimas três horas ficam aguardando e não são descartadas.
    active_ids = list(dict.fromkeys(track_id for track_id in items if track_id in tracks))
    active_id_set = set(active_ids)
    queue = list(dict.fromkeys(
        track_id for track_id in (state.get("music_queue") or [])
        if track_id in active_id_set
    ))
    queued_ids = set(queue)
    missing_ids = [track_id for track_id in active_ids if track_id not in queued_ids]
    if missing_ids:
        queue.extend(shuffled_track_ids(missing_ids))
    if not queue and active_ids:
        queue = shuffled_track_ids(active_ids)

    track = take_next_eligible_track(
        queue, tracks, recent_ids, genres,
        allow_recent_fallback=allow_recent_fallback,
    )
    state["music_queue"] = queue
    if track:
        state["pos"] = (items.index(track["id"]) + 1) % n
        state.pop("_wait_for_tracks_3h", None)
        return track, state

    # Diferencia playlist sem faixas ativas da espera pelo limite de três horas.
    state["_wait_for_tracks_3h"] = bool(tracks)
    return None, state

async def next_background_music(state):
    rows = await db.radio_background_music.find({"status": "ativa"}, P).to_list(1000)
    selected = choose_background_track(rows, state.get("last_background_music_id"))
    if not selected:
        return None
    state["last_background_music_id"] = selected["id"]
    await db.radio_background_music.update_one(
        {"id": selected["id"]},
        {"$inc": {"play_count": 1}, "$set": {"last_played_at": now_iso()}},
    )
    return {
        "id": selected["id"],
        "title": selected.get("title", "Fundo musical"),
        "artist": selected.get("artist", ""),
        "duration": selected.get("duration", 0),
        "media_url": media_url(selected.get("file_id")),
    }


async def advance(business_id, allow_recent_fallback=False):
    dt = local_now()
    rules = await get_rules(business_id)
    state = await db.radio_states.find_one({"business_id": business_id}, P) or \
        {"business_id": business_id, "pos": 0, "songs_since_break": 0, "ad_queue": [], "recent_tracks": []}
    state.pop("_wait_for_tracks_3h", None)
    if state.get("sequence_version") != "music_ad_v1":
        # Zera contadores e filas do modelo antigo apenas na primeira execução
        # após a atualização, para iniciar com música e seguir o novo ciclo.
        state["songs_since_break"] = 0
        state["ad_queue"] = []
        state["sequence_version"] = "music_ad_v1"
    item = None

    # Ciclo fixo: uma música e, na transição seguinte, um anúncio.
    # Se os anúncios estiverem pausados ou não houver nenhum elegível,
    # a rádio continua com música e tenta novamente na próxima transição.
    ad_due = int(state.get("songs_since_break", 0) or 0) >= 1
    if ad_due and not rules.get("ads_paused"):
        ads = await eligible_ads(business_id, dt)
        ad = select_next_ad(state, ads)
        if ad:
            item = ("ad", ad)
            state["songs_since_break"] = 0

    if not item:
        track, state = await next_track(
            state, rules, dt, business_id,
            allow_recent_fallback=allow_recent_fallback,
        )
        if track:
            item = ("music", track)
            state["songs_since_break"] = 1
            state["recent_tracks"] = ([track["id"]] + state.get("recent_tracks", []))[:20]

    if not item:
        state["current"] = None
        await db.radio_states.replace_one({"business_id": business_id}, state, upsert=True)
        return None

    kind, doc = item
    if kind == "ad":
        out = {"type": "ad", "id": doc["id"], "title": doc["title"], "artist": doc.get("business_name", ""),
               "duration": doc.get("duration", 0), "media_url": media_url(doc["audio_file_id"]), "cover_url": None,
               "category_id": doc.get("category_id")}
        await db.ads.update_one({"id": doc["id"]}, {"$inc": {"play_count": 1}, "$set": {"last_played_at": now_iso()}})
        out["background_music"] = (
            await next_background_music(state)
            if doc.get("background_music_enabled", True) else None
        )
    else:
        out = {"type": "music", "id": doc["id"], "title": doc["title"], "artist": doc.get("artist", ""),
               "duration": doc.get("duration", 0), "media_url": media_url(doc["file_id"]),
               "cover_url": media_url(doc.get("cover_file_id")), "genre": doc.get("genre")}
        await db.tracks.update_one({"id": doc["id"]}, {"$inc": {"play_count": 1}, "$set": {"last_played_at": now_iso()}})

    hid = new_id()
    out["history_id"] = hid
    out["started_at"] = now_iso()
    await db.playback_history.insert_one({"id": hid, "business_id": business_id, "type": out["type"],
                                          "ref_id": out["id"], "title": out["title"], "artist": out["artist"],
                                          "duration": out["duration"], "started_at": out["started_at"],
                                          "date": dt.date().isoformat()})
    state["current"] = out
    state["updated_at"] = now_iso()
    await db.radio_states.replace_one({"business_id": business_id}, state, upsert=True)
    return out


async def resolve_business(user, business_id: str | None):
    if user["role"] == ROLE_CLIENT:
        bid = user.get("business_id")
        ok, sub, reason = await subscription_access(bid)
        if not ok:
            raise HTTPException(402, reason)
        return bid
    if not business_id:
        raise HTTPException(400, "Selecione o estabelecimento para ouvir a rádio")
    return business_id


@router.post("/radio/next")
async def radio_next(business_id: str | None = None, user=Depends(get_current_user)):
    bid = await resolve_business(user, business_id)
    item = await advance(bid)
    if not item:
        state = await db.radio_states.find_one({"business_id": bid}, P) or {}
        if state.get("_wait_for_tracks_3h"):
            raise HTTPException(
                409,
                "WAITING_TRACKS_3H: Todas as músicas disponíveis foram tocadas nas últimas 3 horas. A rádio tentará novamente."
            )
        raise HTTPException(409, "Programação vazia: nenhuma música ativa na playlist. Contate a MarkImagem.")
    return item



@router.get("/radio/ad-due")
async def radio_ad_due(business_id: str | None = None, user=Depends(get_current_user)):
    """Consulta se há anúncio disponível após a música atual, sem consumir a fila."""
    bid = await resolve_business(user, business_id)
    dt = local_now()
    rules = await get_rules(bid)
    if rules.get("ads_paused"):
        return {"due": False}

    state = await db.radio_states.find_one({"business_id": bid}, P) or {}
    if int(state.get("songs_since_break", 0) or 0) < 1:
        return {"due": False}

    return {"due": bool(await eligible_ads(bid, dt))}


@router.get("/radio/status")
async def radio_status(business_id: str | None = None, user=Depends(get_current_user)):
    bid = user.get("business_id") if user["role"] == ROLE_CLIENT else business_id
    if not bid:
        raise HTTPException(400, "Estabelecimento não informado")
    ok, sub, reason = await subscription_access(bid)
    state = await db.radio_states.find_one({"business_id": bid}, P) or {}
    cur = state.get("current")
    on_air = bool(cur and cur.get("started_at") and datetime.fromisoformat(cur["started_at"]) +
                  timedelta(seconds=float(cur.get("duration") or 0) + 60) > now())
    pl = await db.playlists.find_one({"active": True}, {"_id": 0, "items": 0})
    return {"allowed": ok, "reason": reason, "subscription_status": (sub or {}).get("status"), "on_air": on_air,
            "current": cur if on_air else None, "playlist": pl}




# ---------------- one live timeline per public station ----------------
PUBLIC_STREAM_CHUNK_SECONDS = 1.0
PUBLIC_STREAM_QUEUE_CHUNKS = 48
PUBLIC_RADIO_BROADCASTERS = {}


def strip_mp3_metadata(data: bytes) -> bytes:
    """Remove leading ID3v2 and trailing ID3v1 tags from an MP3 byte stream."""
    start = 0
    end = len(data)
    if end >= 10 and data[:3] == b"ID3":
        size_bytes = data[6:10]
        if all(value < 0x80 for value in size_bytes):
            tag_size = (
                (size_bytes[0] << 21)
                | (size_bytes[1] << 14)
                | (size_bytes[2] << 7)
                | size_bytes[3]
            )
            start = min(end, 10 + tag_size)
    if end - start >= 128 and data[end - 128:end - 125] == b"TAG":
        end -= 128
    return data[start:end]


def iter_mp3_stream_chunks(data: bytes, target_seconds: float = PUBLIC_STREAM_CHUNK_SECONDS):
    """Yield MP3 frame-aligned chunks and their exact playback duration."""
    data = strip_mp3_metadata(data)
    cursor = 0
    chunk = bytearray()
    chunk_duration = 0.0
    frame_count = 0

    mpeg1_layer1 = [0, 32, 64, 96, 128, 160, 192, 224, 256, 288, 320, 352, 384, 416, 448]
    mpeg1_layer2 = [0, 32, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 384]
    mpeg1_layer3 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320]
    mpeg2_layer1 = [0, 32, 48, 56, 64, 80, 96, 112, 128, 144, 160, 176, 192, 224, 256]
    mpeg2_layer23 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160]
    sample_rates = [44100, 48000, 32000]

    while cursor + 4 <= len(data):
        header = int.from_bytes(data[cursor:cursor + 4], "big")
        if (header >> 21) != 0x7FF:
            cursor += 1
            continue

        version = (header >> 19) & 0x3
        layer = (header >> 17) & 0x3
        bitrate_index = (header >> 12) & 0xF
        sample_index = (header >> 10) & 0x3
        padding = (header >> 9) & 0x1

        if version == 1 or layer == 0 or bitrate_index in (0, 15) or sample_index == 3:
            cursor += 1
            continue

        if version == 3:
            bitrate_table = {
                3: mpeg1_layer1,
                2: mpeg1_layer2,
                1: mpeg1_layer3,
            }[layer]
            sample_rate = sample_rates[sample_index]
            samples_per_frame = 384 if layer == 3 else 1152
        else:
            bitrate_table = mpeg2_layer1 if layer == 3 else mpeg2_layer23
            divisor = 2 if version == 2 else 4
            sample_rate = sample_rates[sample_index] // divisor
            samples_per_frame = 384 if layer == 3 else (1152 if layer == 2 else 576)

        bitrate = bitrate_table[bitrate_index] * 1000
        if layer == 3:
            frame_length = int((12 * bitrate / sample_rate + padding) * 4)
        elif layer == 1 and version != 3:
            frame_length = int(72 * bitrate / sample_rate) + padding
        else:
            frame_length = int(144 * bitrate / sample_rate) + padding

        if frame_length < 4 or cursor + frame_length > len(data):
            break

        frame = data[cursor:cursor + frame_length]
        duration = samples_per_frame / sample_rate
        if chunk and (
            chunk_duration >= target_seconds
            or chunk_duration + duration > target_seconds * 1.75
        ):
            yield bytes(chunk), chunk_duration
            chunk = bytearray()
            chunk_duration = 0.0
            frame_count = 0

        chunk.extend(frame)
        chunk_duration += duration
        frame_count += 1
        cursor += frame_length

    if chunk and frame_count:
        yield bytes(chunk), chunk_duration


RADIO_MUSIC_CUTOFF_SECONDS = 240.0
RADIO_MUSIC_FADE_SECONDS = 1.5
RADIO_AD_BED_VOLUME = 0.06
RADIO_BACKGROUND_FADE_IN_SECONDS = 1.5
RADIO_BACKGROUND_TAIL_SECONDS = 6.0
RADIO_BACKGROUND_CROSSFADE_SECONDS = 1.5
RADIO_SAMPLE_RATE = 44100


def probe_radio_audio_duration(audio_data: bytes):
    """Return the media duration using FFprobe, or None when unavailable."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe or not audio_data:
        return None
    with tempfile.TemporaryDirectory(prefix="markimagem-radio-probe-") as temp_dir:
        source_path = Path(temp_dir) / "source-audio"
        source_path.write_bytes(audio_data)
        try:
            result = subprocess.run(
                [
                    ffprobe, "-v", "error", "-show_entries", "format=duration",
                    "-of", "default=noprint_wrappers=1:nokey=1", str(source_path),
                ],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            duration = float((result.stdout or "").strip())
            return duration if duration > 0 else None
        except (OSError, ValueError, subprocess.SubprocessError):
            return None


def build_station_music_filter(duration_seconds: float):
    """Cut music at four minutes and fade its final 1.5 seconds."""
    duration = max(0.1, min(float(duration_seconds), RADIO_MUSIC_CUTOFF_SECONDS))
    fade_duration = min(RADIO_MUSIC_FADE_SECONDS, duration)
    fade_start = max(0.0, duration - fade_duration)
    return (
        "[0:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,"
        f"atrim=duration={duration:.3f},asetpts=PTS-STARTPTS,"
        f"afade=t=out:st={fade_start:.3f}:d={fade_duration:.3f}:curve=tri[out]"
    )


def build_station_ad_mix_filter(duration_seconds: float):
    """Keep voice at unity and background music at 6% of the voice level."""
    duration = max(0.1, float(duration_seconds))
    return (
        "[0:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[voice];"
        "[1:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,"
        f"volume={RADIO_AD_BED_VOLUME:.3f}[bed];"
        "[voice][bed]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
        f"atrim=duration={duration:.3f},asetpts=PTS-STARTPTS[out]"
    )


def build_station_background_tail_filter(offset_seconds: float):
    """Resume the ad's looping bed, raise it over 1.5s, then hold for six seconds."""
    offset = max(0.0, float(offset_seconds))
    return (
        f"[0:a]atrim=start={offset:.3f},asetpts=PTS-STARTPTS,"
        "aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,"
        f"volume='if(lt(t,1.5),{RADIO_AD_BED_VOLUME:.3f}+({1 - RADIO_AD_BED_VOLUME:.3f}*t/1.5),1.0)':eval=frame[out]"
    )


def build_station_crossfade_filter(background_offset: float, music_duration: float):
    """Crossfade the resumed bed into the next song, then preserve its final fade-out."""
    offset = max(0.0, float(background_offset))
    duration = max(0.1, min(float(music_duration), RADIO_MUSIC_CUTOFF_SECONDS))
    crossfade = min(RADIO_BACKGROUND_CROSSFADE_SECONDS, duration)
    remainder = max(0.0, duration - crossfade)
    fade_duration = min(RADIO_MUSIC_FADE_SECONDS, remainder)
    fade_start = max(0.0, remainder - fade_duration)
    return (
        f"[0:a]atrim=start={offset:.3f},asetpts=PTS-STARTPTS,"
        "aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo[bed];"
        "[1:a]aresample=44100,aformat=sample_fmts=fltp:channel_layouts=stereo,"
        "asplit=2[music_head_src][music_rest_src];"
        f"[music_head_src]atrim=duration={crossfade:.3f},asetpts=PTS-STARTPTS[music_head];"
        f"[bed][music_head]acrossfade=d={crossfade:.3f}:c1=tri:c2=tri[xfade];"
        f"[music_rest_src]atrim=start={crossfade:.3f}:duration={remainder:.3f},"
        "asetpts=PTS-STARTPTS,"
        f"afade=t=out:st={fade_start:.3f}:d={fade_duration:.3f}:curve=tri[music_tail];"
        "[xfade][music_tail]concat=n=2:v=0:a=1[out]"
    )


def render_station_audio(inputs, input_options, filter_graph, duration_seconds, timeout=45):
    """Render an MP3 segment with FFmpeg; return None if rendering is unavailable."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        logger.warning("FFmpeg ausente; aplicando fallback de áudio sem processamento.")
        return None
    if not inputs or any(not data for data in inputs):
        logger.warning("Renderização de áudio ignorada: entrada vazia.")
        return None

    with tempfile.TemporaryDirectory(prefix="markimagem-radio-mix-") as temp_dir:
        root = Path(temp_dir)
        output_path = root / "rendered.mp3"
        command = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-filter_complex_threads", "1", "-y"]
        for index, audio_data in enumerate(inputs):
            input_path = root / f"input-{index}.audio"
            input_path.write_bytes(audio_data)
            options = input_options[index] if index < len(input_options) else []
            command.extend(options)
            command.extend(["-i", str(input_path)])

        command.extend([
            "-filter_complex", filter_graph,
            "-map", "[out]", "-vn",
            "-ar", str(RADIO_SAMPLE_RATE), "-ac", "2",
            "-c:a", "libmp3lame", "-b:a", "128k",
            "-map_metadata", "-1", "-id3v2_version", "0", "-write_xing", "0",
        ])
        if duration_seconds is not None:
            command.extend(["-t", f"{max(0.1, float(duration_seconds)):.3f}"])
        command.extend(["-f", "mp3", str(output_path)])

        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
            if result.returncode == 0 and output_path.is_file():
                rendered = output_path.read_bytes()
                if rendered:
                    return rendered
            detail = (result.stderr or result.stdout or "").strip()
            logger.warning(
                "FFmpeg não concluiu a mixagem (código %s, limite %.1fs): %s",
                result.returncode,
                timeout,
                detail[-1500:],
            )
        except subprocess.TimeoutExpired:
            logger.warning(
                "FFmpeg excedeu o limite de %.1fs; a rádio seguirá com áudio de contingência.",
                timeout,
            )
        except OSError as exc:
            logger.warning("Não foi possível executar FFmpeg: %s", exc)
    return None

def render_station_music(audio_data: bytes, duration_seconds: float):
    duration = max(0.1, min(float(duration_seconds), RADIO_MUSIC_CUTOFF_SECONDS))
    return render_station_audio(
        [audio_data], [[]], build_station_music_filter(duration), duration, timeout=30
    )


def render_station_ad_with_background(voice_data: bytes, background_data: bytes, duration_seconds: float):
    duration = max(0.1, float(duration_seconds))
    return render_station_audio(
        [voice_data, background_data],
        [[], ["-stream_loop", "-1"]],
        build_station_ad_mix_filter(duration),
        duration,
        timeout=20,
    )


def render_station_background_tail(background_data: bytes, offset_seconds: float):
    duration = RADIO_BACKGROUND_FADE_IN_SECONDS + RADIO_BACKGROUND_TAIL_SECONDS
    return render_station_audio(
        [background_data],
        [["-stream_loop", "-1"]],
        build_station_background_tail_filter(offset_seconds),
        duration,
        timeout=10,
    )


def render_station_music_crossfade(
    background_data: bytes,
    background_offset: float,
    music_data: bytes,
    music_duration: float,
):
    duration = max(0.1, min(float(music_duration), RADIO_MUSIC_CUTOFF_SECONDS))
    if duration <= RADIO_BACKGROUND_CROSSFADE_SECONDS:
        return render_station_music(music_data, duration)
    return render_station_audio(
        [background_data, music_data],
        [["-stream_loop", "-1"], []],
        build_station_crossfade_filter(background_offset, duration),
        duration,
        timeout=20,
    )


class PublicRadioBroadcaster:
    """One server-side programming cursor and audio timeline shared by all station listeners."""

    def __init__(self, token: str | None, business_id: str):
        self.token = token
        self.business_id = business_id
        self.subscribers = set()
        self.task = None
        self.lock = asyncio.Lock()
        self.stopped = False

    async def subscribe(self):
        queue = asyncio.Queue(maxsize=PUBLIC_STREAM_QUEUE_CHUNKS)
        async with self.lock:
            self.subscribers.add(queue)
            if self.task is None or self.task.done():
                self.stopped = False
                self.task = asyncio.create_task(self.run())
        return queue

    async def unsubscribe(self, queue):
        async with self.lock:
            self.subscribers.discard(queue)

    def broadcast(self, chunk):
        for queue in tuple(self.subscribers):
            try:
                queue.put_nowait(chunk)
            except asyncio.QueueFull:
                # A slow client must not delay the station for everyone else.
                self.subscribers.discard(queue)
                while not queue.empty():
                    try:
                        queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                try:
                    queue.put_nowait(None)
                except asyncio.QueueFull:
                    pass

    async def broadcast_audio(self, audio_data: bytes):
        chunks = list(iter_mp3_stream_chunks(audio_data))
        if not chunks:
            raise RuntimeError("Não foi possível identificar quadros MP3 válidos na faixa.")
        loop = asyncio.get_running_loop()
        next_deadline = loop.time()
        for chunk, duration in chunks:
            if self.stopped:
                return
            self.broadcast(chunk)
            next_deadline += duration
            # One absolute clock prevents scheduler overhead from accumulating as drift.
            await asyncio.sleep(max(0.0, next_deadline - loop.time()))

    async def load_item_audio(self, item):
        media_id = str(item.get("media_url") or "").rstrip("/").rsplit("/", 1)[-1]
        file_doc = await db.files.find_one({"id": media_id, "is_deleted": False}, P)
        if (
            not file_doc
            or file_doc.get("kind") not in PUBLIC_MEDIA_KINDS
            or (file_doc.get("business_id") and file_doc.get("business_id") != self.business_id)
            or not await public_file_is_playable(file_doc, self.business_id)
        ):
            raise RuntimeError("A faixa selecionada não está disponível para esta rádio.")

        audio_data, _content_type = await read_file(file_doc)
        duration = await asyncio.to_thread(probe_radio_audio_duration, audio_data)
        if not duration:
            try:
                duration = float(item.get("duration") or 0)
            except (TypeError, ValueError):
                duration = 0
        if duration <= 0:
            raise RuntimeError("Não foi possível identificar a duração do áudio selecionado.")

        background_data = None
        if item.get("type") == "ad" and item.get("background_music"):
            background_id = str(
                item["background_music"].get("media_url") or ""
            ).rstrip("/").rsplit("/", 1)[-1]
            background_doc = await db.files.find_one(
                {"id": background_id, "is_deleted": False}, P
            )
            if (
                background_doc
                and background_doc.get("kind") == "radio_background"
                and (not background_doc.get("business_id") or background_doc.get("business_id") == self.business_id)
                and await public_file_is_playable(background_doc, self.business_id)
            ):
                background_data, _background_type = await read_file(background_doc)

        return strip_mp3_metadata(audio_data), duration, background_data

    async def run(self):
        pending_background = None
        try:
            while not self.stopped:
                try:
                    await resolve_radio_business(self.business_id)
                    # Only this station-wide task advances the shared programming cursor.
                    item = await advance(self.business_id, allow_recent_fallback=True)
                    if not item:
                        await asyncio.sleep(5)
                        continue

                    raw_audio, duration, background_data = await self.load_item_audio(item)
                    audio_data = raw_audio

                    if item.get("type") == "music":
                        if pending_background:
                            transition = pending_background
                            rendered = await asyncio.to_thread(
                                render_station_music_crossfade,
                                transition["audio"],
                                transition["offset"],
                                raw_audio,
                                min(duration, RADIO_MUSIC_CUTOFF_SECONDS),
                            )
                            pending_background = None
                        else:
                            rendered = None
                        if rendered is None:
                            rendered = await asyncio.to_thread(
                                render_station_music,
                                raw_audio,
                                min(duration, RADIO_MUSIC_CUTOFF_SECONDS),
                            )
                        audio_data = rendered or raw_audio
                        await self.broadcast_audio(audio_data)
                        continue

                    if item.get("type") == "ad":
                        tail_audio = None
                        if background_data:
                            mixed = await asyncio.to_thread(
                                render_station_ad_with_background,
                                raw_audio,
                                background_data,
                                duration,
                            )
                            if mixed:
                                audio_data = mixed
                            else:
                                logger.warning(
                                    "%s: mixagem do anúncio falhou; locução será preservada sem fundo.",
                                    self.business_id,
                                )

                            # O pós-anúncio é renderizado independentemente da mixagem
                            # da voz. Assim, uma falha no mix não elimina a transição.
                            tail_audio = await asyncio.to_thread(
                                render_station_background_tail,
                                background_data,
                                duration,
                            )
                            if not tail_audio:
                                logger.warning(
                                    "%s: cauda do fundo não foi renderizada; será tentado crossfade direto.",
                                    self.business_id,
                                )

                        await self.broadcast_audio(audio_data)
                        if tail_audio:
                            await self.broadcast_audio(tail_audio)
                        if background_data:
                            pending_background = {
                                "audio": background_data,
                                "offset": duration + (
                                    RADIO_BACKGROUND_FADE_IN_SECONDS + RADIO_BACKGROUND_TAIL_SECONDS
                                    if tail_audio else 0.0
                                ),
                            }
                        else:
                            pending_background = None
                        continue

                    await self.broadcast_audio(audio_data)

                except HTTPException as exc:
                    if exc.status_code in (402, 403, 404):
                        self.stopped = True
                        self.broadcast(None)
                        return
                    await asyncio.sleep(2)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    await log_error(
                        "radio_broadcast",
                        f"{self.business_id}: {exc}",
                        business_id=self.business_id,
                    )
                    await asyncio.sleep(2)
        finally:
            async with self.lock:
                if self.task is asyncio.current_task():
                    self.task = None
                    current_task = asyncio.current_task()
                    shutting_down = bool(current_task and current_task.cancelling())
                    if self.subscribers and not self.stopped and not shutting_down:
                        self.task = asyncio.create_task(self.run())


async def get_radio_broadcaster(business_id: str):
    broadcaster = PUBLIC_RADIO_BROADCASTERS.get(business_id)
    if broadcaster is None:
        broadcaster = PublicRadioBroadcaster(None, business_id)
        PUBLIC_RADIO_BROADCASTERS[business_id] = broadcaster
    return broadcaster


async def resolve_radio_business(business_id: str):
    business = await db.businesses.find_one({"id": business_id}, P)
    if not business or business.get("status") != "ativo":
        raise HTTPException(404, "Rádio não encontrada ou desativada")
    allowed, _subscription, reason = await subscription_access(business_id)
    if not allowed:
        raise HTTPException(402, reason or "Rádio temporariamente indisponível")
    return business


async def radio_stream_response(business_id: str):
    await resolve_radio_business(business_id)
    broadcaster = await get_radio_broadcaster(business_id)
    queue = await broadcaster.subscribe()

    async def stream():
        try:
            while True:
                chunk = await queue.get()
                if chunk is None:
                    return
                yield chunk
        finally:
            await broadcaster.unsubscribe(queue)

    return StreamingResponse(
        stream(),
        media_type="audio/mpeg",
        headers={
            "Cache-Control": "no-store, no-transform",
            "Content-Disposition": "inline",
            "X-Accel-Buffering": "no",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/radio/live")
async def authenticated_radio_live(user=Depends(get_current_user)):
    """Authenticated clients join the same continuous station stream as public listeners."""
    business_id = await resolve_business(user, None)
    return await radio_stream_response(business_id)


# ---------------- public radio (token-based, no login) ----------------
PUBLIC_MEDIA_KINDS = {"music", "cover", "ad_audio", "radio_background"}


async def resolve_public_business(token: str):
    if not token or len(token) < 32:
        raise HTTPException(404, "Rádio pública não encontrada")
    business = await db.businesses.find_one({"radio_public_token": token}, P)
    if not business or business.get("status") != "ativo":
        raise HTTPException(404, "Rádio pública não encontrada")
    allowed, subscription, reason = await subscription_access(business["id"])
    if not allowed:
        raise HTTPException(402, reason or "Rádio temporariamente indisponível")
    return business


async def public_file_is_playable(file_doc: dict, business_id: str) -> bool:
    """Permite somente mídias ligadas à programação ativa desta estação."""
    file_id = file_doc["id"]
    kind = file_doc.get("kind")

    if kind in ("music", "cover"):
        playlist = await db.playlists.find_one({"active": True}, {"_id": 0, "items": 1}) or {}
        track_ids = playlist.get("items") or []
        if not track_ids:
            return False
        field = "file_id" if kind == "music" else "cover_file_id"
        return bool(await db.tracks.find_one({
            "id": {"$in": track_ids},
            field: file_id,
            "status": "ativa",
        }, {"_id": 1}))

    if kind == "ad_audio":
        ads = await db.ads.find({
            "audio_file_id": file_id,
            "business_id": {"$in": [business_id, None]},
            "status": {"$in": list(AD_PLAYABLE)},
        }, P).to_list(100)
        return any(ad_is_eligible(ad, local_now()) for ad in ads)

    if kind == "radio_background":
        return bool(await db.radio_background_music.find_one({
            "file_id": file_id,
            "status": "ativa",
        }, {"_id": 1}))

    return False


def publicize_radio_item(item: dict, token: str) -> dict:
    """Converte URLs internas em URLs públicas limitadas ao token da estação."""
    if not isinstance(item, dict):
        return item
    out = dict(item)
    for field in ("media_url", "cover_url"):
        url = out.get(field)
        if url:
            file_id = str(url).rstrip("/").rsplit("/", 1)[-1]
            out[field] = f"/api/public/radio/{token}/media/{file_id}"
    if isinstance(out.get("background_music"), dict):
        out["background_music"] = publicize_radio_item(out["background_music"], token)
    return out


@router.get("/public/radio/{token}")
async def public_radio_info(token: str):
    """Informações mínimas para abrir o player público, sem expor dados cadastrais."""
    business = await resolve_public_business(token)
    return {"name": business.get("name") or "Rádio", "available": True}


@router.post("/public/radio/{token}/next")
async def public_radio_next(token: str):
    # Public listeners must never advance the station independently. The
    # station-wide broadcaster is the only owner of the programming cursor.
    await resolve_public_business(token)
    raise HTTPException(
        410,
        "A rádio pública agora usa uma transmissão contínua compartilhada."
    )


@router.get("/public/radio/{token}/ad-due")
async def public_radio_ad_due(token: str):
    business = await resolve_public_business(token)
    dt = local_now()
    rules = await get_rules(business["id"])
    if rules.get("ads_paused"):
        return {"due": False}

    state = await db.radio_states.find_one({"business_id": business["id"]}, P) or {}
    if int(state.get("songs_since_break", 0) or 0) < 1:
        return {"due": False}

    return {"due": bool(await eligible_ads(business["id"], dt))}



@router.get("/public/radio/{token}/live")
async def public_radio_live(token: str):
    """Public listeners join the same station-wide stream used by authenticated clients."""
    business = await resolve_public_business(token)
    return await radio_stream_response(business["id"])


@router.get("/public/radio/{token}/media/{file_id}")
async def public_radio_media(token: str, file_id: str, request: Request):
    business = await resolve_public_business(token)
    file_doc = await db.files.find_one({"id": file_id, "is_deleted": False}, P)
    if not file_doc or file_doc.get("kind") not in PUBLIC_MEDIA_KINDS:
        raise HTTPException(404, "Arquivo não encontrado")
    owner_business = file_doc.get("business_id")
    if owner_business and owner_business != business["id"]:
        raise HTTPException(403, "Arquivo não pertence a esta rádio")
    if not await public_file_is_playable(file_doc, business["id"]):
        raise HTTPException(404, "Mídia não faz parte da programação ativa desta rádio")
    try:
        data, content_type = await read_file(file_doc)
    except Exception as e:
        await log_error("public_media", f"{file_id}: {e}", business_id=business["id"])
        raise HTTPException(503, "Áudio temporariamente indisponível")
    size = len(data)
    headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "no-store",
        "Content-Disposition": "inline",
        "X-Content-Type-Options": "nosniff",
    }
    range_header = request.headers.get("range")
    if range_header and range_header.startswith("bytes="):
        start_part, _, end_part = range_header[6:].partition("-")
        try:
            start = int(start_part) if start_part else 0
            end = min(int(end_part) if end_part else size - 1, size - 1)
        except ValueError:
            raise HTTPException(416, "Intervalo inválido")
        if start < 0 or end < start or start >= size:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        return Response(data[start:end + 1], status_code=206, media_type=content_type, headers=headers)
    return Response(data, media_type=content_type, headers=headers)


class RadioPresenceIn(BaseModel):
    playing: bool = False
    connection: str = Field(
        default="idle",
        pattern="^(idle|connecting|live|buffering|reconnecting|error)$",
    )
    current_id: str | None = Field(default=None, max_length=120)
    current_type: str | None = Field(default=None, pattern="^(music|ad)$")
    current_title: str = Field(default="", max_length=200)
    current_artist: str = Field(default="", max_length=200)
    current_duration: float = Field(default=0, ge=0, le=14400)
    current_started_at: str | None = Field(default=None, max_length=64)


@router.post("/radio/presence")
async def radio_presence(body: RadioPresenceIn, user=Depends(require_roles(ROLE_CLIENT))):
    """Registra a presença do portal do cliente e o item que o player informa estar tocando."""
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(403, "Estabelecimento não vinculado ao usuário")

    current = None
    if body.playing and body.current_title:
        current = {
            "id": body.current_id,
            "type": body.current_type or "music",
            "title": body.current_title,
            "artist": body.current_artist,
            "duration": body.current_duration,
            "started_at": body.current_started_at,
        }

    last_seen = now_iso()
    await db.client_presence.update_one(
        {"_id": f"client:{user['id']}"},
        {"$set": {
            "business_id": business_id,
            "user_id": user["id"],
            "last_seen": last_seen,
            "playing": bool(current),
            "connection": body.connection,
            "current": current,
        }},
        upsert=True,
    )
    return {"ok": True, "last_seen": last_seen}


@router.get("/admin/radio/online")
async def admin_radio_online(user=Depends(require_roles(*STAFF))):
    """Lista estabelecimentos online, agrupando usuários conectados."""
    cutoff = (now() - timedelta(seconds=90)).isoformat()
    presences = await db.client_presence.find(
        {"last_seen": {"$gte": cutoff}}, P
    ).sort("last_seen", -1).to_list(5000)

    business_ids = list({p.get("business_id") for p in presences if p.get("business_id")})
    businesses = await db.businesses.find(
        {"id": {"$in": business_ids}},
        {"_id": 0, "id": 1, "name": 1, "status": 1},
    ).to_list(max(len(business_ids), 1)) if business_ids else []
    business_by_id = {b["id"]: b for b in businesses}

    grouped = {}
    for presence in presences:
        business_id = presence.get("business_id")
        if business_id not in business_by_id:
            continue
        grouped.setdefault(business_id, []).append(presence)

    clients = []
    for business_id, connected_users in grouped.items():
        business = business_by_id[business_id]
        active_sessions = [
            p for p in connected_users if p.get("playing") and p.get("current")
        ]
        selected = active_sessions[0] if active_sessions else connected_users[0]
        clients.append({
            "business_id": business_id,
            "business_name": business.get("name") or "Estabelecimento",
            "business_status": business.get("status") or "ativo",
            "users_online": len(connected_users),
            "playing": bool(active_sessions),
            "connection": selected.get("connection") or "idle",
            "current": selected.get("current") if active_sessions else None,
            "last_seen": connected_users[0].get("last_seen"),
        })

    clients.sort(key=lambda c: c["business_name"].casefold())
    return {
        "online": len(clients),
        "users_online_total": sum(client["users_online"] for client in clients),
        "clients": clients,
        "updated_at": now_iso(),
        "offline_after_seconds": 90,
    }


class EventIn(BaseModel):
    type: str
    message: str = ""
    business_id: str | None = None


@router.post("/radio/event")
async def radio_event(body: EventIn, user=Depends(get_current_user)):
    bid = user.get("business_id") or body.business_id
    await db.stream_events.insert_one({"id": new_id(), "business_id": bid, "type": body.type[:40],
                                       "message": body.message[:500], "user_id": user["id"], "created_at": now_iso()})
    return {"ok": True}


@router.get("/media/{file_id}")
async def media(file_id: str, request: Request, user=Depends(get_current_user)):
    f = await db.files.find_one({"id": file_id, "is_deleted": False}, P)
    if not f:
        raise HTTPException(404, "Arquivo não encontrado")
    if user["role"] == ROLE_CLIENT:
        own = f.get("business_id") and f["business_id"] == user.get("business_id")
        shared = not f.get("business_id") and f["kind"] in ("music", "cover", "ad_audio", "radio_background")
        if not (own or shared):
            raise HTTPException(403, "Acesso negado")
    try:
        data, ct = await read_file(f)
    except Exception as e:
        await log_error("media", f"{file_id}: {e}")
        raise HTTPException(503, "Arquivo temporariamente indisponível")
    size = len(data)
    headers = {"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=3600"}
    rng = request.headers.get("range")
    if rng and rng.startswith("bytes="):
        s, _, e = rng[6:].partition("-")
        start = int(s) if s else 0
        end = min(int(e) if e else size - 1, size - 1)
        if start >= size:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
        return Response(data[start:end + 1], status_code=206, media_type=ct, headers=headers)
    return Response(data, media_type=ct, headers=headers)


@router.get("/client/history")
async def client_history(type: str = "", date_from: str = "", date_to: str = "",
                         user=Depends(require_roles(ROLE_CLIENT))):
    q = {"business_id": user["business_id"]}
    if type:
        q["type"] = type
    if date_from or date_to:
        q["date"] = {k: v for k, v in (("$gte", date_from), ("$lte", date_to)) if v}
    return await db.playback_history.find(q, P).sort("started_at", -1).to_list(500)


@router.get("/admin/playback")
async def admin_history(business_id: str = "", type: str = "", user=Depends(require_roles(*STAFF))):
    q = {k: v for k, v in {"business_id": business_id, "type": type}.items() if v}
    return await db.playback_history.find(q, P).sort("started_at", -1).to_list(500)


def public_programming_rules(doc):
    """Oculta as antigas opções de intervalo e repetição já descontinuadas."""
    clean = dict(doc or {})
    for key in (
        "_id", "order", "priority_categories", "mode", "every_n", "every_minutes",
        "ads_per_break", "max_break_seconds", "max_ad_seconds_per_hour",
        "max_repeats_per_hour", "peak_hours", "peak_ads_per_break", "low_hours",
        "campaign",
    ):
        clean.pop(key, None)
    return clean

@router.get("/admin/programming/rules")
async def get_global_rules(business_id: str = "", user=Depends(require_roles(*STAFF))):
    if business_id:
        o = await db.programming_rules.find_one({"scope": "business", "business_id": business_id}, P)
        return public_programming_rules(
            o or {**DEFAULT_RULES, "enabled": False, "scope": "business", "business_id": business_id}
        )
    o = await db.programming_rules.find_one({"scope": "global"}, P) or {**DEFAULT_RULES, "scope": "global"}
    return public_programming_rules(o)


@router.put("/admin/programming/rules")
async def put_rules(body: dict, business_id: str = "", user=Depends(require_roles(ROLE_SUPER))):
    clean = {k: body[k] for k in RULE_KEYS if k in body}
    for key in ("ads_paused", "enabled"):
        if key in clean and not isinstance(clean[key], bool):
            raise HTTPException(400, f"Valor inválido para {key}")
    if "dayparts" in clean and not isinstance(clean["dayparts"], list):
        raise HTTPException(400, "Valor inválido para dayparts")

    q = {"scope": "business", "business_id": business_id} if business_id else {"scope": "global"}
    await db.programming_rules.update_one(q, {"$set": {**clean, **q, "updated_at": now_iso()}}, upsert=True)
    await audit(user, "rules_update", "programming_rules", business_id or "global", clean)
    return public_programming_rules(await db.programming_rules.find_one(q, P))
