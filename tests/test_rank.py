import pytest
from core.scraper import rank_posts
from tests.helpers import make_post_html
from tests.test_parser import read


def page(code, username, likes, reply_count):
    return make_post_html(replies=[{'username': 'r', 'text': 'bình luận đủ dài', 'likes': 3}],
                          code=code, username=username, likes=likes, reply_count=reply_count)


def url(code, username):
    return f'https://www.threads.com/@{username}/post/{code}'


PAGES = {
    url('AAA', 'a'): page('AAA', 'a', 100, 0),    # điểm 100
    url('BBB', 'b'): page('BBB', 'b', 40, 30),    # điểm 40 + 3*30 = 130
    url('CCC', 'c'): read('post_loginwall.html'),  # bị chắn
}


def fetcher(pages, calls=None):
    def fetch(u, **kw):
        if calls is not None:
            calls.append(u)
        return pages[u]
    return fetch


def test_ranks_by_likes_plus_weighted_replies_and_reports_failures():
    res = rank_posts(list(PAGES), delay_s=0, fetch=fetcher(PAGES))
    assert [r.post.username for r in res.ranked] == ['b', 'a']
    assert [r.score for r in res.ranked] == [130, 100]
    assert [(u, e.code) for u, e in res.failed] == [(url('CCC', 'c'), 'LOGIN_WALL')]


def test_duplicate_links_are_fetched_once():
    calls = []
    rank_posts([url('AAA', 'a'), url('AAA', 'a') + '?xmt=1'], delay_s=0, fetch=fetcher(PAGES, calls))
    assert calls == [url('AAA', 'a')]


def test_bad_link_is_recorded_and_never_fetched():
    calls = []
    res = rank_posts(['https://evil.com/x', url('AAA', 'a')], delay_s=0, fetch=fetcher(PAGES, calls))
    assert [e.code for _, e in res.failed] == ['BAD_URL'] and calls == [url('AAA', 'a')] and len(res.ranked) == 1


def test_caps_links_per_run_at_20_and_reports_skipped():
    many = {url(f'P{i}', 'u'): page(f'P{i}', 'u', i, 0) for i in range(25)}
    calls = []
    res = rank_posts(list(many), delay_s=0, fetch=fetcher(many, calls))
    assert len(calls) == 20 and res.skipped == 5


def test_sleeps_between_requests_only():
    slept = []
    rank_posts([url('AAA', 'a'), url('BBB', 'b')], delay_s=1.5, fetch=fetcher(PAGES), sleep=slept.append)
    assert slept == [1.5]
