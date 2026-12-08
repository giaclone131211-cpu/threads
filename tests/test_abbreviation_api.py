"""HTTP API tests for the editable Vietnamese abbreviation dictionary."""
import json

import pytest

pytest.importorskip("flask")

from app import create_app


@pytest.fixture

def client(tmp_path):
    rules_path = tmp_path / "viet_tat.json"
    app = create_app({
        "TESTING": True,
        "RANK_POSTS_FN": lambda *a, **k: None,
        "SCRAPE_TOPIC_FN": lambda *a, **k: [],
        "ABBREVIATIONS_PATH": rules_path,
    })
    with app.test_client() as test_client:
        yield test_client, rules_path
    app.extensions["job_manager"].executor.shutdown(wait=True)
    app.extensions["vieneu_tts"]._executor.shutdown(wait=True)
    app.extensions["word_alignment"]._executor.shutdown(wait=True)


def test_get_abbreviation_rules_returns_defaults_when_file_missing(client):
    test_client, path = client
    response = test_client.get("/api/tts/abbreviations")
    assert response.status_code == 200
    data = response.get_json()
    assert data["rules"]
    assert any(rule["pattern"] == "mn" and rule["read"] == "mọi người" for rule in data["rules"])
    assert data["warning"]
    assert not path.exists()


def test_put_abbreviation_rules_persists_and_preview_uses_unsaved_rules(client):
    test_client, path = client
    rules = [
        {"pattern": "ko|k0", "read": "không", "enabled": True},
        {"pattern": "ib", "read": "nhắn tin", "enabled": True},
        {"pattern": "ck", "read": "chồng", "enabled": False},
    ]
    response = test_client.put("/api/tts/abbreviations", json={"rules": rules})
    assert response.status_code == 200
    assert response.get_json()["saved"] == 3
    assert path.exists()
    assert json.loads(path.read_text(encoding="utf-8"))["rules"] == rules

    preview = test_client.post("/api/tts/abbreviations/preview", json={
        "text": "ko ib ck",
        "rules": [
            {"pattern": "ko", "read": "không", "enabled": True},
            {"pattern": "ib", "read": "inbox", "enabled": True},
        ],
    })
    assert preview.status_code == 200
    assert preview.get_json()["normalized_text"] == "không inbox ck"


def test_invalid_regex_is_rejected_without_overwriting_previous_rules(client):
    test_client, path = client
    valid = [{"pattern": "ko", "read": "không", "enabled": True}]
    assert test_client.put("/api/tts/abbreviations", json={"rules": valid}).status_code == 200
    before = path.read_text(encoding="utf-8")
    bad = [{"pattern": "(", "read": "lỗi", "enabled": True}]
    response = test_client.put("/api/tts/abbreviations", json={"rules": bad})
    assert response.status_code == 400
    assert "biểu thức không hợp lệ" in response.get_json()["error"]["message"]
    assert path.read_text(encoding="utf-8") == before


def test_reset_restores_default_dictionary(client):
    test_client, path = client
    test_client.put("/api/tts/abbreviations", json={"rules": [
        {"pattern": "abc", "read": "xyz", "enabled": True}
    ]})
    response = test_client.post("/api/tts/abbreviations/reset")
    assert response.status_code == 200
    rules = response.get_json()["rules"]
    assert any(rule["pattern"] == "mn" for rule in rules)
    assert not any(rule["pattern"] == "abc" for rule in rules)


def test_tts_job_uses_custom_saved_dictionary(client, monkeypatch):
    test_client, path = client
    test_client.put("/api/tts/abbreviations", json={"rules": [
        {"pattern": "abc", "read": "a bê xê", "enabled": True}
    ]})
    from core import viet_tat
    output, warning = viet_tat.normalize_for_speech("abc", path=path)
    assert output == "a bê xê"
    assert warning is None


def test_validation_rejects_empty_matching_pattern(client):
    test_client, _path = client
    response = test_client.put("/api/tts/abbreviations", json={"rules": [
        {"pattern": ".*", "read": "không", "enabled": True}
    ]})
    assert response.status_code == 400
    assert "chuỗi rỗng" in response.get_json()["error"]["message"]


def test_import_abbreviation_json_saves_and_returns_rules(client):
    test_client, path = client
    rules = [
        {"pattern": "ko|k0", "read": "không", "enabled": True},
        {"pattern": "ib", "read": "nhắn tin", "enabled": False},
    ]
    payload = json.dumps({"version": 1, "rules": rules}, ensure_ascii=False)
    response = test_client.post("/api/abbreviations/import", data={
        "file": ( __import__("io").BytesIO(payload.encode("utf-8")), "rules.json")
    }, content_type="multipart/form-data")
    assert response.status_code == 200
    assert response.get_json()["saved"] == 2
    assert response.get_json()["rules"] == rules
    assert json.loads(path.read_text(encoding="utf-8"))["rules"] == rules
