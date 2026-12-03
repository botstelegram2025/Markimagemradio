"""Continuous per-station PCM timeline and persistent MP3 encoder.

Every source is decoded to the same PCM format. A single FFmpeg encoder stays
alive across music, jingles and ads, so the public HTTP response never switches
between independently encoded MP3 files.
"""
import asyncio
import shutil
from typing import Awaitable, Callable

SAMPLE_RATE = 48_000
CHANNELS = 2
SAMPLE_WIDTH_BYTES = 2
PCM_BYTES_PER_SECOND = SAMPLE_RATE * CHANNELS * SAMPLE_WIDTH_BYTES
PCM_FRAME_SECONDS = 0.02
PCM_FRAME_BYTES = int(PCM_BYTES_PER_SECOND * PCM_FRAME_SECONDS)
MP3_BITRATE = "96k"
MP3_OUTPUT_READ_BYTES = 4 * 1024
SOURCE_LOUDNESS_FILTER = "loudnorm=I=-16:TP=-1.5:LRA=11"
AD_LOUDNESS_FILTER = SOURCE_LOUDNESS_FILTER


def advertisement_pcm_filters():
    """Bring ads to consistent broadcast loudness with a true-peak ceiling."""
    return AD_LOUDNESS_FILTER


def source_loudness_pcm_filters():
    """Normalize program material to -16 LUFS with a -1.5 dBTP ceiling."""
    return SOURCE_LOUDNESS_FILTER


def music_pcm_filters(duration_seconds):
    """Fade for one second from T-2s and stop immediately when the fade ends."""
    try:
        duration = float(duration_seconds)
    except (TypeError, ValueError):
        return None, None
    if duration <= 0:
        return None, None
    fade_start = max(0.0, duration - 2.0)
    fade_duration = min(1.0, duration - fade_start)
    if fade_duration <= 0:
        return None, None
    playback_duration = fade_start + fade_duration
    return (
        f"afade=t=out:st={fade_start:.3f}:d={fade_duration:.3f}",
        playback_duration,
    )


def ffmpeg_executable():
    return shutil.which("ffmpeg")


