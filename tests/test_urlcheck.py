import pytest
from core.urlcheck import validate_threads_url
from core.errors import ScrapeError

def test_accepts_threads_and_strips_tracking():
    assert validate_threads_url('https://www.threads.com/@a/post/ABC?xmt=1#x') == 'https://www.threads.com/@a/post/ABC'
    assert validate_threads_url('https://threads.net/@a/post/ABC') == 'https://threads.net/@a/post/ABC'

@pytest.mark.parametrize('bad', ['https://threads.com.evil.com/@a/post/ABC', 'http://127.0.0.1/@a', 'javascript:alert(1)', 'https://example.com/', 'ftp://threads.com/@a'])
def test_rejects_non_threads(bad):
    with pytest.raises(ScrapeError) as e:
        validate_threads_url(bad)
    assert e.value.code == 'BAD_URL'
