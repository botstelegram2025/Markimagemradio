import asyncio
import hashlib
import io
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from core import db, read_file, store_file, delete_file_if_unreferenced, now_iso, new_id, audit, require_roles, STAFF

router = APIRouter()
staff = require_roles(*STAFF)
P = {"_id": 0}
CLIP_PADDING_VERSION = "padded-0.6-0.8-v1"
CLIP_START_PADDING = 0.6
CLIP_END_PADDING = 0.8
PRICE_RE = re.compile(r"(?:r\$\s*)?\b\d{1,3}(?:[. ]\d{3})*(?:,\d{2})?\b|\b\d+,\d{2}\b", re.I)
_local_model = None
_local_model_name = None
_local_model_lock = asyncio.Lock()
_import_lock = asyncio.Lock()


def normalize_component(text: str) -> str:
    value = unicodedata.normalize("NFKD", (text or "").casefold())
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    value = re.sub(r"[^a-z0-9]+", " ", value)
    return " ".join(value.split())


def classify_segment(text: str) -> str:
    clean = (text or "").strip()
    if PRICE_RE.search(clean):
        return "preco"
    lowered = clean.casefold()
    if any(term in lowered for term in ("atenção", "atencao", "bom dia", "boa tarde", "boa noite", "senhores clientes")):
        return "introducao"
    if any(term in lowered for term in ("aproveite", "oferta válida", "oferta valida", "enquanto durarem", "estoques", "informamos")):
        return "aviso"
    if any(term in lowered for term in ("obrigado", "obrigada", "volte sempre", "super aliança", "super alianca")):
        return "encerramento"
    return "produto"


def _audio_duration(source_path: str) -> float:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", source_path],
        capture_output=True, text=True, timeout=20,
    )
    if proc.returncode != 0:
        raise RuntimeError("Não foi possível identificar a duração do MP3 original.")
    return max(0.0, float(proc.stdout.strip()))


def _padded_bounds(start: float, end: float, duration: float) -> tuple[float, float]:
    safe_start = max(0.0, start - CLIP_START_PADDING)
    safe_end = min(duration, end + CLIP_END_PADDING)
    if safe_end <= safe_start or safe_end - safe_start < 0.12:
        raise ValueError("Trecho de áudio inválido após aplicar as margens.")
    return safe_start, safe_end


def _cut_mp3(source: bytes, start: float, end: float) -> bytes:
    if end <= start or end - start < 0.12:
        raise ValueError("Trecho de áudio muito curto.")
    with tempfile.TemporaryDirectory(prefix="markimagem-audio-library-") as tmp:
        src, dst = os.path.join(tmp, "source.mp3"), os.path.join(tmp, "clip.mp3")
        with open(src, "wb") as f:
            f.write(source)
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", src,
             "-ss", f"{max(0, start):.3f}", "-t", f"{end - max(0, start):.3f}",
             "-vn", "-codec:a", "libmp3lame", "-q:a", "3", "-y", dst],
            capture_output=True, timeout=45,
        )
        if proc.returncode != 0 or not os.path.isfile(dst):
            raise RuntimeError("Não foi possível recortar o trecho MP3. Verifique o FFmpeg no servidor.")
        with open(dst, "rb") as f:
            return f.read()


def _transcribe_local(audio_data: bytes, filename: str):
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError(
            "Transcrição gratuita local ainda não instalada. Instale faster-whisper no ambiente do backend."
        ) from exc
    global _local_model, _local_model_name
    model_name = os.getenv("AUDIO_LIBRARY_WHISPER_MODEL", "base")
    if _local_model is None or _local_model_name != model_name:
        _local_model = WhisperModel(
            model_name, device="cpu", compute_type="int8",
            download_root=os.getenv("AUDIO_LIBRARY_MODEL_DIR", "/opt/markimagemradio-novo/models/whisper"),
        )
        _local_model_name = model_name
    with tempfile.NamedTemporaryFile(suffix=os.path.splitext(filename)[1] or ".mp3") as f:
        f.write(audio_data)
        f.flush()
        segments, _info = _local_model.transcribe(f.name, language="pt", vad_filter=True, beam_size=5)
        return [
            {"text": (seg.text or "").strip(), "start": float(seg.start), "end": float(seg.end)}
            for seg in segments
        ]


