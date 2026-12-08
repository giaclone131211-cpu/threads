from __future__ import annotations

from io import BytesIO
import wave

import pytest

pytest.importorskip("flask")
pytest.importorskip("soundfile")

from app import create_app
from core.tts import VieNeuTTSService


class _FakeLocalEngine:
    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def list_preset_voices(self):
        return [("Hải Đăng", "hai_dang")]

    def infer(self, text, voice=None, ref_audio=None, denoise=True, use_ref_codes=True, temperature=0.8):
        return {"text": text, "voice": voice, "ref_audio": ref_audio, "denoise": denoise,
                "use_ref_codes": use_ref_codes, "temperature": temperature}

    @staticmethod
    def save(audio, path):
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(48000)
            wav.writeframes(b"\0\0" * 480)


def _wav_bytes(seconds: int = 5) -> bytes:
    buffer = BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\x01\x00" * (16000 * seconds))
    return buffer.getvalue()


def test_local_voice_profile_upload_list_preview_and_delete(tmp_path):
    profile_dir = tmp_path / "voice_profiles"
    service = VieNeuTTSService(
        tmp_path / "audio",
        engine_factory=_FakeLocalEngine,
        voice_profiles_dir=profile_dir,
    )
    app = create_app({
        "TESTING": True,
        "VIENEU_TTS_SERVICE": service,
        "RANK_POSTS_FN": lambda *args, **kwargs: None,
        "SCRAPE_TOPIC_FN": lambda *args, **kwargs: [],
        "VOICE_PROFILES_DIR": profile_dir,
        "APP_SETTINGS_PATH": tmp_path / "settings.json",
        "ENV_FILE_PATH": tmp_path / ".env",
        "ABBREVIATIONS_PATH": tmp_path / "viet_tat.json",
        "CARD_OUTPUT_DIR": tmp_path / "cards",
        "ALIGNMENT_UPLOAD_DIR": tmp_path / "alignment_uploads",
    })
    client = app.test_client()
    try:
        upload = client.post(
            "/api/tts/local-voices",
            data={"name": "Giọng mẫu của tôi", "audio": (BytesIO(_wav_bytes()), "sample.wav")},
            content_type="multipart/form-data",
        )
        assert upload.status_code == 201
        profile = upload.get_json()["voice"]
        assert profile["name"] == "Giọng mẫu của tôi"
        assert "audio_path" not in profile

        listed = client.get("/api/tts/local-voices").get_json()["voices"]
        assert len(listed) == 1
        assert listed[0]["id"] == profile["id"]
        assert "filename" not in listed[0]

        preview = client.get(f"/api/tts/local-voices/{profile['id']}/audio")
        assert preview.status_code == 200
        assert preview.data.startswith(b"RIFF")

        removed = client.delete(f"/api/tts/local-voices/{profile['id']}")
        assert removed.status_code == 200
        assert client.get("/api/tts/local-voices").get_json()["voices"] == []
    finally:
        service.close()
        app.extensions["job_manager"].executor.shutdown(wait=True)
        app.extensions["word_alignment"].executor.shutdown(wait=True)


def test_local_voice_profile_upload_accepts_long_sample_and_trims_to_eight_seconds(tmp_path):
    profile_dir = tmp_path / "voice_profiles"
    service = VieNeuTTSService(
        tmp_path / "audio",
        engine_factory=_FakeLocalEngine,
        voice_profiles_dir=profile_dir,
    )
    app = create_app({
        "TESTING": True,
        "VIENEU_TTS_SERVICE": service,
        "RANK_POSTS_FN": lambda *args, **kwargs: None,
        "SCRAPE_TOPIC_FN": lambda *args, **kwargs: [],
        "VOICE_PROFILES_DIR": profile_dir,
        "APP_SETTINGS_PATH": tmp_path / "settings.json",
        "ENV_FILE_PATH": tmp_path / ".env",
        "ABBREVIATIONS_PATH": tmp_path / "viet_tat.json",
        "CARD_OUTPUT_DIR": tmp_path / "cards",
        "ALIGNMENT_UPLOAD_DIR": tmp_path / "alignment_uploads",
    })
    client = app.test_client()
    try:
        upload = client.post(
            "/api/tts/local-voices",
            data={"name": "Adam sample dài", "denoise": "false", "audio": (BytesIO(_wav_bytes(45)), "adam-reference.wav")},
            content_type="multipart/form-data",
        )
        assert upload.status_code == 201, upload.get_json()
        payload = upload.get_json()
        assert payload["source_duration_seconds"] == 45.0
        assert 7.9 <= payload["reference_duration_seconds"] <= 8.1
        profile_id = payload["voice"]["id"]
        assert payload["voice"]["denoise"] is False
        assert payload["denoise"] is False
        assert payload["voice"]["source_duration_seconds"] == 45.0
        preview = client.get(f"/api/tts/local-voices/{profile_id}/audio")
        assert preview.status_code == 200
        import soundfile as sf
        info = sf.info(BytesIO(preview.data))
        assert 7.9 <= info.duration <= 8.1
    finally:
        service.close()
        app.extensions["job_manager"].executor.shutdown(wait=True)
        app.extensions["word_alignment"].executor.shutdown(wait=True)
