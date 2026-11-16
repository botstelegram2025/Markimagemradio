import io
import re
from datetime import datetime

from mutagen.mp3 import MP3
from num2words import num2words

from core import db, NOID, get_settings, now_iso, new_id

MONTHS = ["janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho", "agosto", "setembro",
          "outubro", "novembro", "dezembro"]
OPENAI_VOICES = ["onyx", "echo", "ash", "sage", "nova", "coral", "shimmer", "alloy", "fable"]
COST_PER_1K = {"openai:tts-1": 0.015, "openai:tts-1-hd": 0.03, "elevenlabs": 0.30}


def _w(n: int) -> str:
    return num2words(n, lang="pt_BR")


def _price(m):
    reais = int(m.group(1).replace(".", ""))
    cents = int(m.group(2)) if m.group(2) else 0
    parts = []
    if reais:
        parts.append(f"{_w(reais)} {'real' if reais == 1 else 'reais'}")
    if cents:
        parts.append(f"{_w(cents)} {'centavo' if cents == 1 else 'centavos'}")
    return " e ".join(parts) or "zero reais"


def _date(m):
    d, mo = int(m.group(1)), int(m.group(2))
    if not (1 <= d <= 31 and 1 <= mo <= 12):
        return m.group(0)
    return f"{'primeiro' if d == 1 else _w(d)} de {MONTHS[mo - 1]}"


# Portuguese production cues are editor-friendly aliases. ElevenLabs receives
# concise delivery instructions in its v4 Audio Tags format, never the labels
# themselves (which some voices may otherwise pronounce).
PORTUGUESE_AUDIO_TAGS = {
    "ABERTURA": "[confident, emphatic announcer delivery]",
    "ABERTURA FORTE": "[confident, emphatic announcer delivery]",
    "ALEGRE": "[happy]",
    "TOM ALEGRE": "[happy]",
    "ALEGRE E ANIMADO": "[excited]",
    "ANIMADO": "[excited]",
    "ANIMADA": "[excited]",
    "TOM FORTE": "[strong, projected announcer voice]",
    "VIBRANTE": "[energetic, upbeat announcer delivery]",
    "RITMO ACELERADO": "[energetic, upbeat announcer delivery]",
    "SURPRESA": "[surprised]",
    "FECHAMENTO MARCANTE": "[confident, emphatic announcer delivery]",
    "ÊNFASE NOS PREÇOS": "[clear, emphatic announcer delivery]",
    "TOM DE URGÊNCIA": "[urgent, energetic delivery]",
    "TOM CALMO": "[calm, clear delivery]",
    "SORRINDO": "[warm, friendly delivery]",
}
PAUSE_AUDIO_TAGS = {"PAUSA CURTA", "PAUSA"}
ELEVEN_V4_AUDIO_TAGS = {
    "excited",
    "happy",
    "surprised",
    "curious",
    "whispers",
    "shouts",
    "laughing",
    "clears throat",
    "sighs",
    "confident, emphatic announcer delivery",
    "strong, projected announcer voice",
    "energetic, upbeat announcer delivery",
    "clear, emphatic announcer delivery",
    "urgent, energetic delivery",
    "warm, friendly delivery",
    "calm, clear delivery",
    # Backward compatibility with already-saved scripts.
    "cheerful, upbeat delivery",
    "confident, emphatic delivery",
    "projected, authoritative delivery",
    "energetic, fast-paced delivery",
    "surprised, delighted delivery",
    "clear, emphatic delivery",
    "urgent, energetic delivery",
    "whispering",
    "shouting",
    "laughs",
}



