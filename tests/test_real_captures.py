"""Regression checks against the real HTML delivered with M0_v3 acceptance evidence."""
from pathlib import Path

import pytest

from core.parser import load_selectors, parse_post_page

ROOT = Path(__file__).resolve().parents[1]
CAPTURES = ROOT / "research_data" / "captured_m0"
SELECTORS = load_selectors()


@pytest.mark.skipif(not (CAPTURES / "20261117-194648-130265-post.html").is_file(),
                    reason="ZIP phân phối không kèm HTML Threads thật có dữ liệu riêng tư")
def test_real_capture_with_247_replies_contains_nine_direct_replies():
    html = (CAPTURES / "20261117-194648-130265-post.html").read_text(encoding="utf-8")
    post, comments = parse_post_page(html, SELECTORS)
    assert (post.username, post.likes, post.replies) == ("zuck", 1456, 247)
    assert len(comments) == 9
    assert post.comments_has_next_page is True
    assert post.comments_cursor_available is True
    assert '"has_next_page":true' in html


@pytest.mark.skipif(not (CAPTURES / "20261117-194808-928479-pick.html").is_file(),
                    reason="ZIP phân phối không kèm HTML Threads thật có dữ liệu riêng tư")
def test_real_capture_with_556_replies_contains_six_direct_replies():
    html = (CAPTURES / "20261117-194808-928479-pick.html").read_text(encoding="utf-8")
    post, comments = parse_post_page(html, SELECTORS)
    assert (post.username, post.likes, post.replies) == ("zuck", 2410, 556)
    assert len(comments) == 6
    assert post.comments_has_next_page is True
    assert post.comments_cursor_available is True
    assert '"has_next_page":true' in html
