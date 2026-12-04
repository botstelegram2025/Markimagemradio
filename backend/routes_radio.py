import asyncio
import hashlib
import io
import shutil
import subprocess
import tempfile
from pathlib import Path
from datetime import datetime, timedelta

from music_selection import shuffled_track_ids, take_next_eligible_track
from background_music_policy import choose_background_track
from continuous_audio import ContinuousMP3Encoder, decode_to_pcm, crossfade_pcm_frame, PCM_FRAME_BYTES
from routes_radio_clock import get_radio_clock_config, prepare_radio_clock_pcm
from radio_clock_policy import should_insert_clock_before_break, clock_audio_is_current

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File, Form
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, Field
from mutagen.mp3 import MP3

from core import (db, now, now_iso, new_id, local_now, get_current_user, require_roles, STAFF, ROLE_CLIENT,
                  ROLE_SUPER, AD_PLAYABLE, read_file, store_file, subscription_access, ad_is_eligible, audit, log_error,
                  delete_file_if_unreferenced)

router = APIRouter()
P = {"_id": 0}
MAX_RADIO_JINGLE_FILE_BYTES = 30 * 1024 * 1024
MAX_RADIO_JINGLE_DURATION_SECONDS = 300.0
radio_jingle_upload_lock = asyncio.Lock()
DEFAULT_RULES = {
    "ads_paused": False,
    "dayparts": [],
    "enabled": True,
    # Intervalo de veiculação definido pelo Administrador Master por rádio.
    "music_per_interval": 1,
    "ads_per_interval": 1,
}
RULE_KEYS = tuple(DEFAULT_RULES)


def normalize_interval_count(value, default=1, maximum=50):
    try:
        count = int(value)
    except (TypeError, ValueError):
        count = default
    return max(1, min(maximum, count))


def radio_ad_interval_settings(rules):
    return {
        "music_per_interval": normalize_interval_count(rules.get("music_per_interval", 1)),
        "ads_per_interval": normalize_interval_count(rules.get("ads_per_interval", 1)),
    }


DEFAULT_RADIO_BACKGROUND_MIX_SETTINGS = {
    "pre_roll_seconds": 3,
    "volume_percent": 6,
    "fade_out_seconds": 3,
}


def normalize_radio_background_mix_settings(settings):
    settings = settings or {}

    def bounded_int(key, default, minimum, maximum):
        try:
            value = int(settings.get(key, default))
        except (TypeError, ValueError):
            value = default
        return max(minimum, min(maximum, value))

    return {
        "pre_roll_seconds": bounded_int(
            "pre_roll_seconds", DEFAULT_RADIO_BACKGROUND_MIX_SETTINGS["pre_roll_seconds"], 0, 15
        ),
        "volume_percent": bounded_int(
            "volume_percent", DEFAULT_RADIO_BACKGROUND_MIX_SETTINGS["volume_percent"], 0, 100
        ),
        "fade_out_seconds": bounded_int(
            "fade_out_seconds", DEFAULT_RADIO_BACKGROUND_MIX_SETTINGS["fade_out_seconds"], 0, 15
        ),
    }


async def get_radio_background_mix_settings(business_id):
    stored = await db.radio_background_mix_settings.find_one(
        {"business_id": business_id}, P
    ) or {}
    return {
        "business_id": business_id,
        **normalize_radio_background_mix_settings(stored),
    }


@router.get("/admin/radio/background-mix-settings")
async def radio_background_mix_settings(business_id: str, user=Depends(require_roles(*STAFF))):
    if not await db.businesses.find_one({"id": business_id}, {"_id": 1}):
        raise HTTPException(404, "Estabelecimento não encontrado")
    return await get_radio_background_mix_settings(business_id)


@router.put("/admin/radio/background-mix-settings")
async def save_radio_background_mix_settings(
    business_id: str, body: dict, user=Depends(require_roles(*STAFF))
):
    if not await db.businesses.find_one({"id": business_id}, {"_id": 1}):
        raise HTTPException(404, "Estabelecimento não encontrado")
    try:
        values = {
            "pre_roll_seconds": int(body.get("pre_roll_seconds", 3)),
            "volume_percent": int(body.get("volume_percent", 6)),
            "fade_out_seconds": int(body.get("fade_out_seconds", 3)),
        }
    except (TypeError, ValueError):
        raise HTTPException(400, "Informe valores numéricos válidos")
    if not 0 <= values["pre_roll_seconds"] <= 15:
        raise HTTPException(400, "A antecedência de entrada deve estar entre 0 e 15 segundos")
    if not 0 <= values["volume_percent"] <= 100:
        raise HTTPException(400, "O volume do fundo deve estar entre 0 e 100 por cento")
    if not 0 <= values["fade_out_seconds"] <= 15:
        raise HTTPException(400, "A antecedência de saída deve estar entre 0 e 15 segundos")

    await db.radio_background_mix_settings.update_one(
        {"business_id": business_id},
        {"$set": {
            "business_id": business_id,
            **values,
            "updated_at": now_iso(),
            "updated_by": user["id"],
        }, "$setOnInsert": {"created_at": now_iso()}},
        upsert=True,
    )
    return await get_radio_background_mix_settings(business_id)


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

def preview_next_ad(state, ads):
    """Inspeciona o próximo anúncio sem consumir ou alterar a fila persistida."""
    return select_next_ad(dict(state or {}), ads)


def select_music_track(queue, tracks_by_id, recent_ids, genres=None, allow_recent_fallback=False):
    """Select a non-recent track, with a continuous-station fallback when needed."""
    track = take_next_eligible_track(queue, tracks_by_id, recent_ids, genres)
    if track:
        return track
    if allow_recent_fallback and queue:
        # Keep the station on air if every active song is inside the no-repeat window.
        return tracks_by_id[queue.pop(0)]
    return None