def translate_emotion_tags(text: str):
    """Translate known Portuguese cues and keep only approved ElevenLabs v4 tags."""
    detected = False

    def replace_tag(match):
        nonlocal detected
        raw = match.group(1).strip()
        key = re.sub(r"\s+", " ", raw).upper()
        if key in PAUSE_AUDIO_TAGS:
            return " ... "
        translated = PORTUGUESE_AUDIO_TAGS.get(key)
        if translated is None:
            normalized = re.sub(r"\s+", " ", raw).lower()
            if normalized not in ELEVEN_V4_AUDIO_TAGS:
                # Unknown bracketed text is an editorial note, not spoken copy.
                return ""
            translated = f"[{normalized}]"
        detected = True
        return translated

    value = re.sub(r"\[([^\]\n]{1,120})\]", replace_tag, text or "")
    value = re.sub(r"[ \t]{2,}", " ", value)
    value = re.sub(r"\s+([,.!?])", r"\1", value)
    return value.strip(), detected


def strip_emotion_tags(text: str):
    """Remove all bracketed directions so unsupported providers never speak them."""
    clean = re.sub(r"\[[^\]\n]{1,120}\]", "", text or "")
    return re.sub(r"\s{2,}", " ", clean).strip()


def normalize_text(text: str, pronunciations: list, speak_prices=True, speak_dates=True) -> str:
    t = text
    for p in pronunciations or []:
        term, say = (p.get("term") or "").strip(), (p.get("say") or "").strip()
        if term and say:
            t = re.sub(rf"(?<!\w){re.escape(term)}(?!\w)", say, t, flags=re.IGNORECASE)
    if speak_prices:
        t = re.sub(r"R\$\s?(\d{1,3}(?:\.\d{3})+|\d+)(?:,(\d{2}))?", _price, t)
        t = re.sub(r"(\d+)\s?%", lambda m: f"{_w(int(m.group(1)))} por cento", t)
        t = re.sub(r"(\d+)\s?kg\b", lambda m: f"{_w(int(m.group(1)))} {'quilo' if m.group(1) == '1' else 'quilos'}", t)
    if speak_dates:
        t = re.sub(r"\b(\d{1,2})/(\d{1,2})(?:/\d{2,4})?\b", _date, t)
    return t


def apply_pauses(text: str, pause_s: float, provider: str) -> str:
    if pause_s <= 0:
        return text
    # Eleven v3/v4 não aceitam SSML break tags; use pontuação para sugerir a pausa.
    if provider == "elevenlabs_audio_tags":
        return re.sub(r"([.!?])\s+", r"\1 ... ", text.strip())
    sep = f' <break time="{min(pause_s, 3):.1f}s" /> ' if provider == "elevenlabs" else " ... "
    return re.sub(r"([.!?])\s+", r"\1" + sep, text.strip())

def estimate_duration(text: str, speed: float = 1.0, pause_s: float = 0) -> float:
    words = len(text.split())
    sentences = max(1, len(re.findall(r"[.!?]", text)))
    return round(words / 2.6 / max(speed, 0.5) + sentences * pause_s, 1)


def mp3_duration(data: bytes) -> float:
    try:
        return round(MP3(io.BytesIO(data)).info.length, 2)
    except Exception:
        return 0.0


async def voice_options():
    opts = []
    profiles = await db.voice_profiles.find({"deleted": {"$ne": True}}, NOID).to_list(100)
    for p in profiles:
        opts.append({"id": f"profile:{p['id']}", "label": f"Minha Voz MarkImagem — {p['name']}",
                     "provider": "elevenlabs", "provisional": False, "ready": bool(p.get("elevenlabs_voice_id"))})
    for v in OPENAI_VOICES:
        opts.append({"id": f"openai:{v}", "label": f"PROVISÓRIA — voz genérica {v} (OpenAI)", "provider": "openai",
                     "provisional": True, "ready": True})
    return opts


