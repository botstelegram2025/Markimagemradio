"""Clock announcements inserted into the server-side radio timeline."""
import asyncio
import hashlib
from datetime import timedelta

from core import db, local_now, now_iso, new_id, store_file, read_file, log_error
from continuous_audio import decode_to_pcm, PCM_BYTES_PER_SECOND
from radio_clock_policy import next_clock_boundary, clock_announcement_text, classic_tick_pcm, scale_pcm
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
    return {
        "business_id": business_id,
        "enabled": bool(row.get("enabled", False)),
        "voice": (row.get("voice") or "").strip(),
        "sound": row.get("sound", "classic"),
        "volume": max(0, min(100, int(row.get("volume", 25)))),
        "interval_songs": max(1, min(50, int(row.get("interval_songs", 3) or 3))),
        "announcement_template": row.get("announcement_template") or DEFAULT_ANNOUNCEMENT_TEMPLATE,
    }


async def get_business_name(business_id):
    business = await db.businesses.find_one({"id": business_id}, {"_id": 0, "name": 1}) or {}
    return business.get("name") or "seu estabelecimento"
async def prepare_radio_clock_pcm(business_id):
    """Gera a hora certa no instante em que a peça entra na programação."""
    settings = await get_radio_clock_config(business_id)
    if not settings["enabled"] or not settings["voice"].startswith("profile:"):
        return None
    target = local_now().replace(second=0, microsecond=0)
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


FADE_SECONDS = 1.5
PREPARE_AHEAD_SECONDS = 300



