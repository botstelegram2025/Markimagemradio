import asyncio
import hashlib
import io
import os
import re
import zipfile
import ipaddress
import socket
from urllib.parse import urlparse, unquote

import httpx

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from mutagen.mp3 import MP3, HeaderNotFoundError
from mutagen.id3 import ID3
from audio_conversion import normalize_audio, AudioNormalizationError
from pydantic import BaseModel

from core import (db, now_iso, new_id, require_roles, STAFF, store_file, read_file, audit, get_settings,
                  log_error, MAX_PLAYLIST_HOURS, delete_file_if_unreferenced)
from background_music_policy import (MAX_BACKGROUND_MUSIC_SECONDS, MAX_BACKGROUND_MUSIC_FILE_BYTES,
                                      background_pool_duration, can_add_background_duration)

router = APIRouter()
staff = require_roles(*STAFF)
MAX_FILE = 30 * 1024 * 1024
background_upload_lock = asyncio.Lock()


def _tag(tags, key):
    try:
        v = tags.get(key)
        return str(v.text[0]).strip() if v and v.text else ""
    except Exception:
        return ""


async def ingest_mp3(data: bytes, filename: str, genre: str, package_id: str, user: dict):
    """Normalize MP3/M4A to MP3 and store only the playback MP3."""
    filename = os.path.basename(filename or "arquivo")
    ext = os.path.splitext(filename)[1].lower()
    if ext not in (".mp3", ".m4a"):
        return "rejected", None, "Formato não permitido (envie MP3 ou M4A)"
    if len(data) > MAX_FILE:
        return "rejected", None, "Arquivo maior que 30 MB"

    try:
        normalized = await asyncio.to_thread(normalize_audio, data, filename)
    except AudioNormalizationError as exc:
        return "rejected", None, str(exc)

    playback_data = normalized["data"]
    duration = normalized["duration"]
    sha1 = hashlib.sha1(playback_data).hexdigest()
    dup = await db.tracks.find_one({"sha1": sha1, "status": {"$ne": "excluida"}}, {"_id": 0})
    if dup:
        return "duplicate", dup["id"], f"Duplicada de '{dup['title']}'"

    title = normalized.get("title") or ""
    artist = normalized.get("artist") or ""
    tgenre = normalized.get("genre") or ""
    cover_data = normalized.get("cover_data")
    cover_mime = normalized.get("cover_mime")
    if not normalized.get("converted"):
        try:
            tags = ID3(io.BytesIO(playback_data))
            title = title or _tag(tags, "TIT2")
            artist = artist or _tag(tags, "TPE1")
            tgenre = tgenre or _tag(tags, "TCON")
            apic = tags.getall("APIC")
            if apic and not cover_data:
                cover_data, cover_mime = apic[0].data, apic[0].mime
        except Exception:
            pass

    base = os.path.splitext(filename)[0]
    if not title:
        if " - " in base:
            artist, title = [part.strip() for part in base.split(" - ", 1)]
        else:
            title = base

    stored = await store_file(
        "music", playback_data, "audio/mpeg", "mp3",
        base + ".mp3", uploaded_by=user["id"],
    )
    cover_id = None
    if cover_data:
        try:
            cover_ext = "png" if (cover_mime or "").lower() == "image/png" else "jpg"
            cover_id = (await store_file(
                "cover", cover_data, cover_mime or "image/jpeg", cover_ext
            ))["id"]
        except Exception:
            cover_id = None

    tid = new_id()
    track = {
        "id": tid, "title": title[:200], "artist": artist[:200] or "Desconhecido",
        "genre": genre or tgenre or "Geral", "duration": duration, "file_id": stored["id"],
        "cover_file_id": cover_id, "package_id": package_id, "sha1": sha1,
        "source_filename": filename, "source_format": ext.lstrip("."),
        "playback_format": "mp3", "converted": bool(normalized.get("converted")),
        "status": "ativa", "play_count": 0, "global_completed_play_count": 0,
        "last_played_at": None, "created_by": user["id"], "created_at": now_iso(),
    }
    try:
        await db.tracks.insert_one(dict(track))
    except Exception:
        try:
            await delete_file_if_unreferenced(stored["id"])
            if cover_id:
                await delete_file_if_unreferenced(cover_id)
        except Exception:
            pass
        raise
    return "accepted", tid, ""