async def decode_to_pcm(audio_data: bytes, *, music=False, advertisement=False, duration_seconds=None, normalize=True) -> bytes:
    """Decode one source into canonical 48 kHz, stereo, signed 16-bit PCM."""
    ffmpeg = ffmpeg_executable()
    if not ffmpeg:
        raise RuntimeError("FFmpeg não está instalado; não é possível preparar o áudio PCM.")

    command = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", "pipe:0"]
    filters = [source_loudness_pcm_filters()] if normalize else []
    if music:
        audio_filter, playback_duration = music_pcm_filters(duration_seconds)
        if audio_filter:
            filters.append(audio_filter)
        if playback_duration:
            command += ["-t", f"{playback_duration:.3f}"]
    if filters:
        command += ["-af", ",".join(filters)]
    command += [
        "-vn", "-sn", "-dn", "-ac", str(CHANNELS), "-ar", str(SAMPLE_RATE),
        "-acodec", "pcm_s16le", "-f", "s16le", "pipe:1",
    ]
    process = await asyncio.create_subprocess_exec(
        *command,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        pcm, stderr = await process.communicate(input=audio_data)
    except asyncio.CancelledError:
        process.kill()
        await process.wait()
        raise
    if process.returncode != 0 or not pcm:
        message = stderr.decode("utf-8", errors="replace")[-1200:]
        raise RuntimeError(f"Falha ao decodificar áudio para PCM: {message}")
    # Drop incomplete PCM samples defensively.
    return pcm[: len(pcm) - (len(pcm) % (CHANNELS * SAMPLE_WIDTH_BYTES))]


class ContinuousMP3Encoder:
    """One persistent MP3 encoder for a station's entire live session."""

    def __init__(self, broadcast: Callable[[bytes], None]):
        self.broadcast = broadcast
        self.process = None
        self.reader_task = None
        self.closed = False
        self.failure = None

    async def start(self):
        if self.process is not None:
            return
        ffmpeg = ffmpeg_executable()
        if not ffmpeg:
            raise RuntimeError("FFmpeg não está instalado; não é possível iniciar a transmissão.")
        self.process = await asyncio.create_subprocess_exec(
            ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error",
            "-f", "s16le", "-ar", str(SAMPLE_RATE), "-ac", str(CHANNELS),
            "-i", "pipe:0", "-vn", "-c:a", "libmp3lame", "-b:a", MP3_BITRATE,
            "-ar", str(SAMPLE_RATE), "-ac", str(CHANNELS),
            "-flush_packets", "1", "-f", "mp3", "pipe:1",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        self.reader_task = asyncio.create_task(self._read_encoded_audio())

    async def _read_encoded_audio(self):
        try:
            while True:
                chunk = await self.process.stdout.read(MP3_OUTPUT_READ_BYTES)
                if not chunk:
                    break
                self.broadcast(chunk)
            return_code = await self.process.wait()
            if return_code and not self.closed:
                stderr = await self.process.stderr.read()
                self.failure = RuntimeError(
                    f"Codificador MP3 contínuo encerrou ({return_code}): "
                    f"{stderr.decode('utf-8', errors='replace')[-800:]}"
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.failure = exc

    async def _raise_encoder_failure(self, fallback=None):
        # Allow the stdout reader to collect FFmpeg's exit code and stderr.
        if self.reader_task is not None and not self.reader_task.done():
            try:
                await asyncio.wait_for(asyncio.shield(self.reader_task), timeout=2)
            except asyncio.TimeoutError:
                pass
        if self.failure is None:
            self.failure = fallback or RuntimeError("O processo FFmpeg encerrou sem informar o motivo.")
        raise RuntimeError(f"Codificador MP3 contínuo falhou: {self.failure}") from self.failure

    async def write_pcm(self, pcm: bytes, before_frame=None):
        """Write PCM on one continuous clock; optionally inject audio before source frames."""
        if self.process is None or self.closed:
            raise RuntimeError("Codificador MP3 contínuo não está ativo.")
        if self.failure:
            await self._raise_encoder_failure()
        stream = self.process.stdin
        loop = asyncio.get_running_loop()
        next_deadline = loop.time()

        async def write_frame(frame):
            nonlocal next_deadline
            if not frame:
                return
            try:
                stream.write(frame)
                await stream.drain()
            except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                await self._raise_encoder_failure(exc)
            next_deadline += len(frame) / PCM_BYTES_PER_SECOND
            await asyncio.sleep(max(0.0, next_deadline - loop.time()))
            if self.failure:
                await self._raise_encoder_failure()

        for offset in range(0, len(pcm), PCM_FRAME_BYTES):
            frame = pcm[offset:offset + PCM_FRAME_BYTES]
            if not frame:
                continue
            extra = b""
            if before_frame is not None:
                result = await before_frame(frame, loop.time())
                if isinstance(result, tuple):
                    frame, extra = result
                elif result is not None:
                    frame = result
            if extra:
                for extra_offset in range(0, len(extra), PCM_FRAME_BYTES):
                    await write_frame(extra[extra_offset:extra_offset + PCM_FRAME_BYTES])
            await write_frame(frame)

    async def close(self):
        if self.closed:
            return
        self.closed = True
        process = self.process
        self.process = None
        if process is not None:
            if process.stdin and not process.stdin.is_closing():
                process.stdin.close()
                try:
                    await asyncio.wait_for(process.stdin.wait_closed(), timeout=2)
                except (asyncio.TimeoutError, BrokenPipeError):
                    pass
            if process.returncode is None:
                try:
                    await asyncio.wait_for(process.wait(), timeout=3)
                except asyncio.TimeoutError:
                    process.kill()
                    await process.wait()
        if self.reader_task is not None:
            try:
                await asyncio.wait_for(self.reader_task, timeout=2)
            except asyncio.TimeoutError:
                self.reader_task.cancel()
                await asyncio.gather(self.reader_task, return_exceptions=True)
            self.reader_task = None


def crossfade_pcm_frame(current_frame: bytes, next_frame: bytes, frame_index: int, total_frames: int):
    """Blend one PCM frame using its position in the complete crossfade window."""
    import struct
    if not current_frame or not next_frame or len(current_frame) != len(next_frame):
        return current_frame
    if total_frames <= 0:
        return current_frame
    samples_per_frame = len(current_frame) // SAMPLE_WIDTH_BYTES
    left = struct.unpack("<" + "h" * samples_per_frame, current_frame)
    right = struct.unpack("<" + "h" * samples_per_frame, next_frame)
    total_samples = samples_per_frame * total_frames
    denominator = max(1, total_samples - 1)
    start_sample = max(0, frame_index) * samples_per_frame
    mixed = []
    for index, (a, b) in enumerate(zip(left, right)):
        progress = min(1.0, (start_sample + index) / denominator)
        value = round(a * (1.0 - progress) + b * progress)
        mixed.append(max(-32768, min(32767, value)))
    return struct.pack("<" + "h" * samples_per_frame, *mixed)


def crossfade_pcm(current_pcm: bytes, next_pcm: bytes, duration_seconds: float):
    """Blend the tail of one PCM source with the head of the next."""
    import struct
    if not current_pcm or not next_pcm:
        return current_pcm or b"", next_pcm or b""
    try:
        duration = max(0.0, float(duration_seconds))
    except (TypeError, ValueError):
        duration = 0.0
    overlap_bytes = int(duration * PCM_BYTES_PER_SECOND)
    overlap_bytes -= overlap_bytes % PCM_FRAME_BYTES
    overlap_bytes = min(overlap_bytes, len(current_pcm) - len(current_pcm) % PCM_FRAME_BYTES, len(next_pcm) - len(next_pcm) % PCM_FRAME_BYTES)
    if overlap_bytes <= 0:
        return current_pcm, next_pcm
    count = overlap_bytes // SAMPLE_WIDTH_BYTES
    left = struct.unpack("<" + "h" * count, current_pcm[-overlap_bytes:])
    right = struct.unpack("<" + "h" * count, next_pcm[:overlap_bytes])
    denominator = max(1, count - 1)
    mixed = [max(-32768, min(32767, round(a * (1 - i / denominator) + b * (i / denominator)))) for i, (a, b) in enumerate(zip(left, right))]
    blended = struct.pack("<" + "h" * count, *mixed)
    return current_pcm[:-overlap_bytes] + blended, next_pcm[overlap_bytes:]
