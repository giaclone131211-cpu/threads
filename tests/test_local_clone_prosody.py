from __future__ import annotations

from core.tts import TTS_PROSODY_PRESETS, prepare_local_clone_text


def test_balanced_expressive_preset_keeps_context_and_sampling_stable():
    preset = TTS_PROSODY_PRESETS["expressive"]
    assert preset == {
        "temperature": 0.84,
        "top_k": 30,
        "top_p": 0.95,
        "max_chars": 224,
        "repetition_penalty": 1.2,
    }


def test_clone_speech_text_adds_only_missing_terminal_punctuation():
    assert prepare_local_clone_text("Xin chào Việt Nam") == "Xin chào Việt Nam."
    assert prepare_local_clone_text("Bạn khỏe không?") == "Bạn khỏe không?"
    assert prepare_local_clone_text("Tuyệt vời!") == "Tuyệt vời!"
    assert prepare_local_clone_text("Anh ấy nói: \"xin chào\"") == "Anh ấy nói: \"xin chào.\""


def test_clone_speech_text_preserves_paragraph_breaks_and_wording():
    source = "Đây là câu đầu\n\nĐây là câu thứ hai.  "
    assert prepare_local_clone_text(source) == "Đây là câu đầu.\n\nĐây là câu thứ hai."
    assert prepare_local_clone_text("Xin chào , bạn") == "Xin chào, bạn."