async def finalize_package(pkg_id, name, source, results, user):
    track_ids = [r["track_id"] for r in results if r["status"] == "accepted"]
    tracks = await db.tracks.find({"id": {"$in": track_ids}}, {"_id": 0, "id": 1, "duration": 1}).to_list(10000)
    dur = {t["id"]: t["duration"] for t in tracks}
    pkg = {"id": pkg_id, "name": name, "source": source, "track_ids": track_ids,
           "total_duration": round(sum(dur.get(t, 0) for t in track_ids), 1),
           "accepted": sum(r["status"] == "accepted" for r in results),
           "duplicates": [r for r in results if r["status"] == "duplicate"],
           "rejected": [r for r in results if r["status"] == "rejected"],
           "created_by": user["id"], "created_at": now_iso()}
    await db.music_packages.insert_one(dict(pkg))
    await audit(user, "music_import", "music_package", pkg_id, {"accepted": pkg["accepted"],
                                                                "rejected": len(pkg["rejected"])})
    playlist = await build_playlist(user, f"Importação: {name}") if track_ids else None
    pkg["playlist_version"] = playlist and playlist["version"]
    return pkg


async def build_playlist(user, reason="Reconstrução manual"):
    s = await get_settings()
    max_hours = min(MAX_PLAYLIST_HOURS, max(1, int(s.get("playlist_max_hours", MAX_PLAYLIST_HOURS))))
    max_s = max_hours * 3600
    pkgs = await db.music_packages.find({}, {"_id": 0}).sort("created_at", -1).to_list(1000)
    items, seen, total = [], set(), 0.0

    # Consulta somente as faixas dos pacotes que estão sendo avaliados.
    # Evita carregar toda a biblioteca ativa na memória a cada reconstrução.
    for pkg in pkgs:
        package_ids = list(dict.fromkeys(
            tid for tid in (pkg.get("track_ids") or [])
            if isinstance(tid, str) and tid not in seen
        ))
        if not package_ids:
            continue
        active = {
            t["id"]: t
            for t in await db.tracks.find(
                {"id": {"$in": package_ids}, "status": "ativa"},
                {"_id": 0, "id": 1, "duration": 1},
            ).to_list(len(package_ids))
        }
        for tid in package_ids:
            track = active.get(tid)
            if not track:
                continue
            seen.add(tid)
            duration = max(0.0, float(track.get("duration") or 0))
            if not duration or total + duration > max_s:
                continue
            items.append(tid)
            total += duration
            if total >= max_s:
                break
        if total >= max_s:
            break

    last = await db.playlists.find_one({}, {"_id": 0}, sort=[("version", -1)])
    version = (last["version"] + 1) if last else 1
    pl = {"id": new_id(), "version": version, "items": items, "total_duration": round(total, 1),
          "reason": reason, "active": True, "created_by": (user or {}).get("id"), "created_at": now_iso()}
    await db.playlists.update_many({"active": True}, {"$set": {"active": False}})
    await db.playlists.insert_one(dict(pl))
    return pl


@router.post("/admin/music/upload")
async def upload_tracks(files: list[UploadFile] = File(...), genre: str = Form(""), package_name: str = Form(""),
                        user=Depends(staff)):
    pkg_id = new_id()
    results = []
    for f in files[:200]:
        data = await f.read(MAX_FILE + 1)
        if len(data) > MAX_FILE:
            st, tid, reason = "rejected", None, "Arquivo maior que 30 MB"
        else:
            st, tid, reason = await ingest_mp3(data, f.filename or "arquivo", genre, pkg_id, user)
        results.append({"file": f.filename, "status": st, "track_id": tid, "reason": reason})
    return await finalize_package(pkg_id, package_name or f"Envio avulso {now_iso()[:10]}", "upload", results, user)


