"""Clock announcements inserted into the server-side radio timeline."""
import hashlib

from core import db, local_now, now_iso, new_id, store_file, read_file
from continuous_audio import decode_to_pcm
from radio_clock_policy import clock_announcement_text, classic_tick_pcm
from tts import synthesize, record_usage
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from core import require_roles, STAFF

router = APIRouter()
staff = require_roles(*STAFF)

TEMPLATE_VERSION = "markimagem-clock-v2"
DEFAULT_ANNOUNCEMENT_TEMPLATE = "Atenção! Você está ouvindo a rádio de {nome_estabelecimento}. Agora são {hora}. Acompanhe nossa programação e fique ligado nas novidades!"


async def get_radio_clock_config(business_id):
    row = await db.radio_clock_settings.find_one({"business_id": business_id}, {"_id": 0}) or {}
    try:
        volume = int(row.get("volume", 25))
    except (TypeError, ValueError):
        volume = 25
    try:
        interval_songs = int(row.get("interval_songs", 3))
    except (TypeError, ValueError):
        interval_songs = 3
    return {
        "business_id": business_id,
        "enabled": bool(row.get("enabled", False)),
        "voice": (row.get("voice") or "").strip(),
        "sound": row.get("sound", "classic"),
        "volume": max(0, min(100, volume)),
        "interval_songs": max(1, min(50, interval_songs)),
        "announcement_template": row.get("announcement_template") or DEFAULT_ANNOUNCEMENT_TEMPLATE,
    }


async def get_business_name(business_id):
    business = await db.businesses.find_one({"id": business_id}, {"_id": 0, "name": 1}) or {}
    return business.get("name") or "seu estabelecimento"
async def prepare_radio_clock_pcm(business_id, target_at=None):
    """Gera a hora certa para o minuto previsto de entrada na programação."""
    settings = await get_radio_clock_config(business_id)
    if not settings["enabled"] or not settings["voice"].startswith("profile:"):
        return None
    target = (target_at or local_now()).replace(second=0, microsecond=0)
    business_name = await get_business_name(business_id)
    rendered_text = clock_announcement_text(target, settings["announcement_template"], business_name)
    cache_key = hashlib.sha256(
        f"{business_id}|{target.isoformat()}|{settings['voice']}|{TEMPLATE_VERSION}|{rendered_text}".encode()
    ).hexdigest()
    cached = await db.radio_clock_cache.find_one({"cache_key": cache_key}, {"_id": 0})
    speech_mp3 = None
    if cached and cached.get("file_id"):
        file_doc = await db.files.find_one(
            {"id": cached["file_id"], "is_deleted": {"$ne": True}}, {"_id": 0}
        )
        if file_doc:
            speech_mp3, _ = await read_file(file_doc)
    if not speech_mp3:
        result = await synthesize(rendered_text, settings["voice"], speed=1.0, pause_s=0.35)
        speech_mp3 = result["audio"]
        stored = await store_file(
            "radio_clock_audio", speech_mp3, "audio/mpeg", "mp3",
            f"relogio-falado-{target.strftime('%Y%m%d-%H%M')}.mp3", business_id, None,
        )
        await db.radio_clock_cache.update_one(
            {"cache_key": cache_key},
            {"$set": {
                "business_id": business_id, "target_at": target.isoformat(),
                "voice": settings["voice"], "file_id": stored["id"],
                "template_version": TEMPLATE_VERSION, "updated_at": now_iso(),
            }, "$setOnInsert": {"id": new_id(), "cache_key": cache_key, "created_at": now_iso()}},
            upsert=True,
        )
        await record_usage(
            business_id, result["provider"], result["chars"], result["cost_usd"], kind="radio_clock"
        )
    speech_pcm = await decode_to_pcm(speech_mp3)
    if not speech_pcm:
        raise RuntimeError("A locução do relógio gerou áudio PCM vazio.")
    cue = classic_tick_pcm(settings["volume"]) if settings["sound"] == "classic" and settings["volume"] else b""
    return cue + speech_pcm



@router.get("/admin/radio-clock/settings")
async def radio_clock_settings(business_id: str, user=Depends(staff)):
    if not await db.businesses.find_one({"id": business_id}, {"_id": 1}):
        raise HTTPException(404, "Estabelecimento não encontrado")
    return await get_radio_clock_config(business_id)


