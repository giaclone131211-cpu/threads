"""API thẻ bài: dựng nền, mờ theo từng thẻ, không lộ tên/avatar, lỗi nói rõ lý do."""
import threading
import time

import pytest

pytest.importorskip("flask")

from app import create_app  # noqa: E402
from core.card_service import CardService  # noqa: E402
from core.cards import CardSpec  # noqa: E402
from core.models import Comment, Post  # noqa: E402
from core.scraper import RankResult, RankedPost  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n"


class FakeRenderer:
    def __init__(self):
        self.calls: list[list[str]] = []
        self.gate: threading.Event | None = None
        self.error: Exception | None = None

    def render_many(self, htmls):
        self.calls.append(list(htmls))
        if self.gate is not None:
            assert self.gate.wait(5)
        if self.error:
            raise self.error
        return [PNG + str(len(h)).encode() + str(i).encode() for i, h in enumerate(htmls)]


def fake_rank(links, *, max_comments, sort, min_likes, delay_s, progress_callback=None):
    post = Post(username="tester_real", text="Bài thử nghiệm của tester_real", likes=2100, replies=115,
                posted_at="2026-11-19T05:00:00+00:00", avatar_url="https://img.example/post-avatar.jpg",
                image_urls=["https://img.example/photo.jpg"], url=links[0])
    comments = [
        Comment(username="reader_one", text="koo quá rồi", likes=8, replies=0, posted_at=None,
                avatar_url="https://img.example/c1.jpg", image_urls=[
                    "https://img.example/c1-photo-a.jpg", "https://img.example/c1-photo-b.jpg"]),
        Comment(username="reader_two", text="   ", likes=1, replies=0, posted_at=None,
                avatar_url=None, image_urls=[]),
        Comment(username="reader_three", text="Mình cũng vậy", likes=0, replies=0, posted_at=None,
                avatar_url=None, image_urls=["https://img.example/c3-photo.jpg"]),
        Comment(username="reader_four", text="", likes=0, replies=0, posted_at=None,
                avatar_url=None, image_urls=["https://img.example/image-only.jpg"]),
    ]
    return RankResult([RankedPost(post, comments[:max_comments], 160)], [], 0)


@pytest.fixture
def env(tmp_path):
    renderer = FakeRenderer()
    fetched: list[str] = []

    def fetch(url):
        fetched.append(url)
        return None

    app = create_app({"TESTING": True, "RANK_POSTS_FN": fake_rank, "SCRAPE_TOPIC_FN": lambda *a, **k: [],
                      "CARD_RENDERER": renderer, "CARD_IMAGE_FETCHER": fetch,
                      "CARD_OUTPUT_DIR": tmp_path / "cards"})
    manager = app.extensions["job_manager"]
    with app.test_client() as client:
        r = client.post("/api/jobs/pick", json={"links": ["https://www.threads.com/@a/post/1"],
                                                "max_comments": 5, "delay": 0})
        job_id = r.get_json()["job_id"]
        for _ in range(100):
            if client.get(f"/api/jobs/{job_id}").get_json()["status"] == "completed":
                break
            time.sleep(0.02)
        yield client, renderer, fetched, job_id, app
    manager.executor.shutdown(wait=True)


def wait_cards(client, card_job_id, want=("completed", "failed")):
    for _ in range(200):
        data = client.get(f"/api/cards/{card_job_id}").get_json()
        if data["status"] in want:
            return data
        time.sleep(0.02)
    raise AssertionError("card job did not finish")


def test_creates_cards_for_post_and_nonempty_comments_blurred_by_default(env):
    client, renderer, fetched, job_id, _ = env
    r = client.post(f"/api/jobs/{job_id}/cards", json={})
    assert r.status_code == 202
    data = wait_cards(client, r.get_json()["card_job_id"])
    assert data["status"] == "completed"
    assert [c["kind"] for c in data["cards"]] == ["post", "comment", "comment", "comment"]  # bình luận chỉ có ảnh vẫn tạo thẻ
    assert all(c["blur"] is True and c["status"] == "ready" for c in data["cards"])
    html_all = "\n".join(renderer.calls[0])
    for secret in ("tester_real", "reader_one", "reader_three", "reader_four", "post-avatar", "c1.jpg"):
        assert secret not in html_all
    assert "Ảnh đính kèm 1 không tải được" in html_all  # ảnh bài và ảnh bình luận được giữ, lỗi tải nói rõ
    assert "https://img.example/c1-photo-a.jpg" in fetched
    assert "https://img.example/c1-photo-b.jpg" in fetched
    assert "https://img.example/c3-photo.jpg" in fetched
    assert "https://img.example/image-only.jpg" in fetched
    assert "post-avatar.jpg" not in fetched and "https://img.example/c1.jpg" not in fetched  # mờ: không tải avatar
    png = client.get(data["cards"][0]["url"])
    assert png.status_code == 200 and png.mimetype == "image/png" and png.data.startswith(PNG)
    assert len(data["cards"][0]["media_urls"]) == 1
    assert len(data["cards"][1]["media_urls"]) == 2
    for media_url in data["cards"][1]["media_urls"]:
        media_png = client.get(media_url)
        assert media_png.status_code == 200 and media_png.mimetype == "image/png" and media_png.data.startswith(PNG)


