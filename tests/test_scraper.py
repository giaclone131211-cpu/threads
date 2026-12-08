import pytest
from urllib.parse import urlsplit, parse_qs
from core.scraper import scrape_post, scrape_topic, search_url, rank_posts
from core.errors import ScrapeError
from tests.test_parser import read


def fake(html):
    return lambda url, **kw: html


def test_scrape_post_sorted_by_likes():
    post, cs = scrape_post('https://www.threads.com/@a/post/X', max_comments=7, fetch=fake(read('real_post.html')))
    assert [x.likes for x in cs] == sorted([x.likes for x in cs], reverse=True) and len(cs) == 7


def test_scrape_post_requests_broad_comment_sample_before_ranking():
    calls = []
    html = read('real_post.html')

    def fetch(url, **kwargs):
        calls.append(kwargs)
        return html

    scrape_post('https://www.threads.com/@a/post/X', max_comments=12, fetch=fetch, progress_callback=lambda _p: None)
    assert calls[0]['target_comments'] == 50  # tải mẫu rộng trước, sau đó mới lấy top N theo tim
    assert callable(calls[0]['progress_callback'])


def test_scrape_post_uses_validated_url():
    post, _ = scrape_post('https://www.threads.com/@a/post/X?xmt=1', fetch=fake(read('real_post.html')))
    assert post.url == 'https://www.threads.com/@a/post/X'


def test_scrape_post_filtered_to_nothing_is_no_comments():
    with pytest.raises(ScrapeError) as e:
        scrape_post('https://www.threads.com/@a/post/X', min_likes=10000, fetch=fake(read('real_post.html')))
    assert e.value.code == 'NO_COMMENTS'


def test_bad_url_never_reaches_fetch():
    called = []
    with pytest.raises(ScrapeError) as e:
        scrape_post('https://threads.com.evil.com/x', fetch=lambda *a, **k: called.append(1))
    assert e.value.code == 'BAD_URL' and not called


def test_scrape_topic_filters_and_caps():
    hits = scrape_topic('tâm sự', min_interactions=1000, fetch=fake(read('search_ok.html')))
    assert hits and all(h.likes + h.replies >= 1000 for h in hits) and len(hits) <= 20


def test_scrape_topic_limit_is_capped_at_20_and_honored():
    assert len(scrape_topic('tâm sự', limit=2, fetch=fake(read('search_ok.html')))) == 2


def test_scrape_topic_nothing_passes_filter_is_no_results():
    with pytest.raises(ScrapeError) as e:
        scrape_topic('tâm sự', min_interactions=10**9, fetch=fake(read('search_ok.html')))
    assert e.value.code == 'NO_RESULTS'


def test_search_url_carries_keyword():
    assert parse_qs(urlsplit(search_url('tâm sự công sở')).query)['q'] == ['tâm sự công sở']


def test_rank_posts_reports_progress_without_changing_results():
    from tests.test_rank import PAGES, fetcher, url
    events = []
    result = rank_posts([url('AAA', 'a'), url('BBB', 'b')], delay_s=0,
                        fetch=fetcher(PAGES), progress_callback=events.append)
    assert len(result.ranked) == 2
    assert events[0]['phase'] == 'scraping' and events[0]['completed'] == 0
    assert any(event['phase'] == 'ranking' for event in events)
    assert events[-1]['phase'] == 'done' and events[-1]['completed'] == 2


def test_pick_keeps_post_even_when_no_comments_are_available():
    from tests.helpers import make_post_html
    from tests.test_rank import url
    empty_page = make_post_html(replies=[], likes=17, reply_count=0)
    result = rank_posts([url('EMPTY', 'no_replies')], delay_s=0,
                        fetch=lambda _url, **_kw: empty_page)
    assert len(result.ranked) == 1
    assert result.ranked[0].post.username == 'cohen.space'
    assert result.ranked[0].score == 17
    assert result.ranked[0].comments == []


def test_scrape_post_selects_most_liked_comments_from_full_loaded_sample():
    from tests.helpers import make_post_html
    html = make_post_html(replies=[
        {'username': 'low', 'text': 'Bình luận ít tim nhất', 'likes': 2},
        {'username': 'high', 'text': 'Bình luận nhiều tim nhất', 'likes': 900},
        {'username': 'middle', 'text': 'Bình luận ở giữa', 'likes': 75},
        {'username': 'next', 'text': 'Bình luận tiếp theo', 'likes': 40},
    ])
    _post, comments = scrape_post('https://www.threads.com/@a/post/X', max_comments=3, fetch=fake(html))
    assert [(comment.username, comment.likes) for comment in comments] == [
        ('high', 900), ('middle', 75), ('next', 40),
    ]