@router.post("/admin/music/upload-zip")
async def upload_zip(file: UploadFile = File(...), genre: str = Form(""), package_name: str = Form(""),
                     user=Depends(staff)):
    try:
        file.file.seek(0)
        zf = zipfile.ZipFile(file.file)
    except (zipfile.BadZipFile, OSError):
        raise HTTPException(400, "Arquivo ZIP inválido ou corrompido")

    pkg_id = new_id()
    results = []
    try:
        infos = sorted(
            (info for info in zf.infolist()
             if not info.is_dir() and "__MACOSX" not in info.filename),
            key=lambda info: info.filename,
        )
        for info in infos[:2000]:
            n = info.filename
            if os.path.splitext(n)[1].lower() not in (".mp3", ".m4a"):
                st, tid, reason = "rejected", None, "Formato não permitido (envie MP3 ou M4A)"
            elif info.file_size > MAX_FILE:
                st, tid, reason = "rejected", None, "Arquivo maior que 30 MB"
            else:
                try:
                    # Descompacta uma faixa por vez e limita a leitura a 30 MB.
                    with zf.open(info) as source:
                        audio_data = source.read(MAX_FILE + 1)
                    if len(audio_data) > MAX_FILE:
                        st, tid, reason = "rejected", None, "Arquivo maior que 30 MB"
                    else:
                        st, tid, reason = await ingest_mp3(audio_data, n, genre, pkg_id, user)
                except Exception as e:
                    await log_error("music_zip", f"{n}: {e}")
                    st, tid, reason = "rejected", None, "Falha ao processar"
            results.append({"file": n, "status": st, "track_id": tid, "reason": reason})
    finally:
        zf.close()

    name = package_name or re.sub(r"\.zip$", "", file.filename or "Pacote", flags=re.I)
    return await finalize_package(pkg_id, name, "zip", results, user)


def _validate_public_audio_url(raw_url: str):
    parsed = urlparse((raw_url or "").strip())
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise HTTPException(400, "Informe um endereço HTTPS público e válido.")
    host = parsed.hostname.lower().rstrip(".")
    if host in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be", "music.youtube.com"} or host.endswith(".youtube.com"):
        raise HTTPException(400, "Links de páginas do YouTube não fornecem um arquivo de áudio para importação. Para conteúdo próprio/autorizado, exporte o áudio por um meio permitido e envie o MP3 ou use um link HTTPS direto para o arquivo.")
    if not parsed.path.lower().endswith(".mp3"):
        raise HTTPException(400, "O endereço precisa apontar diretamente para um arquivo .mp3.")
    try:
        addresses = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
        ips = {ipaddress.ip_address(item[4][0]) for item in addresses}
    except Exception:
        raise HTTPException(400, "Não foi possível validar o endereço informado.")
    if not ips or any(not ip.is_global for ip in ips):
        raise HTTPException(400, "O endereço informado não é um servidor público permitido.")
    return parsed


