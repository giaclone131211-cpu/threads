"""Thẻ bài: dựng HTML (thuần), chế độ mờ, số liệu thật, và chụp PNG bằng Chromium."""
from datetime import datetime, timezone

import pytest

from core import cards
from core.cards import CardSpec, build_card_html, format_count, relative_time

NOW = datetime(2026, 11, 19, 12, 0, tzinfo=timezone.utc)


def spec(**kw):
    base = dict(username="tester_real", text="Nội dung bài viết", likes=2100, replies=115,
                posted_at="2026-11-19T05:00:00+00:00", avatar_url="https://img.example/real-avatar.jpg",
                image_url=None, is_post=True)
    base.update(kw)
    return CardSpec(**base)


@pytest.mark.parametrize("n, expected", [
    (0, ""), (7, "7"), (115, "115"), (999, "999"), (1000, "1K"), (2100, "2,1K"),
    (12345, "12,3K"), (999_999, "1M"), (1_250_000, "1,3M"),
])
def test_format_count_vietnamese_style(n, expected):
    assert format_count(n) == expected


@pytest.mark.parametrize("iso, expected", [
    ("2026-11-19T11:59:40+00:00", "Vừa xong"), ("2026-11-19T11:55:00+00:00", "5 phút"),
    ("2026-11-19T05:00:00+00:00", "7 giờ"), ("2026-11-18T10:00:00+00:00", "1 ngày"),
    ("2026-11-05T12:00:00+00:00", "2 tuần"), ("2025-01-01T00:00:00+00:00", "1 năm"),
    (None, ""), ("không phải ngày", ""),
])
def test_relative_time(iso, expected):
    assert relative_time(iso, now=NOW) == expected


def test_blur_html_contains_no_real_name_or_avatar():
    html = build_card_html(spec(text="@tester_real ơi, tester_real nói vậy"), blur=True,
                           avatar_data_uri="data:image/png;base64,AAAA")
    assert "tester_real" not in html.lower()
    assert "real-avatar" not in html
    assert "data:image/png;base64,AAAA" not in html  # avatar thật không được nhúng khi mờ
    assert "blur" in html


def test_unblurred_html_shows_name_and_embedded_avatar():
    html = build_card_html(spec(), blur=False, avatar_data_uri="data:image/png;base64,AAAA")
    assert "tester_real" in html
    assert "data:image/png;base64,AAAA" in html
    assert "real-avatar.jpg" not in html  # chỉ nhúng ảnh đã tải, không để Chromium tự gọi URL ngoài


def test_unblurred_without_avatar_uses_placeholder_not_remote_url():
    html = build_card_html(spec(), blur=False, avatar_data_uri=None)
    assert "real-avatar.jpg" not in html and "<img class=\"avatar\"" not in html


def test_only_real_numbers_are_shown():
    html = build_card_html(spec(likes=2100, replies=115), blur=False)
    assert html.count('class="count"') == 2
    assert ">2,1K<" in html and ">115<" in html
    zero = build_card_html(spec(likes=0, replies=0), blur=False)
    assert zero.count('class="count"') == 0
    # đăng lại và chia sẻ vẫn có biểu tượng nhưng không có số
    assert 'data-icon="repost"' in zero and 'data-icon="share"' in zero


def test_text_is_html_escaped():
    html = build_card_html(spec(text="<script>alert(1)</script> & \"hi\""), blur=False)
    assert "<script>alert" not in html
    assert "&lt;script&gt;" in html


def test_long_text_shrinks_then_truncates_with_ellipsis():
    short = build_card_html(spec(text="ngắn"), blur=False)
    long_ = build_card_html(spec(text="chữ " * 600), blur=False)
    size = lambda h: int(h.split("--body-size:")[1].split("px")[0])  # noqa: E731
    assert size(long_) < size(short)
    assert "…" in long_
    assert "…" not in short
    mid = build_card_html(spec(text="a " * 150), blur=False)  # 300 ký tự: nhỏ hơn mức tối đa, chưa bị cắt
    assert "…" not in mid


def test_missing_image_is_stated_not_hidden():
    with_img_fail = build_card_html(spec(image_url="https://img.example/p.jpg"), blur=False, image_data_uri=None)
    assert "Ảnh đính kèm 1 không tải được" in with_img_fail
    with_img_ok = build_card_html(spec(image_url="https://img.example/p.jpg"), blur=False,
                                  image_data_uri="data:image/jpeg;base64,BBBB")
    assert "data:image/jpeg;base64,BBBB" in with_img_ok and "không tải được" not in with_img_ok
    no_img = build_card_html(spec(image_url=None), blur=False)
    assert "không tải được" not in no_img


