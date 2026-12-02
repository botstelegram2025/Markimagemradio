"""Pure helpers for the MarkImagem spoken clock; safe to unit-test without app services."""
import math
import struct
from datetime import timedelta

from continuous_audio import SAMPLE_RATE


def next_clock_boundary(dt):
    """Return the next Brasília half-hour boundary strictly after dt."""
    base = dt.replace(second=0, microsecond=0)
    if dt.minute < 30:
        target = base.replace(minute=30)
    else:
        target = base.replace(minute=0) + timedelta(hours=1)
    if target <= dt:
        target += timedelta(minutes=30)
    return target


def clock_time_text(target):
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
    return time_text


def clock_announcement_text(target, template=None, business_name="MarkImagem Rádio"):
    time_text = clock_time_text(target)
    if template:
        return template.replace("{nome_estabelecimento}", business_name).replace("{hora}", time_text)
    verb = "é" if target.minute == 0 and target.hour in (0, 1, 12) else "são"
    return (
        f"Atenção! Está na hora certa na {business_name}. "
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



def should_insert_clock_before_break(songs_completed, interval_songs, enabled, has_ad_break, voice_ready):
    """Only enqueue the clock at a real commercial break after the configured songs."""
    try:
        interval = max(1, min(50, int(interval_songs)))
        completed = max(0, int(songs_completed))
    except (TypeError, ValueError):
        return False
    return bool(enabled and voice_ready and has_ad_break and completed >= interval)
