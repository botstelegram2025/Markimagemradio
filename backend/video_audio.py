"""Safe extraction of an MP3 audio track from an uploaded video.

The server must provide FFmpeg and FFprobe executables.
"""
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

VIDEO_EXTENSIONS = {
    ".mp4", ".mov", ".m4v", ".avi", ".mkv", ".webm",
    ".mpeg", ".mpg", ".3gp", ".wmv",
}
MAX_VIDEO_BYTES = 200 * 1024 * 1024
MAX_VIDEO_DURATION_SECONDS = 10 * 60


class FFmpegUnavailableError(RuntimeError):
    """Raised when FFmpeg or FFprobe is not installed on the host."""


def extract_mp3_from_video(data: bytes, filename: str) -> bytes:
    """Extract the first audio stream and return it as an MP3 byte string."""
    suffix = Path(filename or "").suffix.lower()
    if suffix not in VIDEO_EXTENSIONS:
        allowed = ", ".join(sorted(VIDEO_EXTENSIONS))
        raise ValueError(f"Formato de vídeo não permitido. Formatos aceitos: {allowed}.")
    if not data:
        raise ValueError("O arquivo de vídeo está vazio.")
    if len(data) > MAX_VIDEO_BYTES:
        raise ValueError("O vídeo ultrapassa o limite de 200 MB.")

    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise FFmpegUnavailableError(
            "O conversor de vídeo ainda não está instalado no servidor. Instale o pacote FFmpeg."
        )

    with tempfile.TemporaryDirectory(prefix="markimagem-video-") as temp_dir:
        source = Path(temp_dir) / f"source{suffix}"
        target = Path(temp_dir) / "audio.mp3"
        source.write_bytes(data)

        try:
            probe = subprocess.run(
                [
                    ffprobe, "-v", "error",
                    "-show_entries", "format=duration:stream=codec_type,duration",
                    "-of", "json", str(source),
                ],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("Não foi possível analisar o vídeo dentro do tempo permitido.") from exc
        except OSError as exc:
            raise FFmpegUnavailableError("Não foi possível executar o FFprobe no servidor.") from exc

        if probe.returncode != 0:
            raise ValueError("O vídeo é inválido, está corrompido ou usa um formato não suportado.")

        try:
            metadata = json.loads(probe.stdout or "{}")
        except (TypeError, json.JSONDecodeError) as exc:
            raise ValueError("Não foi possível ler as informações do vídeo.") from exc

        streams = metadata.get("streams") or []
        audio_streams = [stream for stream in streams if stream.get("codec_type") == "audio"]
        if not audio_streams:
            raise ValueError("O vídeo não possui uma faixa de áudio para extrair.")

        raw_duration = (metadata.get("format") or {}).get("duration")
        if raw_duration is None:
            raw_duration = audio_streams[0].get("duration")
        try:
            duration = float(raw_duration)
        except (TypeError, ValueError) as exc:
            raise ValueError("Não foi possível identificar a duração do vídeo.") from exc

        if duration <= 0:
            raise ValueError("A duração do vídeo é inválida.")
        if duration > MAX_VIDEO_DURATION_SECONDS:
            raise ValueError("O vídeo deve ter no máximo 10 minutos.")

        try:
            converted = subprocess.run(
                [
                    ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                    "-i", str(source),
                    "-map", "0:a:0", "-vn", "-sn", "-dn",
                    "-ac", "2", "-ar", "44100", "-c:a", "libmp3lame",
                    "-b:a", "192k", "-map_metadata", "-1", "-threads", "2",
                    "-f", "mp3", str(target),
                ],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError("A conversão excedeu o tempo permitido. Tente um vídeo menor.") from exc
        except OSError as exc:
            raise FFmpegUnavailableError("Não foi possível executar o FFmpeg no servidor.") from exc

        if converted.returncode != 0 or not target.is_file():
            raise ValueError("Não foi possível extrair o áudio. Verifique se o vídeo está íntegro.")

        audio_data = target.read_bytes()
        if not audio_data:
            raise ValueError("A conversão não gerou um arquivo de áudio válido.")
        return audio_data