async def synthesize(text: str, voice: str, speed: float = 1.0, pause_s: float = 0.4, stability: float = 0.5,
                     style: float = 0.2, pronunciations=None, speak_prices=True, speak_dates=True):
    """Returns dict(audio, provider, chars, cost_usd, provisional, final_text)."""
    s = await get_settings(secrets=True)
    translated, has_emotion_tags = translate_emotion_tags(text)
    if voice.startswith("profile:"):
        norm = normalize_text(translated, pronunciations or [], speak_prices, speak_dates)
        prof = await db.voice_profiles.find_one({"id": voice.split(":", 1)[1]}, NOID)
        if not prof or not prof.get("elevenlabs_voice_id"):
            raise ValueError("A voz personalizada ainda não foi clonada. Envie amostras e clique em 'Criar voz clonada'.")
        if not s["elevenlabs_api_key"]:
            raise ValueError("Clonagem de voz não configurada: informe a chave ElevenLabs em Configurações.")
        from elevenlabs.client import AsyncElevenLabs
        from elevenlabs import VoiceSettings
        # Audio Tags are supported by Eleven v4/v3. Use v4 whenever a valid
        # delivery tag exists; otherwise preserve the configured model.
        model_id = "eleven_v4" if has_emotion_tags else s["elevenlabs_model"]
        supports_audio_tags = model_id in {"eleven_v4", "eleven_v3"}
        final = apply_pauses(norm, pause_s, "elevenlabs_audio_tags" if supports_audio_tags else "elevenlabs")
        cli = AsyncElevenLabs(api_key=s["elevenlabs_api_key"], timeout=60)
        # Eleven v4/v3 accept stability and similarity only. Sending style/speed
        # settings to these models can cause invalid requests or be ignored.
        if supports_audio_tags:
            # Tags expressivas funcionam melhor com estabilidade mais baixa.
            # Mantém o valor definido pelo usuário quando já for mais baixo.
            expressive_stability = min(float(stability), 0.4) if has_emotion_tags else float(stability)
            vs = VoiceSettings(stability=expressive_stability, similarity_boost=0.75)
        else:
            vs = VoiceSettings(stability=stability, similarity_boost=0.85, style=style,
                               use_speaker_boost=True, speed=max(0.7, min(1.2, speed)))
        audio = b""
        async for chunk in cli.text_to_speech.convert(voice_id=prof["elevenlabs_voice_id"], text=final,
                                                      model_id=model_id, voice_settings=vs,
                                                      output_format="mp3_44100_128"):
            audio += chunk
        return {"audio": audio, "provider": f"elevenlabs:{model_id}", "chars": len(final), "provisional": False,
                "cost_usd": round(len(final) / 1000 * COST_PER_1K["elevenlabs"], 4), "final_text": final}
    # A voz OpenAI não interpreta Audio Tags; remova os marcadores para que não sejam lidos.
    norm = normalize_text(strip_emotion_tags(text), pronunciations or [], speak_prices, speak_dates)
    from openai import AsyncOpenAI
    vname = voice.split(":", 1)[1] if ":" in voice else "onyx"
    if vname not in OPENAI_VOICES:
        vname = "onyx"
    api_key = (s.get("openai_api_key") or "").strip()
    if not api_key:
        raise ValueError("Geração de voz não configurada: informe a chave da OpenAI em Configurações.")
    final = apply_pauses(norm, pause_s, "openai")
    model = s.get("openai_tts_model") or "tts-1"
    cli = AsyncOpenAI(api_key=api_key, timeout=60)
    response = await cli.audio.speech.create(
        model=model, voice=vname, input=final[:4000],
        speed=max(0.5, min(2.0, speed)), response_format="mp3"
    )
    audio = response.content
    return {"audio": audio, "provider": f"openai:{model}", "chars": len(final), "provisional": True,
            "cost_usd": round(len(final) / 1000 * COST_PER_1K.get(f"openai:{model}", 0.03), 4), "final_text": final}


async def record_usage(business_id, provider, chars, cost_usd, ad_id=None, user=None, kind="tts"):
    await db.tts_usage.insert_one({"id": new_id(), "business_id": business_id, "provider": provider, "chars": chars,
                                   "cost_usd": cost_usd, "ad_id": ad_id, "kind": kind,
                                   "user_id": (user or {}).get("id"), "month": datetime.now().strftime("%Y-%m"),
                                   "created_at": now_iso()})
