"""API smoke tests. Skipped automatically when Flask is not installed."""
import time
from pathlib import Path
import wave

import pytest

pytest.importorskip("flask")

from app import create_app  # noqa: E402
from core.errors import ScrapeError  # noqa: E402
from core.models import Comment, Post  # noqa: E402
from core.scraper import RankResult, RankedPost  # noqa: E402


@pytest.fixture
def web_client(tmp_path):
    def fake_rank(links, *, max_comments, sort, min_likes, delay_s, progress_callback=None):
        if progress_callback:
            progress_callback({"phase": "scraping", "completed": 1, "total": 1,
                               "current_url": links[0], "message": "Đã xử lý 1/1 link."})
        post = Post(username="tester", text="Bài thử nghiệm", likes=100, replies=20,
                    posted_at=None, avatar_url=None, image_urls=[],
                    url=links[0], comments_has_next_page=True, comments_cursor_available=True)
        comment = Comment(username="reader", text="Bình luận thử", likes=8, replies=0,
                          posted_at=None, avatar_url=None, image_urls=[])
        return RankResult([RankedPost(post, [comment][:max_comments], 160)], [], 0)

    def fake_search(keyword, *, min_interactions=0):
        raise ScrapeError("LOGIN_WALL", "Threads đòi đăng nhập để xem thêm.")

    app = create_app({"TESTING": True, "RANK_POSTS_FN": fake_rank, "SCRAPE_TOPIC_FN": fake_search,
                      "APP_SETTINGS_PATH": tmp_path / "app_settings.json",
                      "ENV_FILE_PATH": tmp_path / ".env"})
    manager = app.extensions["job_manager"]
    with app.test_client() as client:
        yield client
    manager.executor.shutdown(wait=True)


def wait_for_job(client, job_id):
    for _ in range(40):
        response = client.get(f"/api/jobs/{job_id}")
        assert response.status_code == 200
        job = response.get_json()
        if job["status"] in ("completed", "failed"):
            return job
        time.sleep(0.025)
    raise AssertionError("job did not finish in time")


def test_health_and_status(web_client):
    assert web_client.get("/health").get_json()["ok"] is True
    status = web_client.get("/api/status").get_json()
    assert status["ui_scraping_enabled"] is True
    assert status["comment_choices"] == [3, 5, 7, 9]


def test_pick_rejects_unsupported_comment_count(web_client):
    response = web_client.post("/api/jobs/pick", json={
        "links": ["https://www.threads.com/@a/post/123"], "max_comments": 4,
    })
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "BAD_COMMENT_COUNT"


def test_pick_runs_backend_and_exports_result(web_client):
    response = web_client.post("/api/jobs/pick", json={
        "links": ["https://www.threads.com/@a/post/123"], "max_comments": 3, "delay": 0,
    })
    assert response.status_code == 202
    job = wait_for_job(web_client, response.get_json()["job_id"])
    assert job["status"] == "completed"
    assert job["result"]["best"]["score"] == 160
    assert job["result"]["best"]["post"]["comments_has_next_page"] is True
    assert web_client.get(f"/api/jobs/{job['id']}/export?format=json").status_code == 200
    assert "record_type" in web_client.get(f"/api/jobs/{job['id']}/export?format=csv").get_data(as_text=True)
    assert "Bình luận thử" in web_client.get(f"/api/jobs/{job['id']}/export?format=txt").get_data(as_text=True)


def test_search_reports_login_wall_without_fake_results(web_client):
    response = web_client.post("/api/jobs/search", json={"keyword": "tâm sự công sở"})
    assert response.status_code == 202
    job = wait_for_job(web_client, response.get_json()["job_id"])
    assert job["status"] == "failed"
    assert job["error"]["code"] == "LOGIN_WALL"
    assert job["result"] is None