async def _transcribe(audio_data: bytes, filename: str, provider: str):
    if provider == "local":
        async with _local_model_lock:
            return await asyncio.to_thread(_transcribe_local, audio_data, filename)
    if provider == "openai":
        from core import get_settings
        from openai import AsyncOpenAI
        settings = await get_settings(secrets=True)
        api_key = (settings.get("openai_api_key") or "").strip()
        if not api_key:
            raise RuntimeError("A chave da OpenAI não está configurada.")
        client = AsyncOpenAI(api_key=api_key, timeout=120, max_retries=1)
        result = await client.audio.transcriptions.create(
            model="whisper-1",
            file=(filename or "anuncio.mp3", io.BytesIO(audio_data), "audio/mpeg"),
            response_format="verbose_json",
            timestamp_granularities=["segment"],
        )
        return [
            {"text": (getattr(seg, "text", "") or "").strip(),
             "start": float(getattr(seg, "start", 0) or 0),
             "end": float(getattr(seg, "end", 0) or 0)}
            for seg in (getattr(result, "segments", None) or [])
        ]
    raise RuntimeError("Provedor de transcrição inválido.")


class ReviewPatch(BaseModel):
    status: str = Field(pattern="^(aprovado|descartado|pendente)$")
    category: str | None = Field(default=None, pattern="^(produto|preco|introducao|aviso|encerramento|outro)$")
    title: str | None = Field(default=None, max_length=180)


@router.get("/admin/audio-library/clients")
async def audio_library_clients(user=Depends(staff)):
    rows = await db.businesses.find({}, {"_id": 0, "id": 1, "name": 1, "status": 1}).sort("name", 1).to_list(5000)
    return rows


@router.get("/admin/audio-library")
async def list_audio_library(business_id: str = "", status: str = "", category: str = "", user=Depends(staff)):
    query = {}
    if business_id:
        query["business_id"] = business_id
    if status:
        query["status"] = status
    if category:
        query["category"] = category
    rows = await db.audio_library.find(query, P).sort("created_at", -1).to_list(1000)
    return {"items": rows, "total": len(rows)}


@router.get("/admin/audio-library/progress")
async def audio_library_progress(business_id: str = "", user=Depends(staff)):
    query = {"business_id": business_id} if business_id else {}
    jobs = await db.audio_library_jobs.find(query, P).to_list(10000)
    return {
        "completed": sum(1 for job in jobs if job.get("status") == "concluido"),
        "failed": sum(1 for job in jobs if job.get("status") == "erro"),
        "processing": sum(1 for job in jobs if job.get("status") == "processando"),
        "last_error": next((j.get("error") for j in reversed(jobs) if j.get("status") == "erro"), None),
    }


