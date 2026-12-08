from __future__ import annotations

import time
import wave
from pathlib import Path

import pytest

from core.tts import DEFAULT_VOICE, MAX_TEXT_CHARS, VieNeuTTSService


class FakeVieNeuEngine:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.calls = []
        self.infer_options = []

    def list_preset_voices(self):
        # Upstream returns (description, voice_id); IDs need not equal labels.
        return [("Hải Đăng", "hai_dang"), ("Mai Anh", "mai_anh")]

    def infer(self, text, voice=None, ref_audio=None, denoise=True, use_ref_codes=True, temperature=0.8, **options):
        self.infer_options.append({"denoise": bool(denoise), "use_ref_codes": bool(use_ref_codes), "temperature": float(temperature), **options})
        if ref_audio is not None:
            self.calls.append((text, "ref_audio", str(ref_audio), bool(denoise)))
            return {"text": text, "ref_audio": str(ref_audio)}
        self.calls.append((text, voice))
        return {"text": text, "voice": voice}

    @staticmethod
    def save(audio, path):
        # Produce a valid, non-empty mono PCM WAV at the official 48 kHz rate.
        with wave.open(str(path), "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(48_000)
            wav_file.writeframes(b"\x00\x00" * 480)


def wait_for_job(service: VieNeuTTSService, job_id: str, timeout: float = 5.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = service.get_job(job_id)
        if job and job["status"] in {"completed", "failed"}:
            return job
        time.sleep(0.02)
    raise AssertionError("TTS job timed out")


def test_service_lazy_loads_and_forces_cpu_fp32(tmp_path):
    created = []

    def factory(**kwargs):
        created.append(kwargs)
        return FakeVieNeuEngine(**kwargs)

    service = VieNeuTTSService(tmp_path, engine_factory=factory)
    before = service.status()
    assert before["state"] == "not_started"
    assert before["backend"] == "onnx-cpu"
    assert before["precision"] == "fp32"
    assert created == []

    loading = service.start_initialize()
    assert loading["state"] in {"loading", "ready"}
    deadline = time.time() + 5
    while time.time() < deadline and service.status()["state"] != "ready":
        time.sleep(0.02)

    status = service.status()
    assert status["state"] == "ready"
    assert len(status["voices"]) == 2
    assert status["default_voice"] == "hai_dang"
    assert status["default_voice_label"] == DEFAULT_VOICE
    assert created == [{"backend": "onnx", "device": "cpu", "precision": "fp32", "threads": 0}]


def test_synthesis_job_creates_wav_and_exposes_safe_audio_path(tmp_path):
    service = VieNeuTTSService(tmp_path, engine_factory=FakeVieNeuEngine)
    job_id = service.submit_synthesis("Xin chào Việt Nam.", "hai_dang")
    job = wait_for_job(service, job_id)

    assert job["status"] == "completed"
    assert job["phase"] == "done"
    assert job["voice"] == "Hải Đăng"
    assert job["voice_id"] == "hai_dang"
    assert service._engine.calls == [("Xin chào Việt Nam.", "hai_dang")]
    assert service._engine.kwargs == {"backend": "onnx", "device": "cpu", "precision": "fp32", "threads": 0}
    assert job["sample_rate"] == 48_000
    assert job["duration_seconds"] == 0.01
    assert job["audio_bytes"] > 44
    audio_path = service.audio_path_for(job_id)
    assert audio_path is not None
    assert audio_path.parent == tmp_path.resolve()
    assert audio_path.read_bytes().startswith(b"RIFF")
    # Internal server path must never be included in the public job payload.
    assert "audio_path" not in job


def test_unknown_voice_fails_without_creating_audio(tmp_path):
    service = VieNeuTTSService(tmp_path, engine_factory=FakeVieNeuEngine)
    job_id = service.submit_synthesis("Xin chào.", "Giọng không tồn tại")
    job = wait_for_job(service, job_id)

    assert job["status"] == "failed"
    assert "không có trong danh sách" in job["error"]["message"]
    assert service.audio_path_for(job_id) is None


def test_text_limit_is_documented_for_api_validation():
    assert MAX_TEXT_CHARS == 3000


def test_local_clone_profile_is_saved_and_used_by_tts_job(tmp_path):
    output_dir = tmp_path / "generated_audio"
    profiles_dir = tmp_path / "voice_profiles"
    profiles_dir.mkdir()
    reference = profiles_dir / "reference-test.wav"
    with wave.open(str(reference), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(16000)
        wav_file.writeframes(b"\x01\x00" * (16000 * 5))

    service = VieNeuTTSService(output_dir, engine_factory=FakeVieNeuEngine, voice_profiles_dir=profiles_dir)
    profile = service.add_voice_profile("Giọng thử nghiệm", reference, 5.0)
    assert profile["name"] == "Giọng thử nghiệm"
    assert service.list_voice_profiles()[0]["id"] == profile["id"]
    assert "audio_path" not in service.list_voice_profiles()[0]

    job_id = service.submit_synthesis("Xin chào, đây là giọng nhân bản.", f"clone:{profile['id']}")
    job = wait_for_job(service, job_id)
    assert job["status"] == "completed"
    assert job["voice_mode"] == "local_clone"
    assert job["voice"] == "Giọng thử nghiệm"
    assert service._engine.calls == [("Xin chào, đây là giọng nhân bản.", "ref_audio", str(reference.resolve()), True)]
    assert service._engine.infer_options[-1] == {
        "denoise": True, "use_ref_codes": True, "temperature": 0.84,
        "top_k": 30, "top_p": 0.95, "max_chars": 224, "repetition_penalty": 1.2,
    }
    assert service.audio_path_for(job_id) is not None


def test_missing_local_clone_profile_is_rejected(tmp_path):
    service = VieNeuTTSService(tmp_path, engine_factory=FakeVieNeuEngine)
    with pytest.raises(ValueError, match="Không tìm thấy hồ sơ giọng"):
        service.submit_synthesis("Xin chào.", "clone:missing-profile")


def test_local_clone_profile_rejects_too_short_clip(tmp_path):
    profiles_dir = tmp_path / "voice_profiles"
    profiles_dir.mkdir()
    reference = profiles_dir / "short.wav"
    reference.write_bytes(b"sample")
    service = VieNeuTTSService(tmp_path / "audio", engine_factory=FakeVieNeuEngine, voice_profiles_dir=profiles_dir)
    with pytest.raises(ValueError, match="ít nhất 3 giây"):
        service.add_voice_profile("Ngắn", reference, 2.0)
