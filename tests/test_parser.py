import pytest
from pathlib import Path
from core.parser import load_selectors, parse_post_page, parse_search_page
from core.errors import ScrapeError
from tests.helpers import make_post_html

FX = Path(__file__).parent / 'fixtures'


def read(name: str) -> str:
    return (FX / name).read_text(encoding='utf-8')


SEL = load_selectors()


def test_real_post_main_and_direct_replies():
    post, comments = parse_post_page(read('real_post.html'), SEL)
    assert (post.username, post.likes, post.replies) == ('zuck', 1456, 247)
    assert post.text.startswith('Pavlova with Muse')
    assert post.url == 'https://www.threads.com/@zuck/post/DfihFPxkaZ1'
    assert post.posted_at.startswith('2026-') and post.image_urls[0].startswith('https://')
    assert len(comments) == 9  # 9 trả lời trực tiếp, bỏ các trả lời lồng
    assert (comments[0].username, comments[0].text, comments[0].likes) == ('laik.newmark', 'She can add candles.', 4)
    assert 'm3n4632s0613733' not in {c.username for c in comments}
    assert any(c.text == 'Your daughter is adorable. 👍👍👍😄😄😄' for c in comments)
    assert post.comments_has_next_page is True
    assert post.comments_cursor_available is True


def test_parser_marks_explicit_login_gate_for_more_replies():
    html = make_post_html(replies=[{'username': 'a', 'text': 'Bình luận đủ dài', 'likes': 1}])
    html = html.replace('</body>', '<p>Log in to see more replies</p></body>')
    post, comments = parse_post_page(html, SEL)
    assert len(comments) == 1
    assert post.comments_access_limited is True


def test_real_logged_out_search_is_login_wall_not_no_results():
    with pytest.raises(ScrapeError) as e:
        parse_search_page(read('real_search_loggedout.html'), SEL)
    assert e.value.code == 'LOGIN_WALL'


def test_post_without_replies_is_no_comments_even_though_page_shows_login_prompt():
    html = make_post_html(replies=[]).replace('</body>', '<p>Log in or sign up for Threads</p></body>')
    with pytest.raises(ScrapeError) as e:
        parse_post_page(html, SEL)
    assert e.value.code == 'NO_COMMENTS'


def test_missing_counts_and_caption_default_to_zero_and_empty():
    html = make_post_html(replies=[{'username': 'a', 'text': None, 'likes': None}], likes=None)
    post, comments = parse_post_page(html, SEL)
    assert post.likes == 0 and comments[0].text == '' and comments[0].likes == 0


def test_nested_replies_are_not_direct_comments():
    html = make_post_html(replies=[{'username': 'a', 'text': 'trả lời trực tiếp', 'likes': 5},
                                   {'username': 'b', 'text': 'trả lời lồng', 'likes': 99, 'to': '999'}])
    _, comments = parse_post_page(html, SEL)
    assert [c.username for c in comments] == ['a']


def test_vietnamese_emoji_newline_survive():
    html = make_post_html(replies=[{'username': 'a', 'text': 'Tình yêu là chiếc ô nghiêng 🌧️\ndù ai cầm cũng ướt', 'likes': 1}])
    _, comments = parse_post_page(html, SEL)
    assert comments[0].text == 'Tình yêu là chiếc ô nghiêng 🌧️\ndù ai cầm cũng ướt'


def test_loginwall_page_without_post_is_login_wall():
    with pytest.raises(ScrapeError) as e:
        parse_post_page(read('post_loginwall.html'), SEL)
    assert e.value.code == 'LOGIN_WALL'


def test_garbage_is_parse_failed():
    with pytest.raises(ScrapeError) as e:
        parse_post_page('<html></html>', SEL)
    assert e.value.code == 'PARSE_FAILED'


def test_private_account_is_private():
    html = '<html><body><div>This account is private</div></body></html>'
    with pytest.raises(ScrapeError) as e:
        parse_post_page(html, SEL)
    assert e.value.code == 'PRIVATE'


