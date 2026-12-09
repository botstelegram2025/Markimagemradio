"""Offline MP3 mixing for MarkImagem ad voiceovers and music beds."""
import io
import os
import subprocess
import tempfile

from imageio_ffmpeg import get_ffmpeg_exe
from mutagen.mp3 import MP3


def mix_mp3(voice_data: bytes, music_data: bytes, options: dict) -> bytes:
    """Mix a voice MP3 over a looped music bed with fades and volume ducking."""
    voice_duration = float(MP3(io.BytesIO(voice_data)).info.length)
    music_duration = float(MP3(io.BytesIO(music_data)).info.length)
    if voice_duration <= 0 or music_duration <= 0:
        raise ValueError("Não foi possível identificar a duração dos arquivos de áudio.")

    full_volume = max(0.0, min(1.0, float(options.get("music_volume", 0.8))))
    voice_volume = max(0.0, min(1.0, float(options.get("voice_music_volume", 0.18))))
    pre_roll = max(0.0, min(10.0, float(options.get("pre_roll_s", 1.0))))
    post_roll = max(0.0, min(10.0, float(options.get("post_roll_s", 2.0))))
    fade_in = max(0.0, min(10.0, float(options.get("fade_in_s", 1.0))))
    fade_out = max(0.0, min(10.0, float(options.get("fade_out_s", 1.5))))
    duck_in = max(0.0, min(5.0, float(options.get("duck_in_s", 0.6))))
    duck_out = max(0.0, min(5.0, float(options.get("duck_out_s", 0.8))))
    music_start = max(0.0, min(float(options.get("music_start_s", 0.0)), max(0.0, music_duration - 0.25)))

    duck_total = duck_in + duck_out
    if duck_total > voice_duration and duck_total:
        factor = voice_duration / duck_total
        duck_in *= factor
        duck_out *= factor

    total = pre_roll + voice_duration + post_roll
    voice_start = pre_roll
    voice_end = voice_start + voice_duration

    def n(value):
        return f"{value:.4f}"

    if duck_in > 0:
        lower_start = f"if(lt(t,{n(voice_start + duck_in)}),{n(full_volume)}+({n(voice_volume)}-{n(full_volume)})*(t-{n(voice_start)})/{n(duck_in)},{n(voice_volume)})"
    else:
        lower_start = n(voice_volume)
    if duck_out > 0:
        raise_start = voice_end - duck_out
        duck_expr = (
            f"if(lt(t,{n(voice_start)}),{n(full_volume)},"
            f"if(lt(t,{n(voice_start + duck_in)}),{lower_start},"
            f"if(lt(t,{n(raise_start)}),{n(voice_volume)},"
            f"if(lt(t,{n(voice_end)}),{n(voice_volume)}+({n(full_volume)}-{n(voice_volume)})*"
            f"(t-{n(raise_start)})/{n(duck_out)},{n(full_volume)}))))"
        )
    else:
        duck_expr = (
            f"if(lt(t,{n(voice_start)}),{n(full_volume)},"
            f"if(lt(t,{n(voice_start + duck_in)}),{lower_start},"
            f"if(lt(t,{n(voice_end)}),{n(voice_volume)},{n(full_volume)})))"
        )

    filters = [
        f"[0:a]atrim=duration={n(total)},asetpts=PTS-STARTPTS,volume='{duck_expr}':eval=frame"
    ]
    if fade_in > 0:
        filters[-1] += f",afade=t=in:st=0:d={n(min(fade_in, total))}"
    if fade_out > 0:
        fade_out = min(fade_out, total)
        filters[-1] += f",afade=t=out:st={n(max(0.0, total - fade_out))}:d={n(fade_out)}"
    filters[-1] += "[bed]"
    filters.append(f"[1:a]asetpts=PTS-STARTPTS,adelay={int(pre_roll * 1000)}:all=1[voice]")
    filters.append("[bed][voice]amix=inputs=2:duration=longest:dropout_transition=0:normalize=0,alimiter=limit=0.95[out]")
    filter_graph = ";".join(filters)

    with tempfile.TemporaryDirectory(prefix="markimagem-mix-") as temp_dir:
        music_path = os.path.join(temp_dir, "music.mp3")
        voice_path = os.path.join(temp_dir, "voice.mp3")
        output_path = os.path.join(temp_dir, "mixed.mp3")
        with open(music_path, "wb") as f:
            f.write(music_data)
        with open(voice_path, "wb") as f:
            f.write(voice_data)
        command = [
            get_ffmpeg_exe(), "-y", "-hide_banner", "-loglevel", "error",
            "-stream_loop", "-1", "-ss", n(music_start), "-i", music_path,
            "-i", voice_path, "-filter_complex", filter_graph, "-map", "[out]",
            "-t", n(total), "-c:a", "libmp3lame", "-b:a", "192k", output_path,
        ]
        result = subprocess.run(command, capture_output=True, text=True, timeout=180)
        if result.returncode != 0 or not os.path.exists(output_path):
            raise RuntimeError((result.stderr or "Falha no FFmpeg")[-1500:])
        with open(output_path, "rb") as f:
            return f.read()
