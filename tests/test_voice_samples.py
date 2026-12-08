from __future__ import annotations

import numpy as np
import pytest

sf = pytest.importorskip("soundfile")

from core.voice_samples import prepare_voice_reference


def test_long_voice_reference_is_trimmed_to_eight_seconds(tmp_path):
    source = tmp_path / "long.wav"
    target = tmp_path / "reference.wav"
    sample_rate = 16000
    quiet = np.full(sample_rate * 5, 0.01, dtype=np.float32)
    speech = np.sin(np.linspace(0, 1200 * np.pi, sample_rate * 40, dtype=np.float32)) * 0.35
    sf.write(source, np.concatenate([quiet, speech]), sample_rate)

    source_duration, reference_duration = prepare_voice_reference(source, target)

    assert source_duration == pytest.approx(45.0, abs=0.02)
    assert reference_duration == pytest.approx(8.0, abs=0.02)
    info = sf.info(target)
    assert info.channels == 1
    assert info.format == "WAV"
    audio, _ = sf.read(target)
    assert float(np.max(np.abs(audio))) > 0.2


def test_voice_reference_rejects_short_or_silent_audio(tmp_path):
    short = tmp_path / "short.wav"
    sf.write(short, np.ones(16000 * 2, dtype=np.float32) * 0.1, 16000)
    with pytest.raises(ValueError, match="ít nhất 3 giây"):
        prepare_voice_reference(short, tmp_path / "short-out.wav")

    silent = tmp_path / "silent.wav"
    sf.write(silent, np.zeros(16000 * 5, dtype=np.float32), 16000)
    with pytest.raises(ValueError, match="gần như im lặng"):
        prepare_voice_reference(silent, tmp_path / "silent-out.wav")


def test_speech_selector_avoids_leading_silence_and_returns_a_clean_reference(tmp_path):
    sample_rate = 48000
    t = np.arange(sample_rate * 52, dtype=np.float32) / sample_rate
    # Quiet leading section followed by steady speech-like voiced signal and
    # short natural gaps. The selector should not blindly take the first 8s.
    signal = np.zeros_like(t)
    speech = (t >= 9) & (t <= 50)
    signal[speech] = 0.18 * np.sin(2 * np.pi * 190 * t[speech])
    signal[speech] += 0.035 * np.sin(2 * np.pi * 470 * t[speech])
    signal[(t >= 21.0) & (t < 21.35)] = 0
    signal[(t >= 38.0) & (t < 38.25)] = 0
    source = tmp_path / "long-generated.wav"
    target = tmp_path / "reference.wav"
    sf.write(source, signal, sample_rate)

    details = prepare_voice_reference(source, target, return_details=True)

    assert details["source_duration_seconds"] == pytest.approx(52.0, abs=0.02)
    assert details["reference_duration_seconds"] == pytest.approx(8.0, abs=0.02)
    assert details["reference_start_seconds"] >= 9.0
    assert details["reference_start_seconds"] < 45.0
    assert details["speech_activity"] > 0.7
    info = sf.info(target)
    assert info.channels == 1
    assert info.samplerate == sample_rate


def test_local_voice_profile_persists_clean_reference_flags(tmp_path):
    from core.tts import VieNeuTTSService

    profile_dir = tmp_path / "voice_profiles"
    profile_dir.mkdir()
    source = profile_dir / "reference.wav"
    sf.write(source, np.sin(np.linspace(0, 1000 * np.pi, 48000 * 8, dtype=np.float32)) * 0.2, 48000)
    service = VieNeuTTSService(tmp_path / "audio", voice_profiles_dir=profile_dir)
    try:
        created = service.add_voice_profile(
            "Adam Tốp Tốp - sạch", source, 8.0,
            denoise=False, source_duration_seconds=52.86,
            reference_start_seconds=30.0, speech_activity=0.84,
        )
        assert created["denoise"] is False
        listed = service.list_voice_profiles()
        assert len(listed) == 1
        assert listed[0]["denoise"] is False
        assert listed[0]["source_duration_seconds"] == pytest.approx(52.86)
        assert listed[0]["reference_start_seconds"] == pytest.approx(30.0)
    finally:
        service.close()


def test_clone_inference_keeps_clean_tts_reference_and_fidelity_settings(tmp_path):
    import time
    import wave
    from core.tts import VieNeuTTSService

    class FakeEngine:
        last_infer = None
        def __init__(self, **kwargs):
            self.kwargs = kwargs
        def list_preset_voices(self):
            return [("Adam", "adam")]
        def infer(self, **kwargs):
            type(self).last_infer = kwargs
            return np.zeros(4800, dtype=np.float32)
        @staticmethod
        def save(audio, path):
            with wave.open(str(path), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(48000)
                output.writeframes(b"\0\0" * len(audio))

    profile_dir = tmp_path / "voice_profiles"
    profile_dir.mkdir()
    reference = profile_dir / "adam.wav"
    sf.write(reference, np.sin(np.linspace(0, 1000 * np.pi, 48000 * 8, dtype=np.float32)) * 0.2, 48000)
    service = VieNeuTTSService(tmp_path / "audio", engine_factory=FakeEngine, voice_profiles_dir=profile_dir)
    try:
        service.add_voice_profile("Adam Tốp Tốp", reference, 8.0, denoise=False)
        service._load_engine()
        job_id = service.submit_synthesis("Xin chào, đây là câu kiểm tra giọng.", "clone:" + service.list_voice_profiles()[0]["id"])
        deadline = time.time() + 5
        job = service.get_job(job_id)
        while job and job.get("status") not in {"completed", "failed"} and time.time() < deadline:
            time.sleep(0.05)
            job = service.get_job(job_id)
        assert job and job["status"] == "completed", job
        assert FakeEngine.last_infer["denoise"] is False
        assert FakeEngine.last_infer["use_ref_codes"] is True
        assert FakeEngine.last_infer["temperature"] == pytest.approx(0.84)
        assert FakeEngine.last_infer["top_k"] == 30
        assert FakeEngine.last_infer["top_p"] == pytest.approx(0.95)
        assert FakeEngine.last_infer["max_chars"] == 224
    finally:
        service.close()