async def next_track(state, rules, dt, business_id, allow_recent_fallback=False):
    # A origem musical é isolada por estabelecimento. O modo VPS mantém
    # integralmente a playlist global legada; Drive usa apenas faixas locais
    # sincronizadas e vinculadas ao próprio cliente.
    source = await db.radio_music_sources.find_one({"business_id": business_id}, P) or {}
    use_drive = source.get("source") == "drive"
    if use_drive:
        items = list(dict.fromkeys(source.get("track_ids") or []))
        playlist_id = f"drive:{business_id}:{source.get('last_sync_at') or 'unsynced'}"
    else:
        pl = await db.playlists.find_one({"active": True}, P)
        if not pl or not pl.get("items"):
            return None, state
        items = pl["items"]
        playlist_id = pl["id"]

    if not items:
        return None, state

    if state.get("playlist_id") != playlist_id:
        state["playlist_id"], state["pos"] = playlist_id, 0
        state["music_queue"] = []

    n = len(items)
    if not n:
        return None, state

    genres = []
    for dp in rules.get("dayparts") or []:
        if int(dp.get("start_hour", 0)) <= dt.hour < int(dp.get("end_hour", 24)) and dp.get("genres"):
            genres = dp["genres"]
            break

    track_query = {"id": {"$in": items}, "status": "ativa"}
    if use_drive:
        track_query.update({"business_id": business_id, "source": "google_drive"})
    tracks = {
        t["id"]: t
        for t in await db.tracks.find(track_query, P).to_list(50000)
    }

    # Se o Drive ainda não foi sincronizado ou não possui faixas válidas,
    # mantém a rádio no ar usando a playlist VPS existente como contingência.
    if use_drive and not tracks:
        fallback = await db.playlists.find_one({"active": True}, P)
        fallback_items = (fallback or {}).get("items") or []
        if fallback_items:
            use_drive = False
            items = fallback_items
            tracks = {
                t["id"]: t
                for t in await db.tracks.find(
                    {"id": {"$in": items}, "status": "ativa"}, P
                ).to_list(50000)
            }
            state["music_queue"] = []
            state["playlist_id"] = f"vps-fallback:{fallback.get('id')}"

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

    track = select_music_track(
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


DEFAULT_RADIO_JINGLE_INTERVAL_SONGS = 3


def normalize_radio_jingle_interval(value, default=DEFAULT_RADIO_JINGLE_INTERVAL_SONGS):
    try:
        interval = int(value)
    except (TypeError, ValueError):
        interval = int(default)
    return max(1, min(50, interval))


async def get_radio_jingle_settings(business_id):
    settings = await db.radio_jingle_settings.find_one(
        {"business_id": business_id}, P
    ) or {}
    return {
        "business_id": business_id,
        "enabled": bool(settings.get("enabled", False)),
        "interval_songs": normalize_radio_jingle_interval(
            settings.get("interval_songs", DEFAULT_RADIO_JINGLE_INTERVAL_SONGS)
        ),
    }


async def get_active_radio_jingles(business_id):
    settings = await get_radio_jingle_settings(business_id)
    rows = await db.radio_jingles.find(
        {"business_id": business_id, "status": "ativa"}, P
    ).to_list(500)
    for row in rows:
        row["interval_songs"] = normalize_radio_jingle_interval(
            row.get("interval_songs"), settings["interval_songs"]
        )
    return rows


async def radio_jingles_enabled(business_id):
    settings = await get_radio_jingle_settings(business_id)
    return settings["enabled"]


def radio_jingle_is_due(songs_since, jingle):
    """Cada vinheta fica elegível conforme seu próprio intervalo de músicas."""
    return int(songs_since or 0) >= normalize_radio_jingle_interval(
        jingle.get("interval_songs", DEFAULT_RADIO_JINGLE_INTERVAL_SONGS)
    )


def due_radio_jingles(state, active_jingles):
    counters = state.get("jingle_song_counters") or {}
    return [
        jingle for jingle in active_jingles
        if radio_jingle_is_due(counters.get(jingle.get("id"), 0), jingle)
    ]


def increment_radio_jingle_counters(state, active_jingles):
    counters = dict(state.get("jingle_song_counters") or {})
    active_ids = {jingle.get("id") for jingle in active_jingles if jingle.get("id")}
    counters = {key: value for key, value in counters.items() if key in active_ids}
    for jingle_id in active_ids:
        counters[jingle_id] = int(counters.get(jingle_id, 0) or 0) + 1
    state["jingle_song_counters"] = counters
    return counters


def should_insert_radio_jingle(songs_since_jingle, interval_songs, enabled, has_active_jingle):
    """Compatibilidade com estados e testes antigos; a transmissão usa contadores individuais."""
    return bool(
        enabled
        and has_active_jingle
        and int(songs_since_jingle or 0) >= normalize_radio_jingle_interval(interval_songs)
    )


def should_play_ad_after_jingle(previous_item_type, pending_ad):
    """Mantém o anúncio do intervalo pendente para tocar logo após a vinheta."""
    return previous_item_type == "jingle" and bool(pending_ad)


async def radio_break_due(business_id, state, rules, dt):
    """Pré-consulta se a próxima peça após a música será vinheta ou anúncio."""
    if (state.get("current") or {}).get("type") != "music":
        return False

    settings = await get_radio_jingle_settings(business_id)
    active_jingles = await get_active_radio_jingles(business_id)
    if settings["enabled"] and due_radio_jingles(state, active_jingles):
        return True

    settings = radio_ad_interval_settings(rules)
    ads_due = int(state.get("songs_since_break", 0) or 0) + 1 >= settings["music_per_interval"]
    if not ads_due or rules.get("ads_paused"):
        return False
    return bool(await eligible_ads(business_id, dt))


async def preview_next_radio_jingle(state, business_id):
    rows = await get_active_radio_jingles(business_id)
    return choose_background_track(
        due_radio_jingles(state, rows), state.get("last_jingle_id")
    )


async def next_radio_jingle(state, business_id):
    selected = await preview_next_radio_jingle(state, business_id)
    if not selected:
        return None

    state["last_jingle_id"] = selected["id"]
    counters = dict(state.get("jingle_song_counters") or {})
    counters[selected["id"]] = 0
    state["jingle_song_counters"] = counters
    await db.radio_jingles.update_one(
        {"id": selected["id"], "business_id": business_id},
        {"$inc": {"play_count": 1}, "$set": {"last_played_at": now_iso()}},
    )
    return {
        "id": selected["id"],
        "title": selected.get("title") or "Vinheta",
        "artist": selected.get("artist") or "Vinheta da rádio",
        "duration": selected.get("duration", 0),
        "media_url": media_url(selected.get("file_id")),
    }


async def advance(business_id, allow_recent_fallback=False, previous_item=None):
    dt = local_now()
    rules = await get_rules(business_id)
    interval = radio_ad_interval_settings(rules)
    music_target = interval["music_per_interval"]
    ads_target = interval["ads_per_interval"]
    state = await db.radio_states.find_one({"business_id": business_id}, P) or \
        {"business_id": business_id, "pos": 0, "songs_since_break": 0, "songs_since_jingle": 0,
         "ads_remaining_in_break": 0, "ad_queue": [], "recent_tracks": []}
    state.pop("_wait_for_tracks_3h", None)

    if state.get("sequence_version") != "music_ad_interval_v3":
        # Migração segura: começa um novo ciclo sem herdar a contagem antiga
        # que podia disparar anúncios a cada música.
        state["songs_since_break"] = 0
        state["ads_remaining_in_break"] = 0
        state["pending_ad_after_jingle"] = False
        state["sequence_version"] = "music_ad_interval_v3"

    item = None
    previous_item = previous_item if previous_item is not None else (state.get("current") or {})
    previous_type = previous_item.get("type")

    if previous_type == "music":
        # Só músicas concluídas entram na contagem do relógio e do intervalo comercial.
        counted_music_id = previous_item.get("history_id") or previous_item.get("id")
        if state.get("radio_clock_last_counted_music") != counted_music_id:
            state["songs_since_break"] = int(state.get("songs_since_break", 0) or 0) + 1
            state["radio_clock_songs_count"] = int(state.get("radio_clock_songs_count", 0) or 0) + 1
            state["radio_clock_last_counted_music"] = counted_music_id
        state["pending_ad_after_jingle"] = False
        ads = [] if rules.get("ads_paused") else await eligible_ads(business_id, dt)
        break_due = state["songs_since_break"] >= music_target and bool(ads)
        if break_due:
            state["ads_remaining_in_break"] = min(ads_target, len(ads))
        clock_settings = await get_radio_clock_config(business_id)
        clock_due = should_insert_clock_before_break(
            state["radio_clock_songs_count"], clock_settings["interval_songs"],
            clock_settings["enabled"], break_due, clock_settings["voice"].startswith("profile:"),
        )
        if clock_due and not state.get("pending_radio_clock_break"):
            state["radio_clock_songs_count"] = 0
            state["pending_radio_clock_break"] = True
            item = ("radio_clock", {
                "id": f"radio-clock-{business_id}-{dt.strftime('%Y%m%d%H%M%S')}",
                "title": "Hora certa", "artist": "Relógio Falado", "duration": 0,
            })
        else:
            # Se a locução já foi enfileirada, esta passagem seleciona o bloco
            # comercial que virá imediatamente depois dela.
            if state.get("pending_radio_clock_break"):
                state["pending_radio_clock_break"] = False
            jingle_settings = await get_radio_jingle_settings(business_id)
            active_jingles = await get_active_radio_jingles(business_id)
            if jingle_settings["enabled"] and due_radio_jingles(state, active_jingles):
                jingle = await next_radio_jingle(state, business_id)
                if jingle:
                    item = ("jingle", jingle)
                    state["pending_ad_after_jingle"] = bool(break_due)
            if not item and break_due:
                ad = select_next_ad(state, ads)
                if ad:
                    item = ("ad", ad)
                    state["ads_remaining_in_break"] = max(0, int(state.get("ads_remaining_in_break", 1)) - 1)
                    if state["ads_remaining_in_break"] == 0:
                        state["songs_since_break"] = 0

    elif previous_type == "radio_clock" and state.get("pending_radio_clock_break"):
        state["pending_radio_clock_break"] = False
        jingle_settings = await get_radio_jingle_settings(business_id)
        active_jingles = await get_active_radio_jingles(business_id)
        if jingle_settings["enabled"] and due_radio_jingles(state, active_jingles):
            jingle = await next_radio_jingle(state, business_id)
            if jingle:
                item = ("jingle", jingle)
                state["pending_ad_after_jingle"] = True
        if not item and not rules.get("ads_paused"):
            ads = await eligible_ads(business_id, dt)
            ad = select_next_ad(state, ads) if ads else None
            if ad:
                item = ("ad", ad)
                state["ads_remaining_in_break"] = max(0, int(state.get("ads_remaining_in_break", 1)) - 1)
                if state["ads_remaining_in_break"] == 0:
                    state["songs_since_break"] = 0

    # Se uma vinheta coincidiu com o intervalo comercial, o primeiro anúncio
    # entra imediatamente depois dela.
    elif should_play_ad_after_jingle(
        previous_type, state.get("pending_ad_after_jingle", False)
    ):
        state["pending_ad_after_jingle"] = False
        if not rules.get("ads_paused"):
            ads = await eligible_ads(business_id, dt)
            ad = select_next_ad(state, ads) if ads else None
            if ad:
                item = ("ad", ad)
                state["ads_remaining_in_break"] = max(0, int(state.get("ads_remaining_in_break", 1)) - 1)
                if state["ads_remaining_in_break"] == 0:
                    state["songs_since_break"] = 0
            else:
                state["ads_remaining_in_break"] = 0
                state["songs_since_break"] = 0

    # Continua a quantidade de anúncios configurada, sem exigir outra música.
    elif previous_type == "ad" and int(state.get("ads_remaining_in_break", 0) or 0) > 0:
        ads = [] if rules.get("ads_paused") else await eligible_ads(business_id, dt)
        ad = select_next_ad(state, ads) if ads else None
        if ad:
            item = ("ad", ad)
            state["ads_remaining_in_break"] = max(0, int(state.get("ads_remaining_in_break", 0)) - 1)
            if state["ads_remaining_in_break"] == 0:
                state["songs_since_break"] = 0
        else:
            # Se não houver anúncios elegíveis suficientes, encerra o intervalo
            # sem repetir ou veicular peças pausadas/vencidas.
            state["ads_remaining_in_break"] = 0
            state["songs_since_break"] = 0

    if not item:
        track, state = await next_track(
            state, rules, dt, business_id,
            allow_recent_fallback=allow_recent_fallback,
        )
        if track:
            item = ("music", track)
            active_jingles = await get_active_radio_jingles(business_id)
            increment_radio_jingle_counters(state, active_jingles)
            state["recent_tracks"] = ([track["id"]] + state.get("recent_tracks", []))[:20]

    if not item:
        state["current"] = None
        await db.radio_states.replace_one({"business_id": business_id}, state, upsert=True)
        return None

    kind, doc = item
    if kind == "radio_clock":
        out = {
            "type": "radio_clock", "id": doc["id"], "title": doc["title"],
            "artist": doc["artist"], "duration": 0, "media_url": None, "cover_url": None,
        }
    elif kind == "jingle":
        out = {
            "type": "jingle",
            "id": doc["id"],
            "title": doc.get("title") or "Vinheta",
            "artist": doc.get("artist") or "Vinheta da rádio",
            "duration": doc.get("duration", 0),
            "media_url": doc["media_url"],
            "cover_url": None,
        }
    elif kind == "ad":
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
    """Consulta se a próxima peça após a música será uma vinheta ou anúncio."""
    bid = await resolve_business(user, business_id)
    dt = local_now()
    rules = await get_rules(bid)
    state = await db.radio_states.find_one({"business_id": bid}, P) or {}
    return {"due": await radio_break_due(bid, state, rules, dt)}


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




# ---------------- separate radio jingle library ----------------
class RadioJingleStatusPatch(BaseModel):
    status: str | None = None
    business_id: str | None = None
    interval_songs: int | None = Field(default=None, ge=1, le=50)


class RadioJingleSettingsPatch(BaseModel):
    business_id: str
    enabled: bool
    interval_songs: int = Field(default=3, ge=1, le=50)


@router.get("/admin/radio/jingles")
async def list_radio_jingles(user=Depends(require_roles(*STAFF))):
    jingles = await db.radio_jingles.find(
        {"status": {"$ne": "excluida"}}, P
    ).sort("created_at", -1).to_list(1000)
    legacy_settings = await db.radio_jingle_settings.find({}).to_list(1000)
    fallback_by_business = {
        row.get("business_id"): normalize_radio_jingle_interval(row.get("interval_songs"))
        for row in legacy_settings
    }
    for jingle in jingles:
        jingle["interval_songs"] = normalize_radio_jingle_interval(
            jingle.get("interval_songs"),
            fallback_by_business.get(jingle.get("business_id"), DEFAULT_RADIO_JINGLE_INTERVAL_SONGS),
        )
    return {"jingles": jingles}


@router.get("/admin/radio/jingles/settings")
async def get_admin_radio_jingle_settings(business_id: str, user=Depends(require_roles(*STAFF))):
    business = await db.businesses.find_one({"id": business_id}, P)
    if not business:
        raise HTTPException(404, "Cliente não encontrado.")
    return await get_radio_jingle_settings(business_id)


@router.put("/admin/radio/jingles/settings")
async def update_radio_jingle_settings(body: RadioJingleSettingsPatch, user=Depends(require_roles(*STAFF))):
    business = await db.businesses.find_one({"id": body.business_id}, P)
    if not business:
        raise HTTPException(404, "Cliente não encontrado.")
    interval_songs = normalize_radio_jingle_interval(body.interval_songs)
    settings = {
        "business_id": body.business_id,
        "enabled": body.enabled,
        "interval_songs": interval_songs,
        "updated_at": now_iso(),
        "updated_by": user["id"],
    }
    await db.radio_jingle_settings.update_one(
        {"business_id": body.business_id},
        {"$set": settings},
        upsert=True,
    )
    await audit(user, "radio_jingles_settings_update", "radio_jingle_settings", body.business_id,
                {"enabled": body.enabled, "interval_songs": interval_songs})
    return {"business_id": body.business_id, "enabled": body.enabled, "interval_songs": interval_songs}


@router.post("/admin/radio/jingles/upload")
async def upload_radio_jingles(
    business_id: str = Form(...),
    files: list[UploadFile] = File(...),
    user=Depends(require_roles(*STAFF)),
):
    business_id = business_id.strip()
    business = await db.businesses.find_one({"id": business_id}, P)
    if not business:
        raise HTTPException(400, "Selecione um cliente válido para as vinhetas.")
    if not files:
        raise HTTPException(400, "Selecione pelo menos um arquivo MP3.")

    results = []
    async with radio_jingle_upload_lock:
        for uploaded in files[:100]:
            filename = Path(uploaded.filename or "vinheta.mp3").name
            try:
                if not filename.lower().endswith(".mp3"):
                    results.append({"file": filename, "status": "rejected",
                                    "reason": "Formato não permitido (somente MP3)."})
                    continue

                data = await uploaded.read(MAX_RADIO_JINGLE_FILE_BYTES + 1)
                if not data:
                    results.append({"file": filename, "status": "rejected",
                                    "reason": "Arquivo vazio."})
                    continue
                if len(data) > MAX_RADIO_JINGLE_FILE_BYTES:
                    results.append({"file": filename, "status": "rejected",
                                    "reason": "Arquivo maior que 30 MB."})
                    continue

                try:
                    audio = MP3(io.BytesIO(data))
                    duration = round(float(audio.info.length), 2)
                    if duration < 1 or duration > MAX_RADIO_JINGLE_DURATION_SECONDS:
                        raise ValueError("A vinheta deve ter entre 1 e 300 segundos (5 minutos).")
                except Exception as exc:
                    results.append({"file": filename, "status": "rejected",
                                    "reason": str(exc) if isinstance(exc, ValueError)
                                    else "Arquivo MP3 inválido ou corrompido."})
                    continue

                sha1 = hashlib.sha1(data).hexdigest()
                duplicate = await db.radio_jingles.find_one(
                    {"sha1": sha1, "business_id": business_id, "status": {"$ne": "excluida"}}, P
                )
                if duplicate:
                    results.append({"file": filename, "status": "duplicate",
                                    "jingle_id": duplicate["id"], "reason": "Vinheta já cadastrada para este cliente."})
                    continue

                title = Path(filename).stem[:200]
                stored = await store_file(
                    "radio_jingle", data, "audio/mpeg", "mp3",
                    filename, business_id, user["id"],
                )
                jingle = {
                    "id": new_id(), "title": title, "duration": duration,
                    "business_id": business_id, "business_name": business.get("name", ""),
                    "file_id": stored["id"], "sha1": sha1,
                    "source_filename": filename, "status": "ativa", "play_count": 0,
                    "interval_songs": DEFAULT_RADIO_JINGLE_INTERVAL_SONGS,
                    "created_by": user["id"], "created_at": now_iso(),
                }
                await db.radio_jingles.insert_one(dict(jingle))
                results.append({"file": filename, "status": "accepted",
                                "jingle_id": jingle["id"], "duration": duration, "reason": ""})
            except Exception as exc:
                await log_error("radio_jingle_upload", f"{filename}: {exc}")
                results.append({"file": filename, "status": "rejected",
                                "reason": "Falha ao processar o arquivo."})
            finally:
                await uploaded.close()

        for uploaded in files[100:]:
            results.append({"file": Path(uploaded.filename or "arquivo").name,
                            "status": "rejected", "reason": "Limite de 100 arquivos por envio."})
            await uploaded.close()

    accepted = sum(result["status"] == "accepted" for result in results)
    duplicates = [result for result in results if result["status"] == "duplicate"]
    rejected = [result for result in results if result["status"] == "rejected"]
    await audit(user, "radio_jingle_upload", "radio_jingles", None, {
        "business_id": business_id, "accepted": accepted,
        "duplicates": len(duplicates), "rejected": len(rejected),
    })
    return {"accepted": accepted, "duplicates": duplicates, "rejected": rejected,
            "results": results}


@router.patch("/admin/radio/jingles/{jingle_id}")
async def patch_radio_jingle(jingle_id: str, body: RadioJingleStatusPatch, user=Depends(require_roles(*STAFF))):
    if body.status is None and body.business_id is None and body.interval_songs is None:
        raise HTTPException(400, "Informe o status, o cliente ou o intervalo da vinheta.")
    if body.status is not None and body.status not in ("ativa", "pausada", "excluida"):
        raise HTTPException(400, "Status inválido.")

    jingle = await db.radio_jingles.find_one({"id": jingle_id}, P)
    if not jingle:
        raise HTTPException(404, "Vinheta não encontrada.")

    updates = {"updated_at": now_iso()}
    if body.status is not None:
        updates["status"] = body.status
    if body.interval_songs is not None:
        updates["interval_songs"] = normalize_radio_jingle_interval(body.interval_songs)
    if body.business_id is not None:
        business = await db.businesses.find_one({"id": body.business_id}, P)
        if not business:
            raise HTTPException(404, "Cliente não encontrado.")
        updates["business_id"] = body.business_id
        updates["business_name"] = business.get("name", "")
        if jingle.get("file_id"):
            await db.files.update_one(
                {"id": jingle["file_id"]},
                {"$set": {"business_id": body.business_id}},
            )

    await db.radio_jingles.update_one({"id": jingle_id}, {"$set": updates})
    await audit(user, "radio_jingle_update", "radio_jingles", jingle_id, updates)
    return await db.radio_jingles.find_one({"id": jingle_id}, P)


# ---------------- one live timeline per public station ----------------
PUBLIC_STREAM_CHUNK_SECONDS = 0.25
PUBLIC_STREAM_QUEUE_CHUNKS = 64
PUBLIC_RADIO_BROADCASTERS = {}
RADIO_BROADCASTERS = PUBLIC_RADIO_BROADCASTERS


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


PUBLIC_AD_VOICE_GAIN = 1.05
PUBLIC_AD_BACKGROUND_GAIN = 0.06


def public_ad_mix_filter(
    pre_roll_seconds=3,
    volume_percent=6,
    fade_out_seconds=3,
    voice_duration=30,
):
    """Build the single shared ad timeline: bed pre-roll, delayed voice and bed fade-out."""
    pre_roll = max(0.0, float(pre_roll_seconds or 0))
    voice_length = max(0.0, float(voice_duration or 0))
    fade_out = min(max(0.0, float(fade_out_seconds or 0)), voice_length)
    gain = max(0.0, min(100.0, float(volume_percent))) / 100.0
    delay_ms = int(round(pre_roll * 1000))

    voice_chain = (
        "aresample=44100,aformat=channel_layouts=stereo,"
        f"loudnorm=I=-16:TP=-1.5:LRA=11,volume={PUBLIC_AD_VOICE_GAIN:.3f}"
    )
    if delay_ms:
        voice_chain += f",adelay={delay_ms}|{delay_ms}"

    bed_chain = (
        "aresample=44100,aformat=channel_layouts=stereo,"
        f"volume={gain:.3f}"
    )
    if pre_roll > 0:
        bed_chain += f",afade=t=in:st=0:d={pre_roll:.3f}"
    if fade_out > 0:
        fade_start = pre_roll + max(0.0, voice_length - fade_out)
        bed_chain += f",afade=t=out:st={fade_start:.3f}:d={fade_out:.3f}"

    return (
        f"[0:a:0]{voice_chain}[voice];"
        f"[1:a:0]{bed_chain}[bed];"
        "[voice][bed]amix=inputs=2:duration=longest:dropout_transition=0:normalize=0[mix]"
    )


def apply_radio_ad_preroll(item, pre_roll_seconds):
    """Extend the station item duration only when a mixed ad really has a pre-roll."""
    if not isinstance(item, dict) or item.get("type") != "ad":
        return 0
    if item.get("_background_pre_roll_applied"):
        return 0
    try:
        seconds = max(0, int(pre_roll_seconds or 0))
        duration = max(0.0, float(item.get("duration") or 0))
    except (TypeError, ValueError):
        return 0
    if seconds <= 0:
        return 0
    item["duration"] = duration + seconds
    item["_background_pre_roll_applied"] = True
    return seconds


def mix_public_ad_background(
    voice_data: bytes,
    background_data: bytes,
    *,
    pre_roll_seconds=3,
    volume_percent=6,
    fade_out_seconds=3,
) -> tuple[bytes, bool]:
    """Create one MP3 containing the bed pre-roll and the full delayed voice."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg or not voice_data or not background_data or int(volume_percent) <= 0:
        return voice_data, False
    try:
        voice_duration = float(MP3(io.BytesIO(voice_data)).info.length)
    except Exception:
        return voice_data, False
    if voice_duration <= 0:
        return voice_data, False

    pre_roll = max(0, min(15, int(pre_roll_seconds)))
    fade_out = max(0, min(15, int(fade_out_seconds)))
    total_duration = pre_roll + voice_duration

    with tempfile.TemporaryDirectory(prefix="markimagem-live-ad-") as temp_dir:
        root = Path(temp_dir)
        voice_path = root / "voice.mp3"
        background_path = root / "background.mp3"
        output_path = root / "mixed.mp3"
        voice_path.write_bytes(voice_data)
        background_path.write_bytes(background_data)
        command = [
            ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(voice_path),
            "-stream_loop", "-1", "-i", str(background_path),
            "-filter_complex", public_ad_mix_filter(
                pre_roll, volume_percent, fade_out, voice_duration
            ),
            "-map", "[mix]", "-t", f"{total_duration:.3f}",
            "-vn", "-ac", "2", "-ar", "44100",
            "-c:a", "libmp3lame", "-b:a", "128k",
            "-map_metadata", "-1", "-id3v2_version", "0", "-write_xing", "0",
            "-f", "mp3", str(output_path),
        ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            if result.returncode == 0 and output_path.is_file():
                mixed = output_path.read_bytes()
                if mixed:
                    return mixed, True
        except (OSError, subprocess.SubprocessError):
            pass
    return voice_data, False


MUSIC_FADE_START_OFFSET_SECONDS = 2.0
MUSIC_FADE_DURATION_SECONDS = 1.0
PUBLIC_RADIO_PREFETCH_TIMEOUT_SECONDS = 8.0


def music_fade_filter(duration_seconds):
    """Fade for one second from T-2s, ending one second before the source duration."""
    try:
        duration = float(duration_seconds)
    except (TypeError, ValueError):
        return None
    if duration <= 0:
        return None
    fade_start = max(0.0, duration - MUSIC_FADE_START_OFFSET_SECONDS)
    fade_duration = min(MUSIC_FADE_DURATION_SECONDS, duration - fade_start)
    if fade_duration <= 0:
        return None
    return f"afade=t=out:st={fade_start:.3f}:d={fade_duration:.3f}"


def music_playback_duration(duration_seconds):
    """Stop immediately when the final fade completes; do not send the silent source tail."""
    try:
        duration = float(duration_seconds)
    except (TypeError, ValueError):
        return None
    if duration <= 0:
        return None
    fade_start = max(0.0, duration - MUSIC_FADE_START_OFFSET_SECONDS)
    fade_duration = min(MUSIC_FADE_DURATION_SECONDS, duration - fade_start)
    if fade_duration <= 0:
        return None
    return fade_start + fade_duration


def apply_music_fade_out(audio_data: bytes, duration_seconds) -> bytes:
    """Apply a one-second fade from T-2s and trim the remaining source tail."""
    audio_filter = music_fade_filter(duration_seconds)
    playback_duration = music_playback_duration(duration_seconds)
    ffmpeg = shutil.which("ffmpeg")
    if not audio_filter or not playback_duration or not ffmpeg or not audio_data:
        return audio_data

    with tempfile.TemporaryDirectory(prefix="markimagem-music-fade-") as temp_dir:
        root = Path(temp_dir)
        input_path = root / "music.mp3"
        output_path = root / "music-faded.mp3"
        input_path.write_bytes(audio_data)
        command = [
            ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
            "-i", str(input_path),
            "-af", audio_filter,
            "-t", f"{playback_duration:.3f}",
            "-vn", "-ac", "2", "-ar", "44100",
            "-c:a", "libmp3lame", "-b:a", "128k",
            "-map_metadata", "-1", "-id3v2_version", "0", "-write_xing", "0",
            "-f", "mp3", str(output_path),
        ]
        try:
            result = subprocess.run(
                command, capture_output=True, text=True, timeout=45, check=False
            )
            if result.returncode == 0 and output_path.is_file():
                faded = output_path.read_bytes()
                if faded:
                    return faded
        except (OSError, subprocess.SubprocessError):
            pass
    return audio_data


MUSIC_PLAYS_PER_ACTIVE_CLIENT = 40


def music_retirement_threshold(active_clients):
    try:
        return max(0, int(active_clients)) * MUSIC_PLAYS_PER_ACTIVE_CLIENT
    except (TypeError, ValueError):
        return 0


async def count_active_radio_clients():
    """Count businesses with radio enabled and subscription access currently valid."""
    active_businesses = await db.businesses.find(
        {"status": "ativo"}, {"_id": 0, "id": 1}
    ).to_list(10000)
    total = 0
    for business in active_businesses:
        allowed, _subscription, _reason = await subscription_access(business["id"])
        if allowed:
            total += 1
    return total


async def complete_music_playback(item, business_id):
    """Record one completed station playback and retire the shared track at its global limit."""
    if item.get("type") != "music" or not item.get("history_id"):
        return {"counted": False, "reason": "not_music_or_missing_history"}

    history_result = await db.playback_history.update_one(
        {"id": item["history_id"], "completed_at": {"$exists": False}},
        {"$set": {"completed_at": now_iso(), "completed": True}},
    )
    if not history_result.modified_count:
        return {"counted": False, "reason": "already_completed"}

    track_id = item.get("id")
    await db.tracks.update_one(
        {"id": track_id, "status": "ativa"},
        {"$inc": {"play_count": 1, "global_completed_play_count": 1},
         "$set": {"last_played_at": now_iso()}},
    )
    track = await db.tracks.find_one({"id": track_id, "status": "ativa"}, {"_id": 0})
    if not track:
        return {"counted": True, "retired": False, "reason": "track_no_longer_active"}

    active_clients = await count_active_radio_clients()
    threshold = music_retirement_threshold(active_clients)
    play_count = int(track.get("global_completed_play_count") or 0)
    if threshold <= 0 or play_count < threshold:
        return {"counted": True, "retired": False, "play_count": play_count,
                "threshold": threshold, "active_clients": active_clients}

    file_id = track.get("file_id")
    cover_file_id = track.get("cover_file_id")
    retired = await db.tracks.update_one(
        {"id": track_id, "status": "ativa", "global_completed_play_count": {"$gte": threshold}},
        {"$set": {"status": "excluida", "deleted_at": now_iso(),
                  "retirement_reason": "global_play_limit", "retired_at_play_count": play_count,
                  "retirement_active_clients": active_clients, "retirement_threshold": threshold},
         "$unset": {"file_id": "", "cover_file_id": ""}},
    )
    if not retired.modified_count:
        return {"counted": True, "retired": False, "reason": "retirement_already_processed"}

    await db.playlists.update_many({}, {"$pull": {"items": track_id}})
    await db.music_packages.update_many({}, {"$pull": {"track_ids": track_id}})
    await db.radio_states.update_many({}, {"$pull": {"music_queue": track_id}})

    deleted_audio = None
    deleted_cover = None
    if file_id:
        deleted_audio = await delete_file_if_unreferenced(file_id, allowed_kinds=("music",))
    if cover_file_id:
        deleted_cover = await delete_file_if_unreferenced(cover_file_id, allowed_kinds=("cover",))

    return {"counted": True, "retired": True, "play_count": play_count,
            "threshold": threshold, "active_clients": active_clients,
            "audio_file": deleted_audio, "cover_file": deleted_cover}


async def ensure_radio_broadcast_access(business_id):
    business = await db.businesses.find_one({"id": business_id}, P)
    if not business or business.get("status") != "ativo":
        raise HTTPException(404, "Rádio não encontrada ou inativa")
    allowed, _subscription, reason = await subscription_access(business_id)
    if not allowed:
        raise HTTPException(402, reason or "Rádio temporariamente indisponível")
    return business


class PublicRadioBroadcaster:
    """One server-side playlist cursor and one audio timeline shared by every listener."""

    def __init__(self, token: str | None, business_id: str):
        # token is retained for constructor compatibility; stream ownership is per business.
        self.token = None
        self.business_id = business_id
        self.subscribers = set()
        # Somente conexões do player público entram na audiência pública.
        # Metadados geográficos são aproximados e nunca guardam IP do ouvinte.
        self.public_listener_metadata = {}
        self.task = None
        self.lock = asyncio.Lock()
        self.stopped = False
        self.prefetch_task = None
        self.prefetched_sequence = None
        self.maintenance_tasks = set()

    async def _complete_music_in_background(self, item):
        try:
            await complete_music_playback(item, self.business_id)
        except Exception as exc:
            await log_error(
                "public_radio_music_completion",
                f"{self.business_id}: {exc}",
                business_id=self.business_id,
            )

    def _schedule_music_completion(self, item):
        task = asyncio.create_task(self._complete_music_in_background(item))
        self.maintenance_tasks.add(task)
        task.add_done_callback(self.maintenance_tasks.discard)

    async def subscribe(self, public_listener=None):
        queue = asyncio.Queue(maxsize=PUBLIC_STREAM_QUEUE_CHUNKS)
        async with self.lock:
            self.subscribers.add(queue)
            if public_listener:
                self.public_listener_metadata[queue] = {
                    "city": public_listener.get("city"),
                    "region": public_listener.get("region"),
                    "country": public_listener.get("country"),
                    "connected_at": now_iso(),
                }
            if self.task is None or self.task.done():
                self.stopped = False
                self.task = asyncio.create_task(self.run())
        return queue

    async def unsubscribe(self, queue):
        async with self.lock:
            self.subscribers.discard(queue)
            self.public_listener_metadata.pop(queue, None)

    def public_audience_snapshot(self):
        return {
            "listeners": len(self.public_listener_metadata),
            "locations": list(self.public_listener_metadata.values()),
        }

    def broadcast(self, chunk):
        for queue in tuple(self.subscribers):
            try:
                queue.put_nowait(chunk)
            except asyncio.QueueFull:
                # A slow client must not delay the station for everyone else.
                self.subscribers.discard(queue)
                self.public_listener_metadata.pop(queue, None)
                while not queue.empty():
                    try:
                        queue.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                try:
                    queue.put_nowait(None)
                except asyncio.QueueFull:
                    pass

    async def prefetch_next_ad_audio(self):
        """Prepara a próxima vinheta ou anúncio do cliente durante a música atual."""
        try:
            state = await db.radio_states.find_one({"business_id": self.business_id}, P) or {}
            mix_settings = await get_radio_background_mix_settings(self.business_id)
            if (state.get("current") or {}).get("type") != "music":
                return None

            settings = await get_radio_jingle_settings(self.business_id)
            active_jingles = await get_active_radio_jingles(self.business_id)
            jingle_due = settings["enabled"] and bool(due_radio_jingles(state, active_jingles))

            prepared = {
                "ad_id": None,
                "background_id": None,
                "audio_data": None,
                "audio_normalized": False,
                "pre_roll_seconds": 0,
                "jingle_id": None,
                "jingle_audio_data": None,
                "clock_pcm": None,
                "clock_target_minute": None,
            }

            # A locução do relógio é preparada enquanto a música ainda está no ar.
            # Assim, a chamada ao TTS não cria uma pausa entre a música e o intervalo.
            rules = await get_rules(self.business_id)
            clock_settings = await get_radio_clock_config(self.business_id)
            interval = radio_ad_interval_settings(rules)
            ads = [] if rules.get("ads_paused") else await eligible_ads(self.business_id, local_now())
            ads_due = (
                int(state.get("songs_since_break", 0) or 0) + 1 >= interval["music_per_interval"]
                and bool(ads)
            )
            clock_due = (
                clock_settings["enabled"]
                and clock_settings["voice"].startswith("profile:")
                and int(state.get("radio_clock_songs_count", 0) or 0) + 1 >= clock_settings["interval_songs"]
                and ads_due
            )
            if clock_due:
                current = state.get("current") or {}
                try:
                    duration = max(0.0, float(current.get("duration") or 0))
                    started_at = datetime.fromisoformat(current["started_at"])
                    elapsed = max(0.0, (now() - started_at).total_seconds())
                    remaining = max(0.0, duration - elapsed)
                    estimated_end = local_now() + timedelta(seconds=remaining)
                    prepared["clock_target_minute"] = estimated_end.strftime("%Y%m%d%H%M")
                    prepared["clock_pcm"] = await prepare_radio_clock_pcm(
                        self.business_id, target_at=estimated_end
                    )
                except Exception as exc:
                    await log_error(
                        "radio_clock_prefetch",
                        f"{self.business_id}: {exc}",
                        business_id=self.business_id,
                    )

            if jingle_due:
                selected_jingle = await preview_next_radio_jingle(state, self.business_id)
                if selected_jingle:
                    jingle_doc = await db.files.find_one(
                        {"id": selected_jingle.get("file_id"), "is_deleted": False}, P
                    )
                    if (
                        jingle_doc
                        and jingle_doc.get("kind") == "radio_jingle"
                        and jingle_doc.get("business_id") == self.business_id
                        and await public_file_is_playable(jingle_doc, self.business_id)
                    ):
                        jingle_data, _jingle_type = await read_file(jingle_doc)
                        prepared["jingle_id"] = selected_jingle["id"]
                        prepared["jingle_audio_data"] = jingle_data

            if rules.get("ads_paused"):
                return prepared if prepared["jingle_id"] or prepared["clock_pcm"] else None

            ad = preview_next_ad(state, ads)
            if not ad:
                return prepared if prepared["jingle_id"] or prepared["clock_pcm"] else None

            prepared["ad_id"] = ad["id"]
            voice_doc = await db.files.find_one(
                {"id": ad.get("audio_file_id"), "is_deleted": False}, P
            )
            if (
                not voice_doc
                or voice_doc.get("kind") not in PUBLIC_MEDIA_KINDS
                or (voice_doc.get("business_id") and voice_doc.get("business_id") != self.business_id)
                or not await public_file_is_playable(voice_doc, self.business_id)
            ):
                return prepared

            voice_data, _content_type = await read_file(voice_doc)
            prepared_audio = voice_data

            if ad.get("background_music_enabled", True):
                rows = await db.radio_background_music.find(
                    {"status": "ativa"}, P
                ).to_list(1000)
                selected_background = choose_background_track(
                    rows, state.get("last_background_music_id")
                )
                if selected_background:
                    prepared["background_id"] = selected_background["id"]
                    background_doc = await db.files.find_one(
                        {"id": selected_background.get("file_id"), "is_deleted": False}, P
                    )
                    if (
                        background_doc
                        and background_doc.get("kind") == "radio_background"
                        and (not background_doc.get("business_id") or background_doc.get("business_id") == self.business_id)
                        and await public_file_is_playable(background_doc, self.business_id)
                    ):
                        background_data, _background_type = await read_file(background_doc)
                        prepared_audio, audio_normalized = await asyncio.to_thread(
                            mix_public_ad_background,
                            voice_data,
                            background_data,
                            pre_roll_seconds=mix_settings["pre_roll_seconds"],
                            volume_percent=mix_settings["volume_percent"],
                            fade_out_seconds=mix_settings["fade_out_seconds"],
                        )
                        prepared["audio_normalized"] = audio_normalized
                        prepared["pre_roll_seconds"] = (
                            mix_settings["pre_roll_seconds"] if audio_normalized else 0
                        )

            prepared["audio_data"] = prepared_audio
            return prepared
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await log_error(
                "public_radio_prefetch",
                f"{self.business_id}: {exc}",
                business_id=self.business_id,
            )
            return None

    async def load_item_audio(self, item):
        if item.get("type") in ("jingle", "ad") and self.prefetch_task is not None:
            # Always replace any older cached sequence with the result prepared
            # for the currently running music item.
            task = self.prefetch_task
            self.prefetch_task = None
            try:
                self.prefetched_sequence = await asyncio.wait_for(
                    task, timeout=PUBLIC_RADIO_PREFETCH_TIMEOUT_SECONDS
                )
            except asyncio.CancelledError:
                raise
            except (asyncio.TimeoutError, Exception):
                # A preparação antecipada nunca pode bloquear a troca da programação.
                # O fluxo abaixo tenta carregar o áudio diretamente como contingência.
                self.prefetched_sequence = None

        prepared = self.prefetched_sequence
        if item.get("type") == "jingle":
            if (
                prepared
                and prepared.get("jingle_id") == item.get("id")
                and prepared.get("jingle_audio_data")
            ):
                # Preserve the prefetched ad audio: it belongs to this same
                # interval and will be consumed immediately after the jingle.
                item["_audio_normalized"] = False
                return prepared["jingle_audio_data"]

        if item.get("type") == "ad":
            expected_background_id = (item.get("background_music") or {}).get("id")
            if (
                prepared
                and prepared.get("ad_id") == item.get("id")
                and prepared.get("background_id") == expected_background_id
                and prepared.get("audio_data")
            ):
                item["_audio_normalized"] = bool(prepared.get("audio_normalized"))
                apply_radio_ad_preroll(item, prepared.get("pre_roll_seconds"))
                self.prefetched_sequence = None
                return prepared["audio_data"]
            self.prefetched_sequence = None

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
                mix_settings = await get_radio_background_mix_settings(self.business_id)
                audio_data, audio_normalized = await asyncio.to_thread(
                    mix_public_ad_background,
                    audio_data,
                    background_data,
                    pre_roll_seconds=mix_settings["pre_roll_seconds"],
                    volume_percent=mix_settings["volume_percent"],
                    fade_out_seconds=mix_settings["fade_out_seconds"],
                )
                item["_audio_normalized"] = audio_normalized
                if audio_normalized:
                    apply_radio_ad_preroll(item, mix_settings["pre_roll_seconds"])
        return audio_data

    async def prepare_next_audio(self, current_item, ready_event=None):
        """Select the next item only after the current piece has finished."""
        try:
            if ready_event is not None:
                await ready_event.wait()
            next_item = await advance(self.business_id, allow_recent_fallback=True, previous_item=current_item)
            if not next_item:
                return None
            if next_item.get("type") == "radio_clock":
                # Recupera a locução já sintetizada durante a música anterior.
                task = self.prefetch_task
                self.prefetch_task = None
                if task is not None:
                    try:
                        self.prefetched_sequence = await asyncio.wait_for(
                            task, timeout=PUBLIC_RADIO_PREFETCH_TIMEOUT_SECONDS
                        )
                    except (asyncio.TimeoutError, Exception):
                        self.prefetched_sequence = None
                prepared_clock = self.prefetched_sequence or {}
                if clock_audio_is_current(
                    prepared_clock.get("clock_pcm"),
                    prepared_clock.get("clock_target_minute"),
                    local_now(),
                ):
                    return next_item, prepared_clock["clock_pcm"]

                # Não sintetizar depois que a música terminar: isso poderia
                # interromper a transmissão. O run() avançará a programação.
                next_item["_clock_prefetch_failed"] = True
                return next_item, None
            next_audio = await self.load_item_audio(next_item)
            next_pcm = await decode_to_pcm(
                next_audio,
                music=next_item.get("type") == "music",
                advertisement=next_item.get("type") == "ad",
                duration_seconds=next_item.get("duration"),
                normalize=not bool(next_item.pop("_audio_normalized", False)),
            )
            if not next_pcm:
                raise RuntimeError("Não foi possível preparar a próxima peça em áudio PCM.")
            return next_item, next_pcm
        finally:
            # Keep the currently audible item as the public status while the next
            # item is selected only after this item's PCM has finished.
            state = await db.radio_states.find_one({"business_id": self.business_id}, P) or {}
            state["current"] = current_item
            state["updated_at"] = now_iso()
            await db.radio_states.replace_one(
                {"business_id": self.business_id}, state, upsert=True
            )

    async def run(self):
        encoder = ContinuousMP3Encoder(self.broadcast)
        try:
            await encoder.start()
            item = await advance(self.business_id, allow_recent_fallback=True)
            pcm_data = None
            while not self.stopped:
                try:
                    await ensure_radio_broadcast_access(self.business_id)
                    if not item:
                        await asyncio.sleep(5)
                        item = await advance(self.business_id, allow_recent_fallback=True)
                        continue

                    if pcm_data is None:
                        if item.get("type") == "radio_clock":
                            if item.pop("_clock_prefetch_failed", False):
                                # Consome o relógio pendente e mantém a sequência
                                # do intervalo comercial sem interromper o áudio.
                                item = await advance(
                                    self.business_id,
                                    allow_recent_fallback=True,
                                    previous_item=item,
                                )
                                pcm_data = None
                                continue

                            # Mantém a preparação normal para relógios iniciados
                            # fora da transição de uma música.
                            try:
                                pcm_data = await prepare_radio_clock_pcm(self.business_id)
                            except Exception as exc:
                                await log_error(
                                    "radio_clock_prepare",
                                    f"{self.business_id}: {exc}",
                                    business_id=self.business_id,
                                )
                                pcm_data = None
                            if not pcm_data:
                                item = await advance(
                                    self.business_id,
                                    allow_recent_fallback=True,
                                    previous_item=item,
                                )
                                continue
                        else:
                            audio_data = await self.load_item_audio(item)
                            pcm_data = await decode_to_pcm(
                                audio_data,
                                music=item.get("type") == "music",
                                advertisement=item.get("type") == "ad",
                                duration_seconds=item.get("duration"),
                                normalize=not bool(item.pop("_audio_normalized", False)),
                            )
                    if not pcm_data:
                        raise RuntimeError("Não foi possível decodificar a peça para áudio PCM.")

                    if item.get("type") == "music":
                        # Prefetch the break and decode the next item before this
                        # item reaches its final PCM frame.
                        self.prefetched_sequence = None
                        if self.prefetch_task is not None and not self.prefetch_task.done():
                            self.prefetch_task.cancel()
                            await asyncio.gather(self.prefetch_task, return_exceptions=True)
                        self.prefetch_task = asyncio.create_task(self.prefetch_next_ad_audio())

                    # Prepare the next item while streaming; hold only the final 1.5s
                    # so its first frames can be blended without interrupting the timeline.
                    next_task = asyncio.create_task(self.prepare_next_audio(item))
                    prepared_holder = {"value": None}
                    frame_index = 0
                    total_frames = (len(pcm_data) + PCM_FRAME_BYTES - 1) // PCM_FRAME_BYTES
                    max_overlap_frames = int(1.5 / 0.02)
                    hold_from = max(0, total_frames - max_overlap_frames)
                    overlap_frames = 0
                    next_frame_index = 0

                    async def blend_transition_frame(frame, _clock):
                        nonlocal frame_index, overlap_frames, next_frame_index
                        current_index = frame_index
                        frame_index += 1
                        if current_index == hold_from:
                            try:
                                prepared_holder["value"] = await next_task
                            except Exception as exc:
                                prepared_holder["error"] = exc
                                return frame
                            prepared_value = prepared_holder["value"]
                            if prepared_value:
                                next_item, next_pcm = prepared_value
                                pair = (item.get("type"), next_item.get("type"))
                                seconds = 1.5 if pair == ("music", "music") else 1.0 if pair == ("music", "radio_clock") else 1.2 if pair == ("ad", "music") else 0.0
                                overlap_frames = min(int(seconds / 0.02), total_frames, len(next_pcm or b"") // PCM_FRAME_BYTES)
                        if overlap_frames and current_index >= total_frames - overlap_frames:
                            prepared_value = prepared_holder.get("value")
                            if prepared_value:
                                next_pcm = prepared_value[1]
                                offset = next_frame_index * PCM_FRAME_BYTES
                                next_frame = next_pcm[offset:offset + PCM_FRAME_BYTES]
                                next_frame_index += 1
                                if len(next_frame) == len(frame):
                                    return crossfade_pcm_frame(
                                        frame, next_frame,
                                        current_index - (total_frames - overlap_frames),
                                        overlap_frames,
                                    )
                        return frame

                    try:
                        await encoder.write_pcm(pcm_data, before_frame=blend_transition_frame)
                    except BaseException:
                        if not next_task.done():
                            next_task.cancel()
                            await asyncio.gather(next_task, return_exceptions=True)
                        raise

                    if item.get("type") == "music":
                        self._schedule_music_completion(item)
                    prepared = prepared_holder.get("value")
                    if prepared is None and not next_task.done():
                        try:
                            prepared = await next_task
                        except Exception as exc:
                            await log_error("public_radio_next_item_prepare", f"{self.business_id}: {exc}", business_id=self.business_id)
                    elif prepared is None and next_task.done() and not next_task.cancelled():
                        try:
                            prepared = next_task.result()
                        except Exception as exc:
                            await log_error("public_radio_next_item_prepare", f"{self.business_id}: {exc}", business_id=self.business_id)

                    if prepared:
                        next_item, next_pcm = prepared
                        consumed_bytes = overlap_frames * PCM_FRAME_BYTES
                        item, pcm_data = next_item, (next_pcm[consumed_bytes:] if next_pcm else None)
                    else:
                        item = await advance(self.business_id, allow_recent_fallback=True)
                        pcm_data = None
                except HTTPException as exc:
                    if exc.status_code in (402, 403, 404):
                        self.stopped = True
                        self.broadcast(None)
                        return
                    await asyncio.sleep(0.25)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    await log_error(
                        "public_radio_broadcast",
                        f"{self.business_id}: {exc}",
                        business_id=self.business_id,
                    )
                    await asyncio.sleep(0.25)
                    item = await advance(self.business_id, allow_recent_fallback=True)
                    pcm_data = None
        finally:
            if self.prefetch_task is not None and not self.prefetch_task.done():
                self.prefetch_task.cancel()
                await asyncio.gather(self.prefetch_task, return_exceptions=True)
            self.prefetch_task = None
            self.prefetched_sequence = None
            await encoder.close()
            async with self.lock:
                if self.task is asyncio.current_task():
                    self.task = None
                    current_task = asyncio.current_task()
                    shutting_down = bool(current_task and current_task.cancelling())
                    if self.subscribers and not self.stopped and not shutting_down:
                        self.task = asyncio.create_task(self.run())


def get_radio_broadcaster(business_id: str):
    """Returns the single broadcaster instance shared by public and authenticated listeners."""
    broadcaster = PUBLIC_RADIO_BROADCASTERS.get(business_id)
    if broadcaster is None or broadcaster.stopped:
        broadcaster = PublicRadioBroadcaster(None, business_id)
        PUBLIC_RADIO_BROADCASTERS[business_id] = broadcaster
    return broadcaster


async def get_public_radio_broadcaster(token: str, business_id: str):
    # The token authorizes the public endpoint, but never creates a separate timeline.
    return get_radio_broadcaster(business_id)


# ---------------- public radio (token-based, no login) ----------------
PUBLIC_MEDIA_KINDS = {"music", "cover", "ad_audio", "radio_background", "radio_jingle", "logo"}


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

    if kind == "radio_jingle":
        return bool(await db.radio_jingles.find_one({
            "file_id": file_id,
            "business_id": business_id,
            "status": "ativa",
        }, {"_id": 1}))

    if kind == "logo":
        business = await db.businesses.find_one(
            {"id": business_id, "logo_file_id": file_id},
            {"_id": 1},
        )
        return bool(business)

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
    logo_file_id = business.get("logo_file_id")
    logo_url = f"/api/public/radio/{token}/media/{logo_file_id}" if logo_file_id else None
    return {"name": business.get("name") or "Rádio", "logo_url": logo_url, "available": True}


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
    business_id = business["id"]
    dt = local_now()
    rules = await get_rules(business_id)
    state = await db.radio_states.find_one({"business_id": business_id}, P) or {}
    return {"due": await radio_break_due(business_id, state, rules, dt)}



async def shared_radio_stream_response(broadcaster, public_listener=None):
    queue = await broadcaster.subscribe(public_listener=public_listener)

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
async def authenticated_radio_live(user=Depends(require_roles(ROLE_CLIENT))):
    """Player privado assina a mesma transmissão ao vivo usada pelo link público."""
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(403, "Estabelecimento não vinculado ao usuário")
    await ensure_radio_broadcast_access(business_id)
    return await shared_radio_stream_response(get_radio_broadcaster(business_id))


async def current_radio_broadcast_status(business_id: str):
    state = await db.radio_states.find_one({"business_id": business_id}, P) or {}
    current = state.get("current")
    progress = 0.0
    if current and current.get("started_at"):
        try:
            started = datetime.fromisoformat(current["started_at"])
            duration = max(0.0, float(current.get("duration") or 0))
            elapsed = max(0.0, (now() - started).total_seconds())
            progress = min(1.0, elapsed / duration) if duration else 0.0
            if duration and elapsed >= duration + 15:
                current = None
                progress = 0.0
        except (TypeError, ValueError, OverflowError):
            current = None
            progress = 0.0
    return {"current": current, "progress": progress, "updated_at": now_iso()}


@router.get("/radio/live/status")
async def authenticated_radio_live_status(user=Depends(require_roles(ROLE_CLIENT))):
    business_id = user.get("business_id")
    if not business_id:
        raise HTTPException(403, "Estabelecimento não vinculado ao usuário")
    await ensure_radio_broadcast_access(business_id)
    return await current_radio_broadcast_status(business_id)


@router.get("/public/radio/{token}/status")
async def public_radio_live_status(token: str):
    business = await resolve_public_business(token)
    status = await current_radio_broadcast_status(business["id"])
    if status.get("current"):
        status["current"] = publicize_radio_item(status["current"], token)
    return status


def public_listener_location(request: Request):
    """Lê somente cabeçalhos geográficos de proxy confiável (Cloudflare); não guarda IP."""
    city = request.headers.get("cf-ipcity")
    region = request.headers.get("cf-region")
    country = request.headers.get("cf-ipcountry")
    return {
        "city": city[:100] if city else None,
        "region": region[:100] if region else None,
        "country": country[:10] if country else None,
    }


@router.get("/public/radio/{token}/live")
async def public_radio_live(token: str, request: Request):
    """Player público assina a transmissão compartilhada e registra presença até desconectar."""
    business = await resolve_public_business(token)
    broadcaster = get_radio_broadcaster(business["id"])
    return await shared_radio_stream_response(
        broadcaster,
        public_listener=public_listener_location(request),
    )


@router.get("/admin/public-radio/listeners")
async def admin_public_radio_listeners(user=Depends(require_roles(ROLE_SUPER))):
    """Audiência simultânea por rádio; somente Administrador Master pode consultar."""
    businesses = await db.businesses.find(
        {"status": "ativo"}, {"_id": 0, "id": 1, "name": 1}
    ).to_list(10000)
    names = {row["id"]: row.get("name") or "Rádio" for row in businesses}
    stations = []
    total = 0
    for business_id, broadcaster in list(PUBLIC_RADIO_BROADCASTERS.items()):
        snapshot = broadcaster.public_audience_snapshot()
        count = snapshot["listeners"]
        if not count:
            continue
        total += count
        locations = []
        for location in snapshot["locations"]:
            label = ", ".join(
                part for part in (location.get("city"), location.get("region"), location.get("country"))
                if part
            ) or "Localização não disponível"
            locations.append({"location": label, "connected_at": location.get("connected_at")})
        stations.append({
            "business_id": business_id,
            "business_name": names.get(business_id, "Rádio"),
            "listeners": count,
            "locations": locations,
        })
    stations.sort(key=lambda row: (-row["listeners"], row["business_name"].lower()))
    return {"total_listeners": total, "stations": stations, "updated_at": now_iso()}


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
    current_type: str | None = Field(default=None, pattern="^(music|ad|jingle)$")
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
        shared = not f.get("business_id") and f["kind"] in ("music", "cover", "ad_audio", "radio_background", "radio_jingle")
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
