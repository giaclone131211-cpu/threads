from __future__ import annotations

import json
from pathlib import Path

import pytest

pytest.importorskip("flask")

from app import (
    DEFAULT_APP_SETTINGS, DEFAULT_LOCAL_VOICE_ID, _ensure_bundled_adam_voice_profile,
    _sanitize_app_settings,
)
from core.tts import VieNeuTTSService


def test_sample_a_is_bundled_as_default_and_preserves_existing_profiles(tmp_path):
    profile_dir = tmp_path / "voice_profiles"
    profile_dir.mkdir()
    original = {"version": 1, "profiles": [{"id": "my-existing-profile", "name": "Giọng riêng", "filename": "mine.wav"}]}
    (profile_dir / "profiles.json").write_text(json.dumps(original), encoding="utf-8")

    assert _ensure_bundled_adam_voice_profile(profile_dir) is True
    payload = json.loads((profile_dir / "profiles.json").read_text(encoding="utf-8"))
    ids = [item["id"] for item in payload["profiles"]]
    assert "my-existing-profile" in ids
    assert DEFAULT_LOCAL_VOICE_ID in ids
    assert (profile_dir / "adam_top_top_local_a.wav").is_file()

    service = VieNeuTTSService(tmp_path / "audio", voice_profiles_dir=profile_dir)
    try:
        profile = next(item for item in service.list_voice_profiles() if item["id"] == DEFAULT_LOCAL_VOICE_ID)
        assert profile["name"] == "Adam Tốp Tốp – Local A"
        assert profile["denoise"] is False
        assert 7.9 <= profile["duration_seconds"] <= 8.1
    finally:
        service._executor.shutdown(wait=True)


def test_new_install_defaults_to_the_preloaded_local_sample_a():
    assert DEFAULT_APP_SETTINGS["tts_provider"] == "local"
    assert DEFAULT_APP_SETTINGS["tts_voice"] == f"clone:{DEFAULT_LOCAL_VOICE_ID}"
    assert DEFAULT_APP_SETTINGS["tts_prosody_preset"] == "expressive"


def test_tts_prosody_setting_is_whitelisted_and_invalid_values_fall_back():
    assert _sanitize_app_settings({"tts_prosody_preset": "natural"})["tts_prosody_preset"] == "natural"
    assert _sanitize_app_settings({"tts_prosody_preset": "random"})["tts_prosody_preset"] == "expressive"