class RadioClockScheduler:
    """One idempotent half-hour clock scheduler per central radio broadcaster."""

    def __init__(self, business_id):
        self.business_id = business_id
        self.target = None
        self.preparing = None
        self.prepared_pcm = None
        self.prepared_key = None
        self.fade_in_until = 0.0
        self.started = False
        self.attempted_target = None
        self.fading_out_target = None
        self.retry_after = 0.0
        self.checked_target = None

    async def start(self):
        if self.started:
            return
        self.started = True
        self.target = next_clock_boundary(local_now())
        self._start_preparation()

    def _start_preparation(self):
        if self.target is None or self.attempted_target == self.target:
            return
        if self.preparing is None or self.preparing.done():
            self.attempted_target = self.target
            self.preparing = asyncio.create_task(self._prepare(self.target))

    async def _prepare(self, target):
        try:
            settings = await get_radio_clock_config(self.business_id)
            if not settings["enabled"]:
                return b""
            voice = settings["voice"]
            if not voice.startswith("profile:"):
                # Never silently fall back to a generic voice for the station clock.
                return b""
            volume = settings["volume"]
            sound = settings["sound"]
            business_name = await get_business_name(self.business_id)
            rendered_text = clock_announcement_text(target, settings["announcement_template"], business_name)
            cache_key = hashlib.sha256(
                f"{self.business_id}|{target.isoformat()}|{voice}|{TEMPLATE_VERSION}|{rendered_text}".encode()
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
                result = await synthesize(rendered_text, voice, speed=1.0, pause_s=0.35)
                speech_mp3 = result["audio"]
                stored = await store_file(
                    "radio_clock_audio", speech_mp3, "audio/mpeg", "mp3",
                    f"relogio-falado-{target.strftime('%Y%m%d-%H%M')}.mp3",
                    self.business_id, None,
                )
                await db.radio_clock_cache.update_one(
                    {"cache_key": cache_key},
                    {"$set": {
                        "business_id": self.business_id,
                        "target_at": target.isoformat(), "voice": voice, "file_id": stored["id"],
                        "template_version": TEMPLATE_VERSION, "updated_at": now_iso(),
                    }, "$setOnInsert": {
                        "id": new_id(), "cache_key": cache_key, "created_at": now_iso(),
                    }},
                    upsert=True,
                )
                await record_usage(
                    self.business_id, result["provider"], result["chars"], result["cost_usd"],
                    kind="radio_clock",
                )

            speech_pcm = await decode_to_pcm(speech_mp3)
            if not speech_pcm:
                raise RuntimeError("A locução do relógio gerou áudio PCM vazio.")
            cue = classic_tick_pcm(volume) if sound == "classic" and volume else b""
            return cue + speech_pcm
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await log_error(
                "radio_clock_prepare", f"{self.business_id}: {exc}",
                business_id=self.business_id,
            )
            return None

    async def before_frame(self, frame, monotonic_now):
        """Fade the current music, then inject the prepared clock without resetting the encoder."""
        if not self.started:
            await self.start()

        if self.preparing and self.preparing.done() and self.prepared_pcm is None:
            try:
                result = self.preparing.result()
                if result == b"":
                    # Disabled or no voice selected: re-check periodically so
                    # enabling the clock in the admin panel takes effect live.
                    self.attempted_target = None
                    self.retry_after = monotonic_now + 60.0
                else:
                    self.prepared_pcm = result
            except Exception:
                self.prepared_pcm = None
            self.preparing = None

        if self.target is None:
            self.target = next_clock_boundary(local_now())
            self._start_preparation()

        remaining = (self.target - local_now()).total_seconds()

        # Start preparing the following clock well before its scheduled boundary.
        if (
            remaining <= PREPARE_AHEAD_SECONDS
            and self.preparing is None
            and self.prepared_pcm is None
            and monotonic_now >= self.retry_after
        ):
            self._start_preparation()

        if remaining < -0.10:
            # The exact boundary was missed (for example, an advert was on air).
            # Do not announce late; move safely to the next half-hour.
            if self.preparing and not self.preparing.done():
                self.preparing.cancel()
            self.target = next_clock_boundary(local_now())
            self.prepared_pcm = None
            self.preparing = None
            self.attempted_target = None
            self.retry_after = 0.0
            self.checked_target = None
            self._start_preparation()
            return frame, b""

        if -0.10 <= remaining <= FADE_SECONDS and self.prepared_pcm and self.checked_target != self.target:
            latest_settings = await get_radio_clock_config(self.business_id)
            self.checked_target = self.target
            if not latest_settings["enabled"]:
                self.prepared_pcm = None
                return frame, b""

        if 0 < remaining <= FADE_SECONDS and self.prepared_pcm:
            self.fading_out_target = self.target
            return scale_pcm(frame, remaining / FADE_SECONDS), b""

        if -0.10 <= remaining <= 0 and self.prepared_pcm:
            faded = scale_pcm(frame, 0.0)
            event_key = f"{self.business_id}:{self.target.strftime('%Y-%m-%dT%H:%M')}"
            try:
                await db.radio_clock_runs.insert_one({
                    "event_key": event_key, "business_id": self.business_id,
                    "scheduled_at": self.target.isoformat(), "status": "broadcasting",
                    "created_at": now_iso(),
                })
            except Exception:
                # A prior process may already have announced this exact boundary.
                self.target = next_clock_boundary(self.target)
                self.prepared_pcm = None
                self.preparing = None
                self.attempted_target = None
                self.fading_out_target = None
                self.retry_after = 0.0
                self.checked_target = None
                self._start_preparation()
                return faded, b""

            extra = self.prepared_pcm
            self.prepared_pcm = None
            self.fade_in_until = monotonic_now + (len(extra) / PCM_BYTES_PER_SECOND) + FADE_SECONDS
            await db.radio_clock_runs.update_one(
                {"event_key": event_key},
                {"$set": {"status": "broadcasted", "finished_at": now_iso()}},
            )
            self.target = next_clock_boundary(self.target)
            self.preparing = None
            self.attempted_target = None
            self.fading_out_target = None
            self.retry_after = 0.0
            self.checked_target = None
            self._start_preparation()
            return faded, extra

        if self.fade_in_until and monotonic_now < self.fade_in_until:
            elapsed = max(0.0, FADE_SECONDS - (self.fade_in_until - monotonic_now))
            return scale_pcm(frame, min(1.0, elapsed / FADE_SECONDS)), b""
        return frame, b""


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
