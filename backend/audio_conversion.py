"""In-memory M4A to MP3 normalization. Original M4A is never persisted."""
import io
import shutil
import subprocess

from mutagen.mp3 import MP3
from mutagen.mp4 import MP4


class AudioNormalizationError(ValueError):
    """Raised when an uploaded audio file cannot safely be normalized."""


MAX_INPUT_BYTES = 30 * 1024 * 1024
MAX_OUTPUT_BYTES = 40 * 1024 * 1024
MIN_DURATION_SECONDS = 5
FFMPEG_TIMEOUT_SECONDS = 180


def _tag_text(tags, key):
    try:
        value = tags.get(key)
        if isinstance(value, (list, tuple)):
            value = value[0] if value else ""
        return str(value).strip() if value is not None else ""
    except Exception:
        return ""


def _validate_mp3(data):
    try:
        audio = MP3(io.BytesIO(data))
        duration = float(audio.info.length)
        if duration < MIN_DURATION_SECONDS:
            raise AudioNormalizationError("O áudio deve ter pelo menos 5 segundos.")
        return round(duration, 2)
    except AudioNormalizationError:
        raise
    except Exception as exc:
        raise AudioNormalizationError("Arquivo MP3 inválido ou corrompido.") from exc


def normalize_audio(data, filename):
    """Return MP3 bytes and metadata. Source bytes remain memory-only."""
    filename = (filename or "").lower()
    if len(data) > MAX_INPUT_BYTES:
        raise AudioNormalizationError("Arquivo maior que 30 MB.")

    if filename.endswith(".mp3"):
        return {
            "data": data,
            "duration": _validate_mp3(data),
            "converted": False,
            "title": "",
            "artist": "",
            "genre": "",
            "cover_data": None,
            "cover_mime": None,
        }

    if not filename.endswith(".m4a"):
        raise AudioNormalizationError("Formato não permitido (envie MP3 ou M4A).")

    try:
        source = MP4(io.BytesIO(data))
        source_duration = float(source.info.length)
        if source_duration < MIN_DURATION_SECONDS:
            raise AudioNormalizationError("O áudio deve ter pelo menos 5 segundos.")
        tags = source.tags or {}
        title = _tag_text(tags, "\xa9nam")
        artist = _tag_text(tags, "\xa9ART")
        genre = _tag_text(tags, "\xa9gen")
        cover_data = None
        cover_mime = None
        covers = tags.get("covr") or []
        if covers:
            cover_data = bytes(covers[0])
            cover_mime = "image/png" if cover_data.startswith(b"\x89PNG") else "image/jpeg"
    except AudioNormalizationError:
        raise
    except Exception as exc:
        raise AudioNormalizationError("Arquivo M4A inválido ou corrompido.") from exc

    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise AudioNormalizationError("Conversão indisponível: FFmpeg não está instalado no servidor.")

    try:
        result = subprocess.run(
            [
                ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error",
                "-i", "pipe:0", "-map", "0:a:0", "-vn", "-map_metadata", "0",
                "-codec:a", "libmp3lame", "-b:a", "192k", "-id3v2_version", "3",
                "-f", "mp3", "pipe:1",
            ],
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=FFMPEG_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise AudioNormalizationError("Tempo limite excedido durante a conversão do M4A.") from exc
    except OSError as exc:
        raise AudioNormalizationError("Não foi possível executar o conversor de áudio.") from exc

    if result.returncode != 0 or not result.stdout:
        raise AudioNormalizationError("Falha ao converter o M4A para MP3.")
    if len(result.stdout) > MAX_OUTPUT_BYTES:
        raise AudioNormalizationError("O MP3 convertido ultrapassa o limite permitido.")

    output_duration = _validate_mp3(result.stdout)
    if abs(output_duration - source_duration) > max(3.0, source_duration * 0.05):
        raise AudioNormalizationError("A duração do MP3 convertido não corresponde ao áudio original.")

    return {
        "data": result.stdout,
        "duration": output_duration,
        "converted": True,
        "title": title,
        "artist": artist,
        "genre": genre,
        "cover_data": cover_data,
        "cover_mime": cover_mime,
    }
