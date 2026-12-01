"""Clock announcements inserted into the server-side radio timeline."""
import asyncio
import hashlib
import math
import struct
from datetime import timedelta

from core import db, local_now, now_iso, new_id, get_settings, store_file, read_file, log_error
from continuous_audio import decode_to_pcm, PCM_BYTES_PER_SECOND, PCM_FRAME_BYTES, SAMPLE_RATE
from tts import synthesize, record_usage
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from core import require_roles, STAFF

router = APIRouter()
staff = require_roles(*STAFF)

TEMPLATE_VERSION = "markimagem-clock-v1"
FADE_SECONDS = 1.5
PREPARE_AHEAD_SECONDS = 300


def next_clock_boundary(dt):
    """Return the next Brasília half-hour boundary strictly after dt."""
    base = dt.replace(second=0, microsecond=0)
    if dt.minute < 30:
        target = base.replace(minute=30)
    else:
        target = (base.replace(minute=0) + timedelta(hours=1))
    if target <= dt:
        target += timedelta(minutes=30)
    return target


def clock_announcement_text(target):
    from num2words import num2words
    minute = num2words(target.minute, lang="pt_BR")
    if target.hour == 0:
        hour_text = "meia-noite"
    elif target.hour == 12:
        hour_text = "meio-dia"
    elif target.hour == 1:
        hour_text = "uma hora"
    else:
        hour_text = f"{num2words(target.hour, lang='pt_BR')} horas"

    if target.minute == 0:
        time_text = hour_text
    else:
        time_text = f"{hour_text} e {minute} minutos"
    verb = "é" if target.minute == 0 and target.hour in (0, 1, 12) else "são"
    return (
        "Atenção! Está na hora certa na MarkImagem Rádio. "
        f"Agora {verb} exatamente {time_text}!"
    )


def classic_tick_pcm(volume=25):
    """Generate a soft, two-second classic tick-tock cue in canonical PCM."""
    volume = max(0, min(100, int(volume)))
    total_frames = SAMPLE_RATE * 2
    samples = [0] * (total_frames * 2)
    amplitude = int(32767 * (volume / 100.0) * 0.45)
    pulse_samples = int(SAMPLE_RATE * 0.045)
    for pulse_index, start in enumerate((0, SAMPLE_RATE // 2, SAMPLE_RATE, SAMPLE_RATE + SAMPLE_RATE // 2)):
        frequency = 2300 if pulse_index % 2 == 0 else 1750
        for i in range(pulse_samples):
            envelope = math.exp(-i / (SAMPLE_RATE * 0.010))
            value = int(amplitude * envelope * math.sin(2 * math.pi * frequency * i / SAMPLE_RATE))
            pos = (start + i) * 2
            if pos + 1 < len(samples):
                samples[pos] = value
                samples[pos + 1] = value
    return struct.pack("<" + "h" * len(samples), *samples)


def scale_pcm(data, gain):
    if gain >= 0.999:
        return data
    if gain <= 0:
        return bytes(len(data))
    usable = len(data) - (len(data) % 2)
    values = struct.unpack("<" + "h" * (usable // 2), data[:usable])
    scaled = struct.pack("<" + "h" * len(values), *(int(value * gain) for value in values))
    return scaled + data[usable:]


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
            settings = await get_settings()
            if not settings.get("radio_clock_enabled"):
                return None
            voice = (settings.get("radio_clock_voice") or "").strip()
            if not voice.startswith("profile:"):
                # Never silently fall back to a generic voice for the station clock.
                return None
            volume = max(0, min(100, int(settings.get("radio_clock_volume", 25))))
            sound = settings.get("radio_clock_sound", "classic")
            cache_key = hashlib.sha256(
                f"{self.business_id}|{target.isoformat()}|{voice}|{TEMPLATE_VERSION}".encode()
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
                text = clock_announcement_text(target)
                result = await synthesize(text, voice, speed=1.0, pause_s=0.35)
                speech_mp3 = result["audio"]
                stored = await store_file(
                    "radio_clock_audio", speech_mp3, "audio/mpeg", "mp3",
                    f"relogio-falado-{target.strftime('%Y%m%d-%H%M')}.mp3",
                    self.business_id, None,
                )
                await db.radio_clock_cache.update_one(
                    {"cache_key": cache_key},
                    {"$setOnInsert": {
                        "id": new_id(), "cache_key": cache_key, "business_id": self.business_id,
                        "target_at": target.isoformat(), "voice": voice, "file_id": stored["id"],
                        "template_version": TEMPLATE_VERSION, "created_at": now_iso(),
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
                self.prepared_pcm = self.preparing.result()
            except Exception:
                self.prepared_pcm = None
            self.preparing = None

        if self.target is None:
            self.target = next_clock_boundary(local_now())
            self._start_preparation()

        remaining = (self.target - local_now()).total_seconds()

        # Start preparing the following clock well before its scheduled boundary.
        if remaining <= PREPARE_AHEAD_SECONDS and self.preparing is None and self.prepared_pcm is None:
            self._start_preparation()

        if remaining < -0.10:
            # The exact boundary was missed (for example, an advert was on air).
            # Do not announce late; move safely to the next half-hour.
            self.target = next_clock_boundary(local_now())
            self.prepared_pcm = None
            self.preparing = None
            self.attempted_target = None
            self._start_preparation()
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
            self._start_preparation()
            return faded, extra

        if self.fade_in_until and monotonic_now < self.fade_in_until:
            elapsed = max(0.0, FADE_SECONDS - (self.fade_in_until - monotonic_now))
            return scale_pcm(frame, min(1.0, elapsed / FADE_SECONDS)), b""
        return frame, b""


@router.get("/admin/radio-clock/status")
async def radio_clock_status(user=Depends(staff)):
    settings = await get_settings()
    voice = settings.get("radio_clock_voice") or ""
    return {
        "enabled": bool(settings.get("radio_clock_enabled")),
        "voice": voice,
        "sound": settings.get("radio_clock_sound", "classic"),
        "volume": int(settings.get("radio_clock_volume", 25)),
        "next_boundary": next_clock_boundary(local_now()).isoformat(),
        "timezone": "America/Sao_Paulo",
        "schedule": "00 e 30 minutos",
    }


@router.post("/admin/radio-clock/test")
async def test_radio_clock(user=Depends(staff)):
    settings = await get_settings()
    voice = (settings.get("radio_clock_voice") or "").strip()
    if not voice.startswith("profile:"):
        raise HTTPException(400, "Selecione uma voz clonada do ElevenLabs nas configurações do relógio.")
    try:
        result = await synthesize(
            "Atenção! Este é um teste do relógio falado da MarkImagem Rádio.",
            voice, speed=1.0, pause_s=0.35,
        )
        await record_usage(
            None, result["provider"], result["chars"], result["cost_usd"],
            user=user, kind="radio_clock_test",
        )
        return StreamingResponse(
            iter([result["audio"]]), media_type="audio/mpeg",
            headers={"Cache-Control": "no-store"},
        )
    except Exception as exc:
        raise HTTPException(503, f"Não foi possível gerar o teste de voz: {str(exc)[:300]}")