def test_response_never_contains_real_usernames(env):
    client, _, _, job_id, _ = env
    r = client.post(f"/api/jobs/{job_id}/cards", json={"blur": True})
    body = client.get(f"/api/cards/{r.get_json()['card_job_id']}").get_data(as_text=True)
    assert "tester_real" not in body and "reader_one" not in body
    assert "tester_real" not in r.get_data(as_text=True)


def test_unblurred_cards_show_names_and_only_requested_comment_count(env):
    client, renderer, fetched, job_id, _ = env
    r = client.post(f"/api/jobs/{job_id}/cards", json={"blur": False, "comments": 1})
    data = wait_cards(client, r.get_json()["card_job_id"])
    assert len(data["cards"]) == 2
    assert "tester_real" in renderer.calls[0][0] and "reader_one" in renderer.calls[0][1]
    assert "https://img.example/post-avatar.jpg" in fetched  # không mờ: có tải avatar để nhúng


def test_toggle_blur_rerenders_only_that_card_and_never_serves_stale_png(env):
    client, renderer, _, job_id, _ = env
    r = client.post(f"/api/jobs/{job_id}/cards", json={"blur": False})
    cid = r.get_json()["card_job_id"]
    first = wait_cards(client, cid)
    assert len(first["cards"]) == 4
    renderer.gate = threading.Event()
    toggled = client.post(f"/api/cards/{cid}/1/blur", json={"blur": True})
    assert toggled.status_code == 202
    assert toggled.get_json()["card"]["status"] in ("queued", "rendering")
    stale = client.get(f"/api/cards/{cid}/1.png")
    assert stale.status_code == 409 and stale.get_json()["error"]["code"] == "CARD_NOT_READY"
    assert client.get(f"/api/cards/{cid}/0.png").status_code == 200  # thẻ khác không bị ảnh hưởng
    renderer.gate.set()
    after = wait_cards(client, cid)
    assert after["cards"][1]["blur"] is True and after["cards"][1]["status"] == "ready"
    assert len(renderer.calls[-1]) == 3  # một thẻ tổng hợp + hai ảnh riêng trong cùng bình luận
    assert all("reader_one" not in html for html in renderer.calls[-1])
    assert len(after["cards"][1]["media_urls"]) == 2


def test_render_failure_is_reported_with_reason(env):
    client, renderer, _, job_id, _ = env
    renderer.error = RuntimeError("BrowserType.launch: Executable doesn't exist at /x")
    cid = client.post(f"/api/jobs/{job_id}/cards", json={}).get_json()["card_job_id"]
    data = wait_cards(client, cid)
    assert data["status"] == "failed"
    assert data["error"]["code"] == "CARD_RENDER_FAILED"
    assert "Chromium" in data["error"]["message"]
    assert client.get(f"/api/cards/{cid}/0.png").status_code == 409


@pytest.mark.parametrize("body", [{"pick": 5}, {"pick": -1}, {"pick": "x"}, {"comments": 10}, {"comments": -1},
                                  {"blur": "yes"}, {"read_image_text": "yes"}])
def test_bad_parameters_rejected(env, body):
    client, _, _, job_id, _ = env
    r = client.post(f"/api/jobs/{job_id}/cards", json=body)
    assert r.status_code == 400


def test_unknown_or_unfinished_jobs(env):
    client, *_ = env
    assert client.post("/api/jobs/nope/cards", json={}).status_code == 404
    assert client.get("/api/cards/nope").status_code == 404
    assert client.get("/api/cards/nope/0.png").status_code == 404
    assert client.post("/api/cards/nope/0/blur", json={"blur": True}).status_code == 404


def test_missing_card_index_and_bad_blur_value(env):
    client, _, _, job_id, _ = env
    cid = client.post(f"/api/jobs/{job_id}/cards", json={}).get_json()["card_job_id"]
    wait_cards(client, cid)
    assert client.get(f"/api/cards/{cid}/99.png").status_code == 404
    assert client.get(f"/api/cards/{cid}/1/media/0.png").status_code == 404
    assert client.get(f"/api/cards/{cid}/1/media/99.png").status_code == 404
    assert client.post(f"/api/cards/{cid}/99/blur", json={"blur": True}).status_code == 404
    assert client.post(f"/api/cards/{cid}/0/blur", json={"blur": "x"}).status_code == 400


def test_service_prunes_expired_jobs_and_their_files(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from core import card_service
    ex = ThreadPoolExecutor(max_workers=1)
    svc = CardService(tmp_path, executor=ex, renderer=FakeRenderer(), fetch_image=lambda u: None)
    spec = CardSpec("u", "t", 1, 0, None, None, None, True)
    old = svc.submit([spec], blur=True)
    ex.submit(lambda: None).result()
    folder = tmp_path / old
    for _ in range(100):
        if (folder / "0.png").exists():
            break
        time.sleep(0.02)
    assert (folder / "0.png").exists()
    monkeypatch.setattr(card_service, "CARD_TTL_SECONDS", -1)
    svc.submit([spec], blur=True)
    ex.shutdown(wait=True)
    assert svc.get_job(old) is None and not folder.exists()
