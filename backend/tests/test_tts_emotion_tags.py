from tts import apply_pauses, strip_emotion_tags, translate_emotion_tags


def test_translates_radio_emotion_markers():
    text = "[ABERTURA FORTE] Atenção! [ANIMADO] Oferta especial! [PAUSA CURTA] Aproveite!"
    translated, detected = translate_emotion_tags(text)

    assert detected is True
    assert "[ABERTURA FORTE]" not in translated
    assert "[excited] [shouts]" in translated
    assert "[excited]" in translated
    assert "[short pause]" in translated


def test_preserves_unrecognized_bracket_text():
    text = "[MARCAÇÃO PERSONALIZADA] Atenção!"
    translated, detected = translate_emotion_tags(text)

    assert detected is False
    assert translated == text


def test_v4_pauses_do_not_insert_ssml():
    result = apply_pauses("Atenção! Aproveite.", 0.5, "elevenlabs_audio_tags")

    assert "<break" not in result
    assert "..." in result

def test_strips_emotion_markers_for_openai_fallback():
    text = "[ABERTURA FORTE] Atenção! [ANIMADO] Oferta especial!"
    clean = strip_emotion_tags(text)

    assert "[ABERTURA FORTE]" not in clean
    assert "[ANIMADO]" not in clean
    assert "Atenção!" in clean
    assert "Oferta especial!" in clean
