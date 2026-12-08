from pathlib import Path

from core.card_service import CardService
from core.cards import CardSpec


PNG = b"\x89PNG\r\n\x1a\nTEST"


class InlineExecutor:
    def submit(self, fn, *args):
        fn(*args)


class CapturingRenderer:
    def __init__(self):
        self.calls = []

    def render_many(self, htmls):
        self.calls.append(list(htmls))
        return [PNG + str(index).encode("ascii") for index, _ in enumerate(htmls)]


def test_card_service_builds_media_variants_under_same_group_and_job(tmp_path):
    renderer = CapturingRenderer()
    service = CardService(
        tmp_path,
        executor=InlineExecutor(),
        renderer=renderer,
        fetch_image=lambda url: f"data:image/jpeg;base64,{url.rsplit('/', 1)[-1]}",
    )
    spec = CardSpec.from_record({
        "username": "author",
        "text": "Nội dung của một bình luận nhiều ảnh",
        "likes": 2,
        "replies": 1,
        "image_urls": ["https://images.test/a.jpg", "https://images.test/b.jpg", "https://images.test/c.jpg"],
    }, is_post=False)

    job_id = service.submit([spec], blur=True)
    result = service.get_job(job_id)

    assert result["status"] == "completed"
    assert result["progress"]["percent"] == 100
    assert result["progress"]["phase"] == "done"
    assert len(result["cards"]) == 1  # Một bình luận vẫn chỉ là một cụm/thẻ logic.
    card = result["cards"][0]
    assert card["kind"] == "comment"
    assert card["media_count"] == 3
    assert len(card["media_urls"]) == 3
    assert len(renderer.calls[0]) == 4  # Thẻ tổng hợp + 3 ảnh lần lượt trong cụm.
    assert all("Nội dung của một bình luận nhiều ảnh" in html for html in renderer.calls[0])
    assert 'class="photos photos-1"' in renderer.calls[0][1]
    assert 'class="photos photos-1"' in renderer.calls[0][2]
    assert 'class="photos photos-1"' in renderer.calls[0][3]

    for media_index in range(3):
        path, state = service.media_png_path(job_id, 0, media_index)
        assert state == "ok" and path.is_file() and path.read_bytes().startswith(PNG)
    missing, state = service.media_png_path(job_id, 0, 3)
    assert missing is None and state == "media_index"


def test_regenerating_blur_invalidates_and_rebuilds_every_media_variant(tmp_path):
    renderer = CapturingRenderer()
    service = CardService(tmp_path, executor=InlineExecutor(), renderer=renderer, fetch_image=lambda url: None)
    spec = CardSpec.from_record({
        "username": "author", "text": "Bài có album", "image_urls": [
            "https://images.test/1.jpg", "https://images.test/2.jpg",
        ],
    }, is_post=True)
    job_id = service.submit([spec], blur=True)
    assert len(service.get_job(job_id)["cards"][0]["media_urls"]) == 2

    updated = service.set_blur(job_id, 0, False)
    assert updated["status"] == "ready"
    assert len(updated["media_urls"]) == 2
    assert len(renderer.calls) == 2
    assert len(renderer.calls[-1]) == 3
    assert all("author" in html for html in renderer.calls[-1])
    assert all(service.media_png_path(job_id, 0, i)[1] == "ok" for i in range(2))


def test_card_service_returns_ocr_text_for_attached_image_and_keeps_card(tmp_path):
    renderer = CapturingRenderer()
    service = CardService(
        tmp_path, executor=InlineExecutor(), renderer=renderer,
        fetch_image=lambda url: "data:image/jpeg;base64,aGVsbG8=",
        ocr_reader=lambda data, source_text="": {
            "status": "done", "text": "mấy khi có dịp\nđó ngày này có dc nghĩ đâu", "line_count": 2
        },
    )
    spec = CardSpec.from_record({
        "username": "author", "text": "trích lời bạn t nói",
        "image_urls": ["https://images.test/chat.png"],
    }, is_post=True)
    job_id = service.submit([spec], blur=True, read_image_text=True)
    card = service.get_job(job_id)["cards"][0]
    assert card["status"] == "ready"
    assert card["ocr_status"] == "done"
    assert "mấy khi có dịp" in card["ocr_text"]
    assert "đó ngày này có dc nghĩ đâu" in card["ocr_text"]


def test_card_service_can_skip_image_ocr(tmp_path):
    called = []
    service = CardService(
        tmp_path, executor=InlineExecutor(), renderer=CapturingRenderer(),
        fetch_image=lambda url: "data:image/jpeg;base64,aGVsbG8=",
        ocr_reader=lambda *args, **kwargs: called.append(True) or {"status": "done", "text": "no"},
    )
    spec = CardSpec.from_record({"username": "a", "text": "b", "image_url": "https://a/1.jpg"}, is_post=True)
    job_id = service.submit([spec], blur=True, read_image_text=False)
    card = service.get_job(job_id)["cards"][0]
    assert card["ocr_status"] == "disabled"
    assert card["ocr_text"] == ""
    assert called == []


def test_card_service_preserves_repeated_text_from_separate_attached_images(tmp_path):
    renderer = CapturingRenderer()
    calls = []

    def fake_ocr(data, source_text=""):
        calls.append(data)
        return {"status": "done", "text": "Mình đồng ý", "line_count": 1}

    service = CardService(
        tmp_path, executor=InlineExecutor(), renderer=renderer,
        fetch_image=lambda url: f"data:image/jpeg;base64,{url.rsplit('/', 1)[-1]}",
        ocr_reader=fake_ocr,
    )
    spec = CardSpec.from_record({
        "username": "author", "text": "",
        "image_urls": ["https://images.test/first.png", "https://images.test/second.png"],
    }, is_post=True)
    job_id = service.submit([spec], blur=True, read_image_text=True)
    card = service.get_job(job_id)["cards"][0]
    assert card["ocr_text"].splitlines() == ["Mình đồng ý", "", "Mình đồng ý"]
    assert len(calls) == 2