@router.post("/admin/music/import-audio-url")
async def import_audio_url(
    url: str = Form(...),
    genre: str = Form(""),
    package_name: str = Form(""),
    authorized: bool = Form(False),
    user=Depends(staff),
):
    if not authorized:
        raise HTTPException(400, "Confirme que possui autorização para usar este áudio.")
    parsed = _validate_public_audio_url(url)
    filename = os.path.basename(unquote(parsed.path)) or "audio-importado.mp3"
    if len(filename) > 180:
        filename = filename[-180:]
    data = bytearray()
    try:
        timeout = httpx.Timeout(25.0, connect=8.0)
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, trust_env=False) as client:
            async with client.stream("GET", url, headers={"User-Agent": "MarkImagemRadio/1.0"}) as response:
                if response.status_code in (301, 302, 303, 307, 308):
                    raise HTTPException(400, "Redirecionamentos não são aceitos. Informe o link direto do arquivo MP3.")
                if response.status_code != 200:
                    raise HTTPException(400, f"O servidor do áudio respondeu com HTTP {response.status_code}.")
                content_type = response.headers.get("content-type", "").split(";")[0].strip().lower()
                if content_type not in ("audio/mpeg", "audio/mp3", "application/octet-stream", ""):
                    raise HTTPException(400, "O endereço não entregou um arquivo de áudio MP3.")
                content_length = response.headers.get("content-length")
                if content_length and int(content_length) > MAX_FILE:
                    raise HTTPException(413, "O MP3 ultrapassa o limite de 30 MB.")
                async for chunk in response.aiter_bytes():
                    data.extend(chunk)
                    if len(data) > MAX_FILE:
                        raise HTTPException(413, "O MP3 ultrapassa o limite de 30 MB.")
    except HTTPException:
        raise
    except httpx.TimeoutException:
        raise HTTPException(408, "Tempo esgotado ao obter o arquivo de áudio.")
    except httpx.HTTPError:
        raise HTTPException(400, "Não foi possível obter o arquivo pelo endereço informado.")

    pkg_id = new_id()
    status, track_id, reason = await ingest_mp3(bytes(data), filename, genre, pkg_id, user)
    result = await finalize_package(
        pkg_id,
        package_name.strip() or os.path.splitext(filename)[0] or "Importação por link",
        "authorized_audio_url",
        [{"file": filename, "status": status, "track_id": track_id, "reason": reason}],
        user,
    )
    return result


@router.get("/admin/music/tracks")
async def list_tracks(q: str = "", status: str = "", package_id: str = "", genre: str = "", user=Depends(staff)):
    query = {"status": {"$ne": "excluida"}}
    if status:
        query["status"] = status
    if package_id:
        query["package_id"] = package_id
    if genre:
        query["genre"] = genre
    if q:
        rx = {"$regex": re.escape(q), "$options": "i"}
        query["$or"] = [{"title": rx}, {"artist": rx}]
    tracks = await db.tracks.find(query, {"_id": 0}).sort("created_at", -1).to_list(2000)
    genres = await db.tracks.distinct("genre", {"status": {"$ne": "excluida"}})
    return {"tracks": tracks, "genres": genres}


class TrackPatch(BaseModel):
    title: str | None = None
    artist: str | None = None
    genre: str | None = None
    status: str | None = None


@router.patch("/admin/music/tracks/{tid}")
async def patch_track(tid: str, body: TrackPatch, user=Depends(staff)):
    upd = {k: v for k, v in body.model_dump().items() if v is not None}
    if "status" in upd and upd["status"] not in ("ativa", "pausada", "retirada", "excluida"):
        raise HTTPException(400, "Status inválido")
    r = await db.tracks.update_one({"id": tid}, {"$set": upd})
    if not r.matched_count:
        raise HTTPException(404, "Música não encontrada")
    await audit(user, "track_update", "track", tid, upd)
    return await db.tracks.find_one({"id": tid}, {"_id": 0})


@router.delete("/admin/music/tracks/{tid}")
async def delete_track(tid: str, user=Depends(staff)):
    await db.tracks.update_one({"id": tid}, {"$set": {"status": "excluida", "deleted_at": now_iso()}})
    await audit(user, "track_delete", "track", tid)
    return {"ok": True}


@router.get("/admin/music/packages")
async def list_packages(user=Depends(staff)):
    return await db.music_packages.find({}, {"_id": 0}).sort("created_at", -1).to_list(500)


@router.get("/admin/music/duplicates")
async def duplicates(user=Depends(staff)):
    pipe = [{"$match": {"status": {"$ne": "excluida"}}},
            {"$group": {"_id": {"t": {"$toLower": "$title"}, "a": {"$toLower": "$artist"}},
                        "count": {"$sum": 1}, "tracks": {"$push": {"id": "$id", "title": "$title",
                                                                   "artist": "$artist", "status": "$status"}}}},
            {"$match": {"count": {"$gt": 1}}}]
    return [{"title": g["tracks"][0]["title"], "artist": g["tracks"][0]["artist"], "tracks": g["tracks"]}
            async for g in db.tracks.aggregate(pipe)]


