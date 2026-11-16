from tts import apply_pauses, strip_emotion_tags, translate_emotion_tags


def test_preserves_any_free_form_audio_tag_and_selects_tagged_path():
    text = "[ABERTURA] [TOM ALEGRE] [RITMO ACELERADO] Oferta especial!"
    translated, detected = translate_emotion_tags(text)
    assert detected is True
    assert translated == text


def test_unknown_bracketed_direction_is_not_spoken_by_openai():
    text = "[RITMO ACELERADO] Oferta especial! [ÊNFASE NOS PREÇOS]"
    clean = strip_emotion_tags(text)
    assert "RITMO ACELERADO" not in clean
    assert "ÊNFASE NOS PREÇOS" not in clean
    assert "Oferta especial!" in clean


def test_ordinary_text_has_no_audio_tags():
    translated, detected = translate_emotion_tags("Atenção, clientes! Oferta especial!")
    assert detected is False
    assert translated == "Atenção, clientes! Oferta especial!"


def test_v4_pauses_do_not_insert_ssml():
    result = apply_pauses("Atenção! Aproveite.", 0.5, "elevenlabs_audio_tags")
    assert "<break" not in result
    assert "..." in result