class FakeVieNeuEngine:
    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def list_preset_voices(self):
        return [("Hải Đăng", "hai_dang"), ("Mai Anh", "mai_anh")]

    def infer(self, text, voice):
        return {"text": text, "voice": voice}

    @staticmethod
    def save(audio, path):
        with wave.open(str(path), "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(48_000)
            wav_file.writeframes(b"\x00\x00" * 480)


def wait_for_tts_job(client, job_id):
    for _ in range(80):
        response = client.get(f"/api/tts/jobs/{job_id}")
        assert response.status_code == 200
        job = response.get_json()
        if job["status"] in ("completed", "failed"):
            return job
        time.sleep(0.025)
    raise AssertionError("TTS job did not finish in time")


def test_vieneu_cpu_api_initializes_synthesizes_and_serves_audio(tmp_path):
    app = create_app({
        "TESTING": True,
        "RANK_POSTS_FN": lambda *args, **kwargs: None,
        "SCRAPE_TOPIC_FN": lambda *args, **kwargs: [],
        "VIENEU_ENGINE_FACTORY": FakeVieNeuEngine,
    })
    manager = app.extensions["job_manager"]
    service = app.extensions["vieneu_tts"]
    # Keep test audio outside the project tree.
    service.output_dir = tmp_path.resolve()
    with app.test_client() as client:
        initial = client.get("/api/tts/status").get_json()
        assert initial["state"] == "not_started"
        assert initial["backend"] == "onnx-cpu"
        assert initial["precision"] == "fp32"

        response = client.post("/api/tts/initialize", json={})
        assert response.status_code == 202
        deadline = time.time() + 5
        while time.time() < deadline:
            state = client.get("/api/tts/status").get_json()
            if state["state"] == "ready":
                break
            time.sleep(0.025)
        assert state["state"] == "ready"
        assert {voice["id"] for voice in state["voices"]} == {"hai_dang", "mai_anh"}
        assert state["default_voice"] == "hai_dang"

        response = client.post("/api/tts/jobs", json={"text": "Xin chào.", "voice": "mai_anh"})
        assert response.status_code == 202
        job = wait_for_tts_job(client, response.get_json()["job_id"])
        assert job["status"] == "completed"
        assert job["voice_id"] == "mai_anh"
        assert job["sample_rate"] == 48_000
        audio = client.get(f"/api/tts/jobs/{job['id']}/audio")
        assert audio.status_code == 200
        assert audio.mimetype == "audio/wav"
        assert audio.data.startswith(b"RIFF")
        download = client.get(f"/api/tts/jobs/{job['id']}/audio?download=1")
        assert "attachment" in download.headers["Content-Disposition"]

    manager.executor.shutdown(wait=True)
    service._executor.shutdown(wait=True)


def test_vieneu_api_rejects_long_text():
    app = create_app({
        "TESTING": True,
        "VIENEU_ENGINE_FACTORY": FakeVieNeuEngine,
    })
    with app.test_client() as client:
        response = client.post("/api/tts/jobs", json={"text": "x" * 3001})
        assert response.status_code == 400
        assert response.get_json()["error"]["code"] == "TEXT_TOO_LONG"
    app.extensions["job_manager"].executor.shutdown(wait=True)
    app.extensions["vieneu_tts"]._executor.shutdown(wait=True)


def test_tts_word_alignment_api_uses_completed_audio_and_editor_text(tmp_path):
    class FakeAlignmentService:
        def __init__(self):
            self.calls = []

        def submit(self, audio_path, text):
            self.calls.append((Path(audio_path), text))
            return "alignment-test-id"

        def get(self, alignment_id):
            if alignment_id != "alignment-test-id":
                return None
            return {
                "id": alignment_id,
                "status": "completed",
                "result": {
                    "words": [{"index": 0, "text": "Xin", "start": 0.0, "end": 0.2, "matched": True}],
                    "matched_words": 1, "total_words": 1, "alignment_ratio": 1.0,
                },
            }

    aligner = FakeAlignmentService()
    app = create_app({
        "TESTING": True,
        "RANK_POSTS_FN": lambda *args, **kwargs: None,
        "SCRAPE_TOPIC_FN": lambda *args, **kwargs: [],
        "VIENEU_ENGINE_FACTORY": FakeVieNeuEngine,
        "WORD_ALIGNMENT_SERVICE": aligner,
    })
    manager = app.extensions["job_manager"]
    service = app.extensions["vieneu_tts"]
    service.output_dir = tmp_path.resolve()
    with app.test_client() as client:
        created = client.post("/api/tts/jobs", json={"text": "Xin", "voice": "hai_dang"})
        assert created.status_code == 202
        job_id = created.get_json()["job_id"]
        job = wait_for_tts_job(client, job_id)
        assert job["status"] == "completed"
        alignment = client.post(f"/api/tts/jobs/{job_id}/alignment", json={"text": "Xin"})
        assert alignment.status_code == 202
        assert alignment.get_json()["alignment_id"] == "alignment-test-id"
        assert aligner.calls[0][1] == "Xin"
        assert aligner.calls[0][0].is_file()
        status = client.get("/api/tts/alignments/alignment-test-id")
        assert status.status_code == 200
        assert status.get_json()["result"]["words"][0]["text"] == "Xin"
    manager.executor.shutdown(wait=True)
    service._executor.shutdown(wait=True)


def test_settings_are_persisted_and_api_key_is_never_returned(web_client, tmp_path):
    initial = web_client.get("/api/settings")
    assert initial.status_code == 200
    assert initial.get_json()["api_key_configured"] is False

    secret = "vn_live_secret_test_key_123456"
    response = web_client.put("/api/settings", json={
        "api_key": secret,
        "settings": {
            "tts_provider": "cloud",
            "tts_voice": "voice_adam_top_top",
            "video_brand_text": "My Threads Desk",
            "video_frame_rate": 60,
            "video_card_scale": 115,
            "video_quality": "high",
        },
    })
    assert response.status_code == 200
    body = response.get_json()
    assert body["api_key_configured"] is True
    assert body["api_key_masked"].endswith("123456")
    assert secret not in response.get_data(as_text=True)
    assert secret not in web_client.get("/api/settings").get_data(as_text=True)

    from app import ROOT
    saved = web_client.application.config["APP_SETTINGS_PATH"].read_text(encoding="utf-8")
    assert '"video_frame_rate": 60' in saved
    env_text = web_client.application.config["ENV_FILE_PATH"].read_text(encoding="utf-8")
    assert f"VIENEU_API_KEY={secret}" in env_text


def test_settings_reject_remote_access_and_api_key_newlines(web_client):
    response = web_client.get("/api/settings", environ_base={"REMOTE_ADDR": "192.168.1.20"})
    assert response.status_code == 403
    bad_key = web_client.put("/api/settings", json={"api_key": "key\nINJECTED=1", "settings": {}})
    assert bad_key.status_code == 400


def test_settings_clamp_video_values(web_client):
    response = web_client.put("/api/settings", json={"settings": {
        "video_frame_rate": 120,
        "video_card_scale": 999,
        "video_caption_size": 4,
        "video_quality": "ultra",
    }})
    assert response.status_code == 200
    settings = response.get_json()["settings"]
    assert settings["video_frame_rate"] == 60
    assert settings["video_card_scale"] == 120
    assert settings["video_caption_size"] == 28
    assert settings["video_quality"] == "balanced"


def test_settings_dialog_is_available_from_app_home(web_client):
    response = web_client.get("/")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    for required in ("app-settings-open", "app-settings-dialog", "settings-api-key",
                     "settings-test-vieneu", "settings-save", "Lưu tất cả cài đặt"):
        assert required in html