@router.put("/admin/radio-clock/settings")
async def save_radio_clock_settings(business_id: str, body: dict, user=Depends(staff)):
    if not await db.businesses.find_one({"id": business_id}, {"_id": 1}):
        raise HTTPException(404, "Estabelecimento não encontrado")
    enabled = body.get("enabled", False)
    voice = (body.get("voice") or "").strip()
    sound = body.get("sound", "classic")
    try:
        volume = int(body.get("volume", 25))
    except (TypeError, ValueError):
        raise HTTPException(400, "Volume inválido")
    template = body.get("announcement_template") or DEFAULT_ANNOUNCEMENT_TEMPLATE
    try:
        interval_songs = int(body.get("interval_songs", 3))
    except (TypeError, ValueError):
        raise HTTPException(400, "Intervalo de músicas inválido")
    if not 1 <= interval_songs <= 50:
        raise HTTPException(400, "O intervalo deve ser de 1 a 50 músicas")
    if not isinstance(enabled, bool):
        raise HTTPException(400, "Ativação inválida")
    if voice and not voice.startswith("profile:"):
        raise HTTPException(400, "Selecione uma voz clonada do ElevenLabs")
    if sound not in ("classic", "none"):
        raise HTTPException(400, "Efeito sonoro inválido")
    if not 0 <= volume <= 100:
        raise HTTPException(400, "O volume deve estar entre 0 e 100")
    if not isinstance(template, str) or not template.strip() or len(template) > 1000:
        raise HTTPException(400, "O texto deve ter entre 1 e 1000 caracteres")
    if "{hora}" not in template:
        raise HTTPException(400, "O texto personalizado precisa conter o marcador {hora}")
    doc = {
        "business_id": business_id, "enabled": enabled, "voice": voice,
        "sound": sound, "volume": volume, "interval_songs": interval_songs,
        "announcement_template": template.strip(),
        "updated_at": now_iso(), "updated_by": user["id"],
    }
    await db.radio_clock_settings.update_one(
        {"business_id": business_id}, {"$set": doc, "$setOnInsert": {"created_at": now_iso()}},
        upsert=True,
    )
    return await get_radio_clock_config(business_id)


@router.get("/admin/radio-clock/status")
async def radio_clock_status(business_id: str, user=Depends(staff)):
    if not await db.businesses.find_one({"id": business_id}, {"_id": 1}):
        raise HTTPException(404, "Estabelecimento não encontrado")
    settings = await get_radio_clock_config(business_id)
    return {
        "business_id": business_id,
        "enabled": settings["enabled"],
        "voice": settings["voice"],
        "sound": settings["sound"],
        "volume": settings["volume"],
        "announcement_template": settings["announcement_template"],
        "interval_songs": settings["interval_songs"],
        "timezone": "America/Sao_Paulo",
        "schedule": "Antes dos blocos de anúncios, conforme intervalo de músicas",
    }


@router.post("/admin/radio-clock/test")
async def test_radio_clock(business_id: str, user=Depends(staff)):
    if not await db.businesses.find_one({"id": business_id}, {"_id": 1}):
        raise HTTPException(404, "Estabelecimento não encontrado")
    settings = await get_radio_clock_config(business_id)
    voice = settings["voice"]
    if not voice.startswith("profile:"):
        raise HTTPException(400, "Selecione e salve uma voz clonada do ElevenLabs para este estabelecimento.")
    business_name = await get_business_name(business_id)
    sample_target = local_now().replace(second=0, microsecond=0)
    text = clock_announcement_text(sample_target, settings["announcement_template"], business_name)
    try:
        result = await synthesize(text, voice, speed=1.0, pause_s=0.35)
        await record_usage(
            business_id, result["provider"], result["chars"], result["cost_usd"],
            user=user, kind="radio_clock_test",
        )
        return StreamingResponse(
            iter([result["audio"]]), media_type="audio/mpeg",
            headers={"Cache-Control": "no-store"},
        )
    except Exception as exc:
        raise HTTPException(503, f"Não foi possível gerar o teste de voz: {str(exc)[:300]}")