@router.post("/admin/music/verify")
async def verify_files(user=Depends(staff)):
    tracks = await db.tracks.find({"status": {"$in": ["ativa", "pausada", "indisponivel"]}}, {"_id": 0}).to_list(5000)
    missing = 0
    for t in tracks:
        f = await db.files.find_one({"id": t["file_id"]}, {"_id": 0})
        ok = bool(f)
        if ok:
            try:
                await read_file(f)
            except Exception:
                ok = False
        if not ok:
            missing += 1
            await db.tracks.update_one({"id": t["id"]}, {"$set": {"status": "indisponivel"}})
        elif t["status"] == "indisponivel":
            await db.tracks.update_one({"id": t["id"]}, {"$set": {"status": "ativa"}})
    await audit(user, "music_verify", "tracks", None, {"checked": len(tracks), "missing": missing})
    return {"checked": len(tracks), "missing": missing}



class BackgroundMusicPatch(BaseModel):
    status: str


async def current_background_music_duration():
    rows = await db.radio_background_music.find(
        {"status": {"$in": ["ativa", "pausada"]}},
        {"_id": 0, "duration": 1, "status": 1},
    ).to_list(10000)
    return background_pool_duration(rows)


@router.get("/admin/background-music")
async def list_background_music(user=Depends(staff)):
    tracks = await db.radio_background_music.find(
        {"status": {"$ne": "excluida"}}, {"_id": 0}
    ).sort("created_at", -1).to_list(1000)
    used = background_pool_duration(tracks)
    return {
        "tracks": tracks,
        "total_duration": used,
        "max_duration": MAX_BACKGROUND_MUSIC_SECONDS,
        "remaining_duration": max(0, MAX_BACKGROUND_MUSIC_SECONDS - used),
    }


@router.post("/admin/background-music/upload")
async def upload_background_music(files: list[UploadFile] = File(...), user=Depends(staff)):
    if not files:
        raise HTTPException(400, "Selecione pelo menos um arquivo MP3.")

    results = []
    async with background_upload_lock:
        used = await current_background_music_duration()
        for uploaded in files[:200]:
            filename = os.path.basename(uploaded.filename or "fundo-musical.mp3")
            try:
                if not filename.lower().endswith(".mp3"):
                    results.append({"file": filename, "status": "rejected",
                                    "reason": "Formato não permitido (somente MP3)."})
                    continue

                data = await uploaded.read(MAX_BACKGROUND_MUSIC_FILE_BYTES + 1)
                if len(data) > MAX_BACKGROUND_MUSIC_FILE_BYTES:
                    results.append({"file": filename, "status": "rejected",
                                    "reason": "Arquivo maior que 30 MB."})
                    continue

                try:
                    audio = MP3(io.BytesIO(data))
                    duration = round(float(audio.info.length), 2)
                    if duration < 5:
                        raise ValueError("O áudio deve ter pelo menos 5 segundos.")
                except Exception as exc:
                    results.append({"file": filename, "status": "rejected",
                                    "reason": str(exc) if isinstance(exc, ValueError)
                                    else "Arquivo MP3 inválido ou corrompido."})
                    continue

                sha1 = hashlib.sha1(data).hexdigest()
                duplicate = await db.radio_background_music.find_one(
                    {"sha1": sha1, "status": {"$ne": "excluida"}}, {"_id": 0}
                )
                if duplicate:
                    results.append({"file": filename, "status": "duplicate",
                                    "track_id": duplicate["id"], "reason": "Arquivo já cadastrado."})
                    continue

                if not can_add_background_duration(used, duration):
                    results.append({"file": filename, "status": "rejected",
                                    "reason": "O banco de fundos musicais não pode ultrapassar 5 horas."})
                    continue

                title = os.path.splitext(filename)[0]
                artist = "Desconhecido"
                try:
                    tags = ID3(io.BytesIO(data))
                    title = _tag(tags, "TIT2") or title
                    artist = _tag(tags, "TPE1") or artist
                except Exception:
                    pass

                stored = await store_file(
                    "radio_background", data, "audio/mpeg", "mp3",
                    filename, uploaded_by=user["id"],
                )
                track = {
                    "id": new_id(), "title": title[:200], "artist": artist[:200],
                    "duration": duration, "file_id": stored["id"], "sha1": sha1,
                    "source_filename": filename, "status": "ativa", "play_count": 0,
                    "created_by": user["id"], "created_at": now_iso(),
                }
                try:
                    await db.radio_background_music.insert_one(dict(track))
                except Exception:
                    try:
                        await delete_file_if_unreferenced(stored["id"])
                    except Exception:
                        pass
                    raise

                used = round(used + duration, 2)
                results.append({"file": filename, "status": "accepted",
                                "track_id": track["id"], "duration": duration, "reason": ""})
            except Exception as exc:
                await log_error("radio_background_upload", f"{filename}: {exc}")
                results.append({"file": filename, "status": "rejected",
                                "reason": "Falha ao processar o arquivo."})
            finally:
                await uploaded.close()

        for uploaded in files[200:]:
            results.append({"file": os.path.basename(uploaded.filename or "arquivo"),
                            "status": "rejected", "reason": "Limite de 200 arquivos por envio."})
            await uploaded.close()

    accepted = sum(result["status"] == "accepted" for result in results)
    duplicates = [result for result in results if result["status"] == "duplicate"]
    rejected = [result for result in results if result["status"] == "rejected"]
    await audit(user, "radio_background_upload", "radio_background_music", None, {
        "accepted": accepted, "duplicates": len(duplicates), "rejected": len(rejected),
        "total_duration": used,
    })
    return {
        "accepted": accepted, "duplicates": duplicates, "rejected": rejected, "results": results,
        "total_duration": used, "max_duration": MAX_BACKGROUND_MUSIC_SECONDS,
        "remaining_duration": max(0, MAX_BACKGROUND_MUSIC_SECONDS - used),
    }


