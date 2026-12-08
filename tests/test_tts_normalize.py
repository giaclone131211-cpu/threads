"""Nối chuẩn hóa viết tắt vào POST /api/tts/jobs."""
import time

import pytest

pytest.importorskip("flask")

from app import create_app  # noqa: E402
from tests.test_webapp import FakeVieNeuEngine  # noqa: E402


class RecordingEngine(FakeVieNeuEngine):
    received: list = []

    def infer(self, text, voice):
        RecordingEngine.received.append(text)
        return super().infer(text, voice)


@pytest.fixture
def client(tmp_path):
    RecordingEngine.received = []
    app = create_app({"TESTING": True, "RANK_POSTS_FN": lambda *a, **k: None,
                      "SCRAPE_TOPIC_FN": lambda *a, **k: [], "VIENEU_ENGINE_FACTORY": RecordingEngine})
    app.extensions["vieneu_tts"].output_dir = tmp_path.resolve()
    with app.test_client() as c:
        yield c
    app.extensions["job_manager"].executor.shutdown(wait=True)
    app.extensions["vieneu_tts"]._executor.shutdown(wait=True)


def _wait(client, job_id):
    for _ in range(120):
        job = client.get(f"/api/tts/jobs/{job_id}").get_json()
        if job["status"] in ("completed", "failed"):
            return job
        time.sleep(0.025)
    raise AssertionError("TTS job did not finish")


def test_response_has_spoken_text_and_engine_gets_normalized_text(client):
    response = client.post("/api/tts/jobs", json={"text": "SDDT mình đây, koo dc quá rồi"})
    assert response.status_code == 202
    data = response.get_json()
    assert data["spoken_text"] == "số điện thoại mình đây, không được quá rồi"
    assert _wait(client, data["job_id"])["status"] == "completed"
    assert RecordingEngine.received == ["số điện thoại mình đây, không được quá rồi"]


def test_limit_counts_original_text_not_expanded_text(client):
    # 1000 lần "mn " = 3000 ký tự gốc, sau chuẩn hóa dài hơn 3000 nhưng không bị từ chối.
    text = ("mn " * 1000).strip()
    assert len(text) < 3000
    response = client.post("/api/tts/jobs", json={"text": text})
    assert response.status_code == 202
    assert len(response.get_json()["spoken_text"]) > 3000
    assert _wait(client, response.get_json()["job_id"])["status"] in ("completed", "failed")
    assert client.post("/api/tts/jobs", json={"text": "x" * 3001}).get_json()["error"]["code"] == "TEXT_TOO_LONG"


def test_broken_rules_file_does_not_break_tts(client, monkeypatch, tmp_path):
    from core import viet_tat
    bad = tmp_path / "bad.json"
    bad.write_text("{oops", encoding="utf-8")
    monkeypatch.setattr(viet_tat, "RULES_PATH", bad)
    viet_tat._cache.update(mtime=None, rules=None, warning=None)
    response = client.post("/api/tts/jobs", json={"text": "ko sao"})
    assert response.status_code == 202
    data = response.get_json()
    assert data["spoken_text"] == "không sao"
    assert data["normalize_warning"]


def test_emoji_and_ascii_emoticons_are_removed_before_speech_rules(client):
    response = client.post("/api/tts/jobs", json={"text": "Hay quá 😊🔥👍 :D :)) <3 nhưng vẫn ổn!"})
    assert response.status_code == 202
    data = response.get_json()
    assert data["spoken_text"] == "Hay quá nhưng vẫn ổn!"
    assert "cười" not in data["spoken_text"]
    assert _wait(client, data["job_id"])["status"] == "completed"
    assert RecordingEngine.received[-1] == "Hay quá nhưng vẫn ổn!"


def test_emoji_only_text_is_rejected_after_sanitizing(client):
    response = client.post("/api/tts/jobs", json={"text": "😊 😂 👍 :D <3"})
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "EMPTY_SPEECH_TEXT"
