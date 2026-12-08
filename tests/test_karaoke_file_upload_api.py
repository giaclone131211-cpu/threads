"""API contract for script-free recognition of user-provided narration files."""
from io import BytesIO
from pathlib import Path

import pytest

pytest.importorskip("flask")

from app import create_app  # noqa: E402


class FakeAlignmentService:
    def __init__(self):
        self.calls = []

    def submit(self, audio_path, text="", *, delete_after=False):
        path = Path(audio_path)
        self.calls.append((path, text, delete_after))
        return "uploaded-alignment-id"

    def get(self, alignment_id):
        if alignment_id != "uploaded-alignment-id":
            return None
        return {
            "id": alignment_id,
            "status": "completed",
            "result": {
                "words": [{"index": 0, "text": "Xin", "start": 0.1, "end": 0.4, "matched": True}],
                "matched_words": 1,
                "total_words": 1,
                "alignment_ratio": 1.0,
            },
        }


def test_upload_audio_for_asr_without_script_text(tmp_path):
    aligner = FakeAlignmentService()
    app = create_app({
        "TESTING": True,
        "RANK_POSTS_FN": lambda *args, **kwargs: None,
        "SCRAPE_TOPIC_FN": lambda *args, **kwargs: [],
        "WORD_ALIGNMENT_SERVICE": aligner,
        "ALIGNMENT_UPLOAD_DIR": tmp_path,
    })
    manager = app.extensions["job_manager"]
    with app.test_client() as client:
        response = client.post(
            "/api/tts/alignment-uploads",
            data={"audio": (BytesIO(b"fake audio bytes"), "voice.wav")},
            content_type="multipart/form-data",
        )
        assert response.status_code == 202
        assert response.get_json()["alignment_id"] == "uploaded-alignment-id"
        path, text, delete_after = aligner.calls[0]
        assert path.is_file()
        assert path.parent == tmp_path
        assert text == ""
        assert delete_after is True
        assert client.get("/api/tts/alignments/uploaded-alignment-id").get_json()["result"]["words"][0]["text"] == "Xin"
    for path, _text, _delete in aligner.calls:
        path.unlink(missing_ok=True)
    manager.executor.shutdown(wait=True)


def test_upload_audio_rejects_unknown_extension(tmp_path):
    aligner = FakeAlignmentService()
    app = create_app({
        "TESTING": True,
        "RANK_POSTS_FN": lambda *args, **kwargs: None,
        "SCRAPE_TOPIC_FN": lambda *args, **kwargs: [],
        "WORD_ALIGNMENT_SERVICE": aligner,
        "ALIGNMENT_UPLOAD_DIR": tmp_path,
    })
    manager = app.extensions["job_manager"]
    with app.test_client() as client:
        response = client.post(
            "/api/tts/alignment-uploads",
            data={"audio": (BytesIO(b"not audio"), "voice.exe")},
            content_type="multipart/form-data",
        )
        assert response.status_code == 400
        assert response.get_json()["error"]["code"] == "UNSUPPORTED_AUDIO"
        assert aligner.calls == []
    manager.executor.shutdown(wait=True)