@router.post("/admin/audio-library/import-existing-ads")
async def import_existing_ad_audio(
    business_id: str = "", limit: int = 1, provider: str = "local", user=Depends(staff)
):
    """Process ads sequentially; completed jobs are persisted and skipped on subsequent runs."""
    if not shutil.which("ffmpeg"):
        raise HTTPException(503, "FFmpeg não está instalado no servidor; não é possível recortar os trechos.")
    if provider not in ("local", "openai"):
        raise HTTPException(400, "Provedor de transcrição inválido.")
    limit = max(1, min(int(limit), 5))
    async with _import_lock:
        query = {"audio_file_id": {"$nin": [None, ""]}, "business_id": {"$nin": [None, ""]}}
        if business_id:
            query["business_id"] = business_id
        ads = await db.ads.find(query, P).sort("created_at", 1).to_list(5000)
        already = set(await db.audio_library_jobs.distinct("ad_id", {"status": "concluido"}))
        pending = [ad for ad in ads if ad.get("id") not in already][:limit]
        result = {"ads_checked": 0, "segments_created": 0, "duplicates_skipped": 0, "failed": [],
                  "remaining": max(0, len(ads) - len(already) - len(pending)), "provider": provider}
        for ad in pending:
            result["ads_checked"] += 1
            job_id = new_id()
            await db.audio_library_jobs.update_one(
                {"ad_id": ad["id"]},
                {"$set": {"id": job_id, "ad_id": ad["id"], "business_id": ad["business_id"],
                          "source_file_id": ad["audio_file_id"], "status": "processando",
                          "started_at": now_iso(), "updated_at": now_iso(), "provider": provider},
                 "$unset": {"error": ""}},
                upsert=True,
            )
            try:
                file_doc = await db.files.find_one({"id": ad["audio_file_id"], "is_deleted": {"$ne": True}}, P)
                if not file_doc:
                    raise ValueError("Arquivo MP3 não encontrado no armazenamento.")
                audio_data, _ = await read_file(file_doc)
                with tempfile.NamedTemporaryFile(suffix=".mp3") as source_tmp:
                    source_tmp.write(audio_data)
                    source_tmp.flush()
                    source_duration = await asyncio.to_thread(_audio_duration, source_tmp.name)
                segments = await _transcribe(audio_data, file_doc.get("filename") or "anuncio.mp3", provider)
                created_for_ad = 0
                for index, segment in enumerate(segments):
                    text = (segment.get("text") or "").strip()
                    start, end = float(segment.get("start") or 0), float(segment.get("end") or 0)
                    normalized = normalize_component(text)
                    if len(normalized) < 3 or end <= start:
                        continue
                    category = classify_segment(text)
                    dedup_key = hashlib.sha256(
                        f"{ad['business_id']}|{category}|{normalized}".encode("utf-8")
                    ).hexdigest()
                    if await db.audio_library.find_one({"dedup_key": dedup_key}, {"id": 1}):
                        result["duplicates_skipped"] += 1
                        continue
                    clip_start, clip_end = _padded_bounds(start, end, source_duration)
                    clip = await asyncio.to_thread(_cut_mp3, audio_data, clip_start, clip_end)
                    stored = await store_file(
                        "audio_library", clip, "audio/mpeg", "mp3",
                        f"{category}-{ad['id']}-{index + 1}.mp3", ad["business_id"], user["id"],
                    )
                    row = {
                        "id": new_id(), "dedup_key": dedup_key, "business_id": ad["business_id"],
                        "business_name": ad.get("business_name", ""), "category": category,
                        "title": text[:180], "transcript": text, "normalized_text": normalized,
                        "file_id": stored["id"], "duration": round(clip_end - clip_start, 2),
                        "source_ad_id": ad["id"], "source_ad_title": ad.get("title", ""),
                        "source_file_id": ad["audio_file_id"], "start_seconds": round(clip_start, 3),
                        "end_seconds": round(clip_end, 3), "detected_start_seconds": round(start, 3),
                        "detected_end_seconds": round(end, 3), "clip_padding_version": CLIP_PADDING_VERSION,
                        "status": "pendente",
                        "created_at": now_iso(), "created_by": user.get("email"),
                    }
                    try:
                        await db.audio_library.insert_one(dict(row))
                        created_for_ad += 1
                        result["segments_created"] += 1
                    except Exception:
                        await delete_file_if_unreferenced(stored["id"], allowed_kinds=("audio_library",))
                        result["duplicates_skipped"] += 1
                await db.audio_library_jobs.update_one(
                    {"ad_id": ad["id"]},
                    {"$set": {"status": "concluido", "segments_created": created_for_ad,
                              "completed_at": now_iso(), "updated_at": now_iso()},
                     "$unset": {"error": ""}},
                )
            except Exception as exc:
                reason = str(exc)[:300]
                result["failed"].append({"ad_id": ad.get("id"), "title": ad.get("title", ""), "reason": reason})
                await db.audio_library_jobs.update_one(
                    {"ad_id": ad["id"]},
                    {"$set": {"status": "erro", "error": reason, "updated_at": now_iso()}},
                )
                # Stop on first failure to avoid hammering a provider or retrying every remaining ad.
                break
        await audit(user, "audio_library_import", "audio_library", new_id(), result, business_id=business_id or None)
        return result