def test_search_synthetic_dom_still_parses():
    hits = parse_search_page(read('search_ok.html'), SEL)
    assert len(hits) == 3 and hits[0].likes == 1200


def test_post_and_direct_comment_images_are_preserved():
    html = make_post_html(
        replies=[{'username': 'a', 'text': 'Bình luận có ảnh', 'likes': 1,
                  'image_urls': ['https://img.example/comment-1.jpg', 'https://img.example/comment-2.jpg']}],
        image_urls=['https://img.example/post-1.jpg', 'https://img.example/post-2.jpg'],
    )
    post, comments = parse_post_page(html, SEL)
    assert post.image_urls == ['https://img.example/post-1.jpg', 'https://img.example/post-2.jpg']
    assert comments[0].image_urls == ['https://img.example/comment-1.jpg', 'https://img.example/comment-2.jpg']


def test_post_carousel_keeps_all_ten_images_in_source_order():
    urls = [f'https://img.example/carousel-{index}.jpg' for index in range(10)]
    post, _comments = parse_post_page(make_post_html(image_urls=urls), SEL, require_comments=False)
    assert post.image_urls == urls


def test_comment_carousel_uses_all_children_without_counting_parent_cover_twice():
    """Real Threads carousel payload may expose a parent cover plus all carousel children."""
    import json

    root = {
        'code': 'ABC123', 'pk': '1111', 'user': {'username': 'author', 'profile_pic_url': None},
        'caption': {'text': 'Bài có hai ảnh'}, 'like_count': 1,
        'image_versions2': {'candidates': [{'url': 'https://cdn.example/cover-preview.jpg?size=small'}]},
        'carousel_media': [
            {'image_versions2': {'candidates': [{'url': 'https://cdn.example/photo-1.jpg?size=large'}]}},
            {'image_versions2': {'candidates': [{'url': 'https://cdn.example/photo-2.jpg?size=large'}]}},
        ],
        'text_post_app_info': {'direct_reply_count': 0},
    }
    data = {'require': [[None, None, None, [{'__bbox': {'result': {'data': {'media': root}}}}]]]}
    html = ('<html><head><link rel="canonical" href="https://www.threads.com/@author/post/ABC123"></head>'
            '<body><script type="application/json">' + json.dumps(data) + '</script></body></html>')
    post, comments = parse_post_page(html, SEL, require_comments=False)
    assert comments == []
    assert post.image_urls == [
        'https://cdn.example/photo-1.jpg?size=large',
        'https://cdn.example/photo-2.jpg?size=large',
    ]


def test_carousel_duplicate_cdn_variants_are_deduplicated_by_media_path():
    """The same carousel photo may be repeated with different CDN query tokens."""
    import json

    root = {
        'code': 'ABC123', 'pk': '1111', 'user': {'username': 'author', 'profile_pic_url': None},
        'caption': {'text': 'Bài có hai ảnh'}, 'like_count': 1,
        'carousel_media': [
            {'image_versions2': {'candidates': [{'url': 'https://cdn.example/photo-1.jpg?width=1080&token=a'}]}},
            {'image_versions2': {'candidates': [{'url': 'https://cdn.example/photo-1.jpg?width=640&token=b'}]}},
            {'image_versions2': {'candidates': [{'url': 'https://cdn.example/photo-2.jpg?width=1080&token=c'}]}},
        ],
        'text_post_app_info': {'direct_reply_count': 0},
    }
    data = {'require': [[None, None, None, [{'__bbox': {'result': {'data': {'media': root}}}}]]]}
    html = ('<html><head><link rel="canonical" href="https://www.threads.com/@author/post/ABC123"></head>'
            '<body><script type="application/json">' + json.dumps(data) + '</script></body></html>')
    post, _comments = parse_post_page(html, SEL, require_comments=False)
    assert len(post.image_urls) == 2
    assert post.image_urls[0].startswith('https://cdn.example/photo-1.jpg?')
    assert post.image_urls[1].startswith('https://cdn.example/photo-2.jpg?')
