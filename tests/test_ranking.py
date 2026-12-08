import pytest
from core.numbers import parse_count
from core.ranking import filter_and_rank, best_hit
from tests.helpers import c, hit


@pytest.mark.parametrize('s,n', [('98', 98), ('5,2K', 5200), ('1.2K', 1200), ('1,234', 1234), ('2M', 2000000), ('', 0), (None, 0)])
def test_parse_count(s, n):
    assert parse_count(s) == n


def test_parse_count_rejects_garbage():
    with pytest.raises(ValueError):
        parse_count('abc')


def test_filter_and_rank_dedupes_drops_short_and_cuts():
    cs = [c('a', 'hay quá', 50), c('a', 'hay quá', 50), c('b', 'ok', 900), c('c', 'bình luận dài', 10), c('d', 'xin chào mọi người', 200)]
    out = filter_and_rank(cs, max_comments=2, sort='likes', min_likes=20)
    assert [x.username for x in out] == ['d', 'a']


def test_fewer_than_requested_returns_actual():
    assert len(filter_and_rank([c('a', 'đủ dài', 5)], max_comments=7)) == 1


def test_best_hit_weights_replies():
    hits = [hit(likes=100, replies=0), hit(likes=40, replies=30)]
    assert best_hit(hits) is hits[1]
