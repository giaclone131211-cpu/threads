from __future__ import annotations

import io
import json
import time
import wave
from urllib.request import Request

import pytest

from core.vieneu_cloud import VieNeuCloudTTSService


class FakeResponse:
    def __init__(self, payload: bytes):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.payload


def make_wav() -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(24000)
        wav.writeframes(b"\x00\x00" * 2400)
    return output.getvalue()


def wait_job(service: VieNeuCloudTTSService, job_id: str):
    deadline = time.time() + 3
    while time.time() < deadline:
        job = service.get_job(job_id)
        if job and job["status"] in {"completed", "failed"}:
            return job
        time.sleep(0.01)
    raise AssertionError("Cloud TTS job timed out")


def test_cloud_voice_catalog_prefers_adam_top_top(tmp_path):
    payload = {"voices": [
        {"id": "voice_b", "name": "Bình An", "gender": "female"},
        {"id": "voice_adam", "name": "Adam Tốp Tốp", "gender": "male", "region": "south"},
    ]}

    def opener(request: Request, timeout=0):
        assert request.full_url.endswith("/voices?engine=v4")
        assert timeout == 20
        return FakeResponse(json.dumps(payload, ensure_ascii=False).encode())

    service = VieNeuCloudTTSService(tmp_path, key_provider=lambda: "secret-test-value", opener=opener)
    voices = service.list_voices()
    assert voices[0]["name"] == "Adam Tốp Tốp"
    assert voices[0]["id"] == "voice_adam"
    assert service.status()["configured"] is True
    assert service.status()["key_kind"] == "live"
    assert "secret-test-value" not in json.dumps(service.status())
    service.close()


def test_cloud_synthesis_writes_valid_wav_without_exposing_key_or_path(tmp_path):
    wav_bytes = make_wav()
    seen = {}

    def opener(request: Request, timeout=0):
        seen["url"] = request.full_url
        seen["auth"] = request.get_header("Authorization")
        seen["body"] = json.loads(request.data.decode("utf-8"))
        assert timeout == 180
        return FakeResponse(wav_bytes)

    service = VieNeuCloudTTSService(tmp_path, key_provider=lambda: "secret-test-value", opener=opener)
    job_id = service.submit_synthesis("Xin chào, đây là thử nghiệm.", "voice_adam")
    job = wait_job(service, job_id)
    assert job["status"] == "completed"
    assert seen["url"].endswith("/audio/speech")
    assert seen["auth"] == "Bearer secret-test-value"
    assert seen["body"] == {"input": "Xin chào, đây là thử nghiệm.", "voice": "voice_adam", "response_format": "wav", "engine": "v4"}
    path = service.audio_path_for(job_id)
    assert path and path.read_bytes().startswith(b"RIFF")
    assert "audio_path" not in job and "secret-test-value" not in json.dumps(job)
    service.close()


def test_long_text_uses_async_job_then_downloads_presigned_wav(tmp_path):
    wav_bytes = make_wav()
    seen = []

    def opener(request: Request, timeout=0):
        seen.append((request.full_url, request.method, request.data,
                     request.get_header("Authorization")))
        if request.full_url.endswith("/tts") and request.method == "POST":
            payload = json.loads(request.data.decode("utf-8"))
            assert payload == {"text": "xin " * 120, "voiceId": "voice_adam", "engine": "v4"}
            return FakeResponse(json.dumps({"jobId": "provider-job-1", "status": "queued"}).encode())
        if "/tts?ids=provider-job-1" in request.full_url:
            return FakeResponse(json.dumps({"jobs": [{"jobId": "provider-job-1", "status": "completed",
                                                       "audioUrl": "https://storage.example.test/audio.wav?sig=abc"}],
                                            "missing": []}).encode())
        if request.full_url.startswith("https://storage.example.test/"):
            assert request.get_header("Authorization") is None
            return FakeResponse(wav_bytes)
        raise AssertionError(f"Unexpected request {request.full_url}")

    service = VieNeuCloudTTSService(tmp_path, key_provider=lambda: "vn_sk_live_key", opener=opener)
    service.poll_interval_seconds = 0.001
    service.max_wait_seconds = 1
    job_id = service.submit_synthesis("xin " * 120, "voice_adam")
    job = wait_job(service, job_id)
    assert job["status"] == "completed"
    assert job["mode"] == "async"
    assert job["provider_job_id"] == "provider-job-1"
    assert len(seen) == 3
    assert service.audio_path_for(job_id).read_bytes().startswith(b"RIFF")
    service.close()


def test_test_api_key_enforces_documented_100_word_limit(tmp_path):
    service = VieNeuCloudTTSService(tmp_path, key_provider=lambda: "vn_test_example")
    with pytest.raises(ValueError, match="100 từ"):
        service.submit_synthesis("xin " * 101, "voice_adam")
    service.close()


def test_missing_cloud_key_is_actionable(tmp_path):
    service = VieNeuCloudTTSService(tmp_path, key_provider=lambda: "")
    with pytest.raises(RuntimeError, match="VIENEU_API_KEY"):
        service.submit_synthesis("Xin chào", "voice_adam")
    service.close()


def test_test_key_status_exposes_only_safe_key_kind(tmp_path):
    service = VieNeuCloudTTSService(tmp_path, key_provider=lambda: "vn_test_example_secret")
    status = service.status()
    assert status["configured"] is True
    assert status["key_kind"] == "test"
    assert status["test_key_word_limit"] == 100
    assert "vn_test_example_secret" not in json.dumps(status)
    service.close()


def test_batch_poller_checks_multiple_long_jobs_in_one_request(tmp_path):
    from urllib.parse import parse_qs, urlparse
    import threading

    seen = []
    key = "vn_sk_live_batch_test"

    def opener(request: Request, timeout=0):
        parsed = urlparse(request.full_url)
        query = parse_qs(parsed.query)
        ids = query.get("ids", [""])[0].split(",")
        seen.append(ids)
        assert request.get_header("Authorization") == f"Bearer {key}"
        return FakeResponse(json.dumps({
            "jobs": [
                {"jobId": provider_id, "status": "completed",
                 "audioUrl": f"https://storage.example.test/{provider_id}.wav"}
                for provider_id in ids
            ],
            "missing": [],
        }).encode())

    service = VieNeuCloudTTSService(tmp_path, key_provider=lambda: key, opener=opener)
    events = [threading.Event(), threading.Event()]
    with service._lock:
        for index, provider_id in enumerate(("provider-1", "provider-2")):
            service._provider_jobs[provider_id] = {
                "local_job_id": f"local-{index}", "key": key, "event": events[index],
                "status": "queued", "audio_url": None, "error": None,
                "next_poll_at": 0,
            }
    service._batch_wakeup.set()
    assert all(event.wait(2) for event in events)
    assert seen == [["provider-1", "provider-2"]]
    with service._lock:
        assert service._provider_jobs["provider-1"]["audio_url"].endswith("provider-1.wav")
        assert service._provider_jobs["provider-2"]["audio_url"].endswith("provider-2.wav")
    service.close()