def test_spec_from_record_keeps_all_images_for_posts_and_comments():
    record = {"username": "u", "text": "t", "likes": 1, "replies": 2, "posted_at": None,
              "avatar_url": None, "image_urls": ["https://a/1.jpg", "https://a/2.jpg"]}
    post = CardSpec.from_record(record, is_post=True)
    comment = CardSpec.from_record(record, is_post=False)
    assert post.image_url == comment.image_url == "https://a/1.jpg"
    assert post.image_urls == comment.image_urls == ("https://a/1.jpg", "https://a/2.jpg")
    assert CardSpec.from_record({**record, "image_urls": []}, is_post=True).image_url is None
    legacy = CardSpec.from_record({"username": "u", "text": "t", "image_url": "https://a/legacy.jpg"}, is_post=True)
    assert legacy.image_urls == ("https://a/legacy.jpg",)


def test_card_html_renders_multiple_attached_images():
    card = CardSpec.from_record({"username": "u", "text": "t", "image_urls": [
        "https://a/1.jpg", "https://a/2.jpg", "https://a/3.jpg"]}, is_post=False)
    html = build_card_html(card, blur=True, image_data_uris=[
        "data:image/jpeg;base64,AAA", "data:image/jpeg;base64,BBB", None])
    assert 'class="photos photos-3"' in html
    assert html.count('class="photo"') == 2
    assert "data:image/jpeg;base64,AAA" in html
    assert "data:image/jpeg;base64,BBB" in html
    assert "Ảnh đính kèm 3 không tải được" in html


def test_card_supports_ten_carousel_images():
    urls = [f"https://a/{index}.jpg" for index in range(10)]
    card = CardSpec.from_record({"username": "u", "text": "t", "image_urls": urls}, is_post=False)
    assert len(card.image_urls) == 10
    html = build_card_html(card, blur=True, image_data_uris=[f"data:image/jpeg;base64,{i}" for i in range(10)])
    assert 'class="photos photos-10"' in html
    assert html.count('class="photo"') == 10


def test_fetch_image_rejects_non_image_and_oversize(monkeypatch):
    class Resp:
        def __init__(self, ctype, body): self.headers = {"Content-Type": ctype}; self._b = body
        def read(self, n=-1): return self._b[:n] if n >= 0 else self._b
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(cards, "_urlopen", lambda *a, **k: Resp("text/html", b"<html>"))
    assert cards.fetch_image_data_uri("https://x/y") is None
    monkeypatch.setattr(cards, "_urlopen", lambda *a, **k: Resp("image/png", b"\x89PNG" + b"0" * (cards.MAX_IMAGE_BYTES + 10)))
    assert cards.fetch_image_data_uri("https://x/y") is None
    monkeypatch.setattr(cards, "_urlopen", lambda *a, **k: Resp("image/png", b"\x89PNGdata"))
    assert cards.fetch_image_data_uri("https://x/y").startswith("data:image/png;base64,")
    assert cards.fetch_image_data_uri("file:///etc/passwd") is None
    assert cards.fetch_image_data_uri(None) is None


def _chromium_or_skip():
    sync = pytest.importorskip("playwright.sync_api")
    try:
        with sync.sync_playwright() as p:
            p.chromium.launch().close()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Chromium chưa cài: {exc}")


def test_smoke_real_chromium_renders_png_cards():
    _chromium_or_skip()
    html_a = build_card_html(spec(text="Xin chào quá rồi 😀"), blur=True)
    html_b = build_card_html(spec(text="Bình luận", is_post=False, likes=0, replies=0), blur=False)
    results = cards.PlaywrightCardRenderer().render_many([html_a, html_b])
    assert len(results) == 2
    for png in results:
        assert isinstance(png, bytes) and png.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(results[0]) != len(results[1])


def test_blur_short_handle_only_masks_explicit_mentions_not_ordinary_words():
    html = build_card_html(spec(username="an", text="Anh an tâm nhé, @an ơi"), blur=True)
    assert "Anh an tâm nhé" in html  # từ thường không bị phá
    assert "@an" not in html


def test_blur_masks_handle_followed_by_sentence_punctuation():
    html = build_card_html(spec(text="cảm ơn tester_real. Còn @tester_real, nữa"), blur=True)
    assert "tester_real" not in html.lower()