@router.post("/admin/audio-library/rebuild-clips")
async def rebuild_audio_library_clips(
    business_id: str = "", status: str = "pendente", limit: int = 20, user=Depends(staff)
):
    """Rebuild old clips from untouched source MP3s with safe lead-in and tail padding."""
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise HTTPException(503, "FFmpeg/FFprobe não estão instalados no servidor.")
    if status not in ("pendente", "aprovado", "descartado", "todos"):
        raise HTTPException(400, "Situação inválida.")
    limit = max(1, min(int(limit), 100))
    query = {"clip_padding_version": {"$ne": CLIP_PADDING_VERSION},
             "source_file_id": {"$nin": [None, ""]}}
    if business_id:
        query["business_id"] = business_id
    if status != "todos":
        query["status"] = status
    rows = await db.audio_library.find(query, P).sort("created_at", 1).to_list(limit)
    result = {"checked": 0, "rebuilt": 0, "failed": []}
    for item in rows:
        result["checked"] += 1
        try:
            source_doc = await db.files.find_one(
                {"id": item["source_file_id"], "is_deleted": {"$ne": True}}, P
            )
            if not source_doc:
                raise ValueError("MP3 original não encontrado; gravação antiga foi preservada.")
            source_data, _ = await read_file(source_doc)
            with tempfile.NamedTemporaryFile(suffix=".mp3") as source_tmp:
                source_tmp.write(source_data)
                source_tmp.flush()
                duration = await asyncio.to_thread(_audio_duration, source_tmp.name)
            detected_start = float(item.get("detected_start_seconds", item.get("start_seconds", 0)))
            detected_end = float(item.get("detected_end_seconds", item.get("end_seconds", 0)))
            clip_start, clip_end = _padded_bounds(detected_start, detected_end, duration)
            clip = await asyncio.to_thread(_cut_mp3, source_data, clip_start, clip_end)
            stored = await store_file(
                "audio_library", clip, "audio/mpeg", "mp3",
                f"revised-{item['id']}.mp3", item["business_id"], user["id"],
            )
            # Keep the previous clip for A/B comparison and rollback; never delete source or old clip.
            await db.audio_library.update_one(
                {"id": item["id"], "clip_padding_version": {"$ne": CLIP_PADDING_VERSION}},
                {"$set": {
                    "previous_file_id": item.get("file_id"),
                    "file_id": stored["id"],
                    "previous_start_seconds": item.get("start_seconds"),
                    "previous_end_seconds": item.get("end_seconds"),
                    "start_seconds": round(clip_start, 3),
                    "end_seconds": round(clip_end, 3),
                    "duration": round(clip_end - clip_start, 2),
                    "detected_start_seconds": round(detected_start, 3),
                    "detected_end_seconds": round(detected_end, 3),
                    "clip_padding_version": CLIP_PADDING_VERSION,
                    "clip_rebuilt_at": now_iso(),
                    "clip_rebuilt_by": user.get("email"),
                }},
            )
            result["rebuilt"] += 1
        except Exception as exc:
            result["failed"].append({"item_id": item.get("id"), "title": item.get("title", ""),
                                     "reason": str(exc)[:250]})
    await audit(user, "audio_library_rebuild_clips", "audio_library", new_id(), result,
                business_id=business_id or None)
    return result


@router.patch("/admin/audio-library/{item_id}")
async def review_audio_library_item(item_id: str, body: ReviewPatch, user=Depends(staff)):
    item = await db.audio_library.find_one({"id": item_id}, P)
    if not item:
        raise HTTPException(404, "Trecho não encontrado.")
    updates = {"status": body.status, "reviewed_by": user.get("email"), "reviewed_at": now_iso()}
    if body.category:
        updates["category"] = body.category
    if body.title is not None:
        updates["title"] = body.title.strip()
    await db.audio_library.update_one({"id": item_id}, {"$set": updates})
    await audit(user, "audio_library_review", "audio_library", item_id, updates,
                business_id=item.get("business_id"))
    return await db.audio_library.find_one({"id": item_id}, P)
