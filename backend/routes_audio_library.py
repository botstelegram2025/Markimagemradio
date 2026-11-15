import asyncio
import hashlib
import io
import os
import re
import subprocess
import tempfile
import unicodedata

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from openai import AsyncOpenAI

from core import db, get_settings, read_file, store_file, delete_file_if_unreferenced, now_iso, new_id, audit, require_roles, STAFF

router = APIRouter()
staff = require_roles(*STAFF)
P = {"_id": 0}
PRICE_RE = re.compile(r"(?:r\\$\\s*)?\\b\\d{1,3}(?:[. ]\\d{3})*(?:,\\d{2})?\\b|\\b\\d+,\\d{2}\\b", re.I)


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


def _cut_mp3(source: bytes, start: float, end: float) -> bytes:
    if end <= start or end - start < 0.12:
        raise ValueError("Trecho de áudio muito curto.")
    with tempfile.TemporaryDirectory(prefix="markimagem-audio-library-") as tmp:
        src = os.path.join(tmp, "source.mp3")
        dst = os.path.join(tmp, "clip.mp3")
        with open(src, "wb") as f:
            f.write(source)
        proc = subprocess.run(
            ["ffmpeg", "-hide_banner", "-loglevel", "error", "-ss", f"{max(0, start):.3f}",
             "-to", f"{end:.3f}", "-i", src, "-vn", "-codec:a", "libmp3lame", "-q:a", "3", "-y", dst],
            capture_output=True, timeout=45,
        )
        if proc.returncode != 0 or not os.path.isfile(dst):
            raise RuntimeError("Não foi possível recortar o trecho MP3. Verifique o FFmpeg no servidor.")
        with open(dst, "rb") as f:
            return f.read()


class ReviewPatch(BaseModel):
    status: str = Field(pattern="^(aprovado|descartado|pendente)$")
    category: str | None = Field(default=None, pattern="^(produto|preco|introducao|aviso|encerramento|outro)$")
    title: str | None = Field(default=None, max_length=180)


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


@router.post("/admin/audio-library/import-existing-ads")
async def import_existing_ad_audio(business_id: str = "", limit: int = 30, user=Depends(staff)):
    """Transcribe existing client MP3 ads, cut sentence-level candidates and queue them for review."""
    limit = max(1, min(int(limit), 100))
    settings = await get_settings(secrets=True)
    api_key = (settings.get("openai_api_key") or "").strip()
    if not api_key:
        raise HTTPException(503, "Configure a chave da OpenAI em Configurações para transcrever os anúncios.")
    try:
        import shutil
        if not shutil.which("ffmpeg"):
            raise HTTPException(503, "FFmpeg não está instalado no servidor; não é possível recortar os trechos.")
    except ImportError:
        raise HTTPException(503, "Não foi possível verificar o FFmpeg.")

    query = {"audio_file_id": {"$nin": [None, ""]}, "business_id": {"$nin": [None, ""]}}
    if business_id:
        query["business_id"] = business_id
    ads = await db.ads.find(query, P).sort("created_at", 1).to_list(5000)
    already = set(await db.audio_library_jobs.distinct("ad_id", {"status": "concluido"}))
    pending = [ad for ad in ads if ad.get("id") not in already][:limit]
    client = AsyncOpenAI(api_key=api_key, timeout=120)
    result = {"ads_checked": len(pending), "segments_created": 0, "duplicates_skipped": 0, "failed": []}

    for ad in pending:
        job_id = new_id()
        try:
            file_doc = await db.files.find_one({"id": ad["audio_file_id"], "is_deleted": {"$ne": True}}, P)
            if not file_doc:
                raise ValueError("Arquivo MP3 não encontrado no armazenamento.")
            audio_data, _ = await read_file(file_doc)
            transcription = await client.audio.transcriptions.create(
                model="whisper-1",
                file=(file_doc.get("filename") or "anuncio.mp3", io.BytesIO(audio_data), "audio/mpeg"),
                response_format="verbose_json",
                timestamp_granularities=["segment"],
            )
            segments = getattr(transcription, "segments", None) or []
            created_for_ad = 0
            for index, segment in enumerate(segments):
                text = (getattr(segment, "text", "") or "").strip()
                start = float(getattr(segment, "start", 0) or 0)
                end = float(getattr(segment, "end", 0) or 0)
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
                clip = await asyncio.to_thread(_cut_mp3, audio_data, start, end)
                stored = await store_file(
                    "audio_library", clip, "audio/mpeg", "mp3",
                    f"{category}-{ad['id']}-{index + 1}.mp3", ad["business_id"], user["id"],
                )
                row = {
                    "id": new_id(), "dedup_key": dedup_key, "business_id": ad["business_id"],
                    "business_name": ad.get("business_name", ""), "category": category,
                    "title": text[:180], "transcript": text, "normalized_text": normalized,
                    "file_id": stored["id"], "duration": round(end - start, 2),
                    "source_ad_id": ad["id"], "source_ad_title": ad.get("title", ""),
                    "source_file_id": ad["audio_file_id"], "start_seconds": round(start, 3),
                    "end_seconds": round(end, 3), "status": "pendente",
                    "created_at": now_iso(), "created_by": user.get("email"),
                }
                try:
                    await db.audio_library.insert_one(dict(row))
                    created_for_ad += 1
                    result["segments_created"] += 1
                except Exception:
                    await delete_file_if_unreferenced(stored["id"], allowed_kinds=("audio_library",))
                    result["duplicates_skipped"] += 1
            await db.audio_library_jobs.insert_one({
                "id": job_id, "ad_id": ad["id"], "business_id": ad["business_id"],
                "source_file_id": ad["audio_file_id"], "segments_created": created_for_ad,
                "status": "concluido", "created_at": now_iso(),
            })
        except Exception as exc:
            result["failed"].append({"ad_id": ad.get("id"), "title": ad.get("title", ""), "reason": str(exc)[:300]})
            await db.audio_library_jobs.update_one(
                {"ad_id": ad["id"]},
                {"$set": {"id": job_id, "business_id": ad.get("business_id"), "source_file_id": ad.get("audio_file_id"),
                          "status": "erro", "error": str(exc)[:300], "updated_at": now_iso()}},
                upsert=True,
            )

    await audit(user, "audio_library_import", "audio_library", new_id(), result, business_id=business_id or None)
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
