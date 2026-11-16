from tts import apply_pauses, strip_emotion_tags, translate_emotion_tags


def test_portuguese_editor_cues_are_translated_to_eleven_v4_audio_tags():
    text = (
        "[ABERTURA FORTE] [TOM ALEGRE] [RITMO ACELERADO] Oferta especial! "
        "[PAUSA CURTA] [FECHAMENTO MARCANTE]"
    )
    translated, detected = translate_emotion_tags(text)
    assert detected is True
    assert "[confident, emphatic announcer delivery]" in translated
    assert "[happy]" in translated
    assert "[energetic, upbeat announcer delivery]" in translated
    assert "[PAUSA CURTA]" not in translated
    assert "[FECHAMENTO MARCANTE]" not in translated
    assert "Oferta especial!" in translated


def test_supported_english_eleven_v4_tags_are_preserved():
    text = "[excited] Atenção, clientes! [warm, friendly delivery] Aproveite."
    translated, detected = translate_emotion_tags(text)
    assert detected is True
    assert translated == text


def test_unknown_bracketed_editor_notes_are_removed_not_narrated():
    text = "[RASCUNHO INTERNO] Oferta especial! [OBSERVAÇÃO DA PRODUÇÃO]"
    translated, detected = translate_emotion_tags(text)
    assert detected is False
    assert "[" not in translated
    assert "RASCUNHO INTERNO" not in translated
    assert "Oferta especial!" in translated


def test_pause_only_tag_becomes_punctuation_without_forcing_v4_audio_tag_mode():
    translated, detected = translate_emotion_tags("Atenção! [PAUSA CURTA] Aproveite.")
    assert detected is False
    assert "[PAUSA CURTA]" not in translated
    assert "..." in translated


def test_openai_strips_all_bracketed_directions():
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


def test_all_common_supermarket_emotion_aliases_are_translated():
    text = "[ALEGRE] [TOM FORTE] [VIBRANTE] [SURPRESA] [FECHAMENTO MARCANTE]"
    translated, detected = translate_emotion_tags(text)
    assert detected is True
    assert "[happy]" in translated
    assert "[strong, projected announcer voice]" in translated
    assert "[energetic, upbeat announcer delivery]" in translated
    assert "[surprised]" in translated
    assert "[confident, emphatic announcer delivery]" in translated


def test_old_saved_english_tags_remain_supported():
    text = "[cheerful, upbeat delivery] Atenção! [projected, authoritative delivery]"
    translated, detected = translate_emotion_tags(text)
    assert detected is True
    assert translated == text
