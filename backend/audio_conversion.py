"""Normalize uploaded M4A audio to MP3 without persisting the source file."""
import io
import shutil
import subprocess
import tempfile
from pathlib import Path

from mutagen.mp3 import MP3
from mutagen.mp4 import MP4


class AudioNormalizationError(ValueError):
    """Raised when an uploaded audio file cannot safely be normalized."""


MAX_INPUT_BYTES = 30 * 1024 * 1024
MAX_OUTPUT_BYTES = 40 * 1024 * 1024
MIN_DURATION_SECONDS = 5
FFMPEG_TIMEOUT_SECONDS = 180
MIN_OUTPUT_BITRATE_KBPS = 96
OUTPUT_BITRATE_LADDER_KBPS = (192, 160, 128, 112, 96)
OUTPUT_SIZE_SAFETY_FACTOR = 0.90


def _tag_text(tags, key):
    try:
        value = tags.get(key)
        if isinstance(value, (list, tuple)):
            value = value[0] if value else ""
        return str(value).strip() if value is not None else ""
    except Exception:
        return ""


def _probe_duration(ffprobe, path):
    result = subprocess.run(
        [
            ffprobe, "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(path),
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=30,
        check=False,
    )
    if result.returncode != 0:
        raise AudioNormalizationError("Não foi possível identificar a duração do áudio.")
    try:
        duration = float(result.stdout.strip())
    except (TypeError, ValueError) as exc:
        raise AudioNormalizationError("Não foi possível identificar a duração do áudio.") from exc
    if duration <= 0:
        raise AudioNormalizationError("A duração identificada para o áudio é inválida.")
    return duration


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


def _select_output_bitrate(duration_seconds):
    """Choose the highest MP3 bitrate expected to fit the output size limit."""
    if duration_seconds <= 0:
        raise AudioNormalizationError("A duração identificada para o áudio é inválida.")
    # Reserve 10% for ID3 tags, encoder/container overhead and estimation variance.
    budget_bytes = MAX_OUTPUT_BYTES * OUTPUT_SIZE_SAFETY_FACTOR
    max_bitrate_kbps = (budget_bytes * 8) / duration_seconds / 1000
    for bitrate in OUTPUT_BITRATE_LADDER_KBPS:
        if bitrate <= max_bitrate_kbps:
            return bitrate
    raise AudioNormalizationError(
        "Áudio muito longo para o limite de 40 MB, mesmo na qualidade mínima de 96 kbps."
    )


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
    except Exception as exc:
        raise AudioNormalizationError("Arquivo M4A inválido ou corrompido.") from exc

    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg:
        raise AudioNormalizationError("Conversão indisponível: FFmpeg não está instalado no servidor.")
    if not ffprobe:
        raise AudioNormalizationError("Conversão indisponível: FFprobe não está instalado no servidor.")

    try:
        with tempfile.TemporaryDirectory(prefix="markimagem-audio-") as temp_dir:
            source_path = Path(temp_dir) / "source.m4a"
            output_path = Path(temp_dir) / "playback.mp3"
            source_path.write_bytes(data)

            # MP4/M4A containers can require seeking; use regular temporary
            # files instead of streaming the container through pipe:0.
            source_duration = _probe_duration(ffprobe, source_path)
            if source_duration < MIN_DURATION_SECONDS:
                raise AudioNormalizationError("O áudio deve ter pelo menos 5 segundos.")

            output_bitrate = _select_output_bitrate(source_duration)
            result = subprocess.run(
                [
                    ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                    "-i", str(source_path), "-map", "0:a:0", "-vn", "-map_metadata", "0",
                    "-codec:a", "libmp3lame", "-b:a", f"{output_bitrate}k", "-id3v2_version", "3",
                    str(output_path),
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=FFMPEG_TIMEOUT_SECONDS,
                check=False,
            )
            if result.returncode != 0 or not output_path.is_file():
                raise AudioNormalizationError("Falha ao converter o M4A para MP3.")
            output_size = output_path.stat().st_size
            if output_size <= 0:
                raise AudioNormalizationError("O conversor gerou um arquivo MP3 vazio.")
            if output_size > MAX_OUTPUT_BYTES:
                raise AudioNormalizationError("O MP3 convertido ultrapassa o limite permitido.")

            output_data = output_path.read_bytes()
            output_duration = _validate_mp3(output_data)
            if abs(output_duration - source_duration) > max(3.0, source_duration * 0.05):
                raise AudioNormalizationError("A duração do MP3 convertido não corresponde ao áudio original.")
    except AudioNormalizationError:
        raise
    except subprocess.TimeoutExpired as exc:
        raise AudioNormalizationError("Tempo limite excedido durante a conversão do M4A.") from exc
    except OSError as exc:
        raise AudioNormalizationError("Não foi possível executar o conversor de áudio.") from exc

    return {
        "data": output_data,
        "duration": output_duration,
        "converted": True,
        "bitrate_kbps": output_bitrate,
        "title": title,
        "artist": artist,
        "genre": genre,
        "cover_data": cover_data,
        "cover_mime": cover_mime,
    }