@router.patch("/admin/background-music/{track_id}")
async def patch_background_music(track_id: str, body: BackgroundMusicPatch, user=Depends(staff)):
    if body.status not in ("ativa", "pausada", "excluida"):
        raise HTTPException(400, "Status inválido.")

    async with background_upload_lock:
        track = await db.radio_background_music.find_one({"id": track_id}, {"_id": 0})
        if not track:
            raise HTTPException(404, "Fundo musical não encontrado.")

        if body.status in ("ativa", "pausada") and track.get("status") == "excluida":
            used = await current_background_music_duration()
            if not can_add_background_duration(used, track.get("duration") or 0):
                raise HTTPException(409, "Reativar esta faixa ultrapassaria o limite de 5 horas.")

        await db.radio_background_music.update_one(
            {"id": track_id}, {"$set": {"status": body.status, "updated_at": now_iso()}}
        )
        saved = await db.radio_background_music.find_one({"id": track_id}, {"_id": 0})

    await audit(user, "radio_background_update", "radio_background_music", track_id,
                {"status": body.status})
    return saved


@router.post("/admin/playlists/build")
async def rebuild(user=Depends(staff)):
    pl = await build_playlist(user)
    await audit(user, "playlist_build", "playlist", pl["id"], {"version": pl["version"]})
    return pl


@router.get("/admin/playlists")
async def playlists(user=Depends(staff)):
    return await db.playlists.find({}, {"_id": 0, "items": 0}).sort("version", -1).to_list(100)


@router.get("/admin/playlists/active")
async def active_playlist(user=Depends(staff)):
    pl = await db.playlists.find_one({"active": True}, {"_id": 0})
    if not pl:
        return {"playlist": None, "items": []}
    tracks = {t["id"]: t for t in await db.tracks.find({"id": {"$in": pl["items"]}}, {"_id": 0}).to_list(50000)}
    items = [tracks[i] for i in pl["items"] if i in tracks]
    pl.pop("items")
    return {"playlist": pl, "items": items}
