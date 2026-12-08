import json
from scrape_cli import main
from tests.test_parser import read

URL = 'https://www.threads.com/@a/post/X'


def fake(html):
    return lambda url, **kw: html


def test_post_prints_actual_count(capsys):
    assert main(['post', URL, '--max', '20'], fetch=fake(read('real_post.html'))) == 0
    assert 'Lấy được 8/20 comment' in capsys.readouterr().out


def test_login_wall_prints_error_and_no_data(capsys):
    assert main(['post', URL], fetch=fake(read('post_loginwall.html'))) == 2
    cap = capsys.readouterr()
    assert 'LỖI LOGIN_WALL' in cap.err and cap.out == ''


def test_dump_html_saves_raw_page(tmp_path):
    main(['search', 'tâm sự', '--dump-html', '--dump-dir', str(tmp_path)], fetch=fake(read('search_ok.html')))
    assert len(list(tmp_path.glob('*.html'))) == 1


def test_best_prints_exactly_one_hit(capsys):
    main(['search', 'tâm sự', '--best'], fetch=fake(read('search_ok.html')))
    assert capsys.readouterr().out.count('https://') == 1


def test_search_prints_found_count(capsys):
    assert main(['search', 'tâm sự'], fetch=fake(read('search_ok.html'))) == 0
    assert 'Tìm thấy 3 bài' in capsys.readouterr().out


def test_json_output_reports_real_counts(capsys):
    assert main(['post', URL, '--max', '20', '--json'], fetch=fake(read('real_post.html'))) == 0
    data = json.loads(capsys.readouterr().out)
    assert data['requested'] == 20 and data['returned'] == 8 and len(data['comments']) == 8


def test_unexpected_error_is_reported_not_traceback(capsys):
    def boom(url, **kw):
        raise RuntimeError('chromium chưa cài')
    assert main(['post', URL], fetch=boom) == 2
    cap = capsys.readouterr()
    assert 'LỖI KHÁC' in cap.err and 'chromium chưa cài' in cap.err and cap.out == ''


def test_malformed_url_is_bad_url_not_traceback(capsys):
    assert main(['post', 'http://[invalid'], fetch=fake(read('real_post.html'))) == 2
    cap = capsys.readouterr()
    assert 'LỖI BAD_URL' in cap.err and cap.out == ''


def test_tests_never_write_to_the_real_log():
    from scrape_cli import LOG_PATH, ROOT
    assert LOG_PATH != ROOT / 'logs' / 'scrape.log'


def test_log_records_result_and_host_but_not_content():
    from scrape_cli import LOG_PATH
    main(['post', URL], fetch=fake(read('real_post.html')))
    line = LOG_PATH.read_text(encoding='utf-8').strip().splitlines()[-1]
    assert line.endswith('\tpost\tOK\twww.threads.com') and 'candles' not in line


from tests.test_rank import PAGES, url  # noqa: E402


def pages_fetch(u, **kw):
    return PAGES[u]


def test_pick_prints_ranking_and_best_post(capsys):
    assert main(['pick', url('AAA', 'a'), url('BBB', 'b'), '--delay', '0'], fetch=pages_fetch) == 0
    out = capsys.readouterr().out
    assert out.index('@b') < out.index('@a') and 'điểm 130' in out and 'Lấy được 1/7 comment' in out


def test_pick_reads_links_from_file_ignoring_comments_and_blanks(tmp_path, capsys):
    f = tmp_path / 'links.txt'
    f.write_text(f'# danh sách\n\n{url("AAA", "a")}\n{url("BBB", "b")}\n', encoding='utf-8')
    assert main(['pick', '--file', str(f), '--delay', '0'], fetch=pages_fetch) == 0
    assert 'Xếp hạng 2 bài' in capsys.readouterr().out


def test_pick_reports_failed_links_on_stderr_but_still_succeeds(capsys):
    assert main(['pick', url('AAA', 'a'), url('CCC', 'c'), '--delay', '0'], fetch=pages_fetch) == 0
    cap = capsys.readouterr()
    assert 'LOGIN_WALL' in cap.err and '@a' in cap.out


def test_pick_all_failed_is_error_with_no_data(capsys):
    assert main(['pick', url('CCC', 'c'), '--delay', '0'], fetch=pages_fetch) == 2
    cap = capsys.readouterr()
    assert 'LỖI LOGIN_WALL' in cap.err and cap.out == ''


def test_pick_without_any_link_is_an_error(capsys):
    assert main(['pick'], fetch=pages_fetch) == 2
    assert 'LỖI BAD_URL' in capsys.readouterr().err
