"""crawl_engine の巡回・CSV出力テスト。ローカルに立てたHTTPサーバーを相手に実行する。"""

import csv
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import crawl_engine as ce


@pytest.fixture
def site(monkeypatch, tmp_path):
    """pages に {パス: 本文 または (ステータス, ヘッダー, 本文)} を入れて使う簡易サイト。"""
    pages, requested = {}, []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            requested.append(self.path)
            page = pages.get(self.path, (404, {}, ''))
            if callable(page):
                page = page(self)
            status, headers, body = page if isinstance(page, tuple) else (200, {}, page)
            body = body.encode('utf-8') if isinstance(body, str) else body
            self.send_response(status)
            for k, v in {'Content-Type': 'text/html; charset=utf-8', **headers}.items():
                self.send_header(k, v)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True).start()
    monkeypatch.setenv('NO_PROXY', '*')
    monkeypatch.setenv('no_proxy', '*')
    monkeypatch.setattr('crawler_common.get_app_dir', lambda: str(tmp_path))
    monkeypatch.setattr(ce, 'get_app_dir', lambda: str(tmp_path))

    class Site:
        port = server.server_port
        base = f'http://127.0.0.1:{server.server_port}'
        out = str(tmp_path / 'out.csv')
        log = []

        def run(self, runner=ce.run_crawler, stop=None, log_fn=None, **overrides):
            config = dict(start_url=self.base + '/', output_csv=self.out, max_pages=50,
                          delay_sec=0, timeout_sec=5, retry_count=1, retry_delay_sec=0,
                          respect_robots=False)
            config.update(overrides)
            self.log = []
            done = []
            runner(config, log_fn or self.log.append, done.append, stop or threading.Event())
            assert len(done) == 1  # GUI のボタン復帰のため必ず1回呼ばれる
            self.saved = done[0]
            if self.saved is None:
                return None
            with open(self.saved, encoding='utf-8-sig', newline='') as f:
                return list(csv.DictReader(f))

    s = Site()
    s.pages, s.requested = pages, requested
    yield s
    server.shutdown()
    server.server_close()


def paths(site, rows):
    return [r['url'].replace(site.base, '') for r in rows]


def test_crawl_and_csv_layout(site):
    site.pages.update({
        '/': '<title>トップ</title><a href="/about/">a</a><a href="/none/">x</a>',
        '/about/': '<title>会社概要</title><meta name="description" content="説明"><h1>見出し</h1>',
    })
    rows = site.run()
    assert paths(site, rows) == ['/', '/about/', '/none/']
    assert (rows[0]['seg0'], rows[1]['seg0'], rows[1]['seg1']) == ('トップ', '', '会社概要')
    assert (rows[1]['description'], rows[1]['h1'], rows[2]['status']) == ('説明', '見出し', '404')


def test_broken_link_does_not_abort(site):
    site.pages.update({'/': '<a href="http://[bad">x</a><a href="/a/">a</a>', '/a/': 'A'})
    assert paths(site, site.run()) == ['/', '/a/']


def test_start_url_redirect_to_other_host_is_followed(site):
    other = f'localhost:{site.port}'

    def top(handler):
        if handler.headers['Host'] != other:
            return 301, {'Location': f'http://{other}/'}, ''
        return '<title>T</title><a href="/a/">a</a>'

    site.pages.update({'/': top, '/a/': 'A'})
    rows = site.run()
    assert [r['url'] for r in rows] == [f'http://{other}/', f'http://{other}/a/']


def test_later_redirect_to_other_host_is_skipped(site):
    site.pages.update({
        '/': '<a href="/out/">o</a>',
        '/out/': (302, {'Location': f'http://localhost:{site.port}/x/'}, ''),
        '/x/': '<a href="/y/">y</a>',
    })
    assert paths(site, site.run()) == ['/']


def test_redirect_into_excluded_dir_is_not_recorded(site):
    site.pages.update({
        '/': '<a href="/go/">g</a>',
        '/go/': (302, {'Location': '/news/1/'}, ''),
        '/news/1/': 'N',
    })
    assert paths(site, site.run(exclude_dirs=['/news/'])) == ['/']


def test_max_pages_counts_only_fetched_pages(site):
    site.pages.update({
        '/robots.txt': 'User-agent: *\nDisallow: /a',
        '/': ''.join(f'<a href="/{p}/">x</a>' for p in ('a1', 'a2', 'b', 'c', 'd')),
        '/b/': 'B', '/c/': 'C', '/d/': 'D',
    })
    # robots でスキップした /a1/ /a2/ は上限に数えない
    assert paths(site, site.run(respect_robots=True, max_pages=3)) == ['/', '/b/', '/c/']


@pytest.mark.parametrize('robots', [
    '\ufeffUser-agent: *\nDisallow: /a/',                                    # BOM付き
    'User-agent: SiteCrawlerBot\nDisallow: /a/\n\nUser-agent: *\nDisallow:',  # 名指しの指定
])
def test_robots_rules_are_respected(site, robots):
    site.pages.update({'/robots.txt': (200, {'Content-Type': 'text/plain'}, robots),
                       '/': '<a href="/a/">a</a><a href="/b/">b</a>', '/a/': 'A', '/b/': 'B'})
    assert paths(site, site.run(respect_robots=True)) == ['/', '/b/']


def test_robots_blocked_page_does_not_become_representative(site):
    site.pages.update({
        '/robots.txt': 'User-agent: *\nDisallow: /news/1/',
        '/': '<a href="/news/1/">1</a><a href="/news/2/">2</a><a href="/news/3/">3</a>',
        '/news/2/': '<title>N2</title>', '/news/3/': 'N3',
    })
    rows = site.run(respect_robots=True, collapse_dirs=['/news/'])
    assert paths(site, rows) == ['/', '/news/2/']
    assert rows[1]['title'] == ''


def test_relative_links_in_include_are_resolved_per_page(site):
    inc = '<script>$("#h").load("/inc.html #nav")</script>'
    site.pages.update({
        '/': inc + '<a href="/d/">d</a>', '/d/': inc,
        '/inc.html': '<a href="sub/">s</a>', '/sub/': 'S', '/d/sub/': 'DS',
    })
    assert set(paths(site, site.run())) == {'/', '/d/', '/sub/', '/d/sub/'}
    assert site.requested.count('/inc.html') == 1


def test_missing_output_folder_is_reported_before_crawling(site, tmp_path):
    site.pages['/'] = 'T'
    assert site.run(output_csv=str(tmp_path / 'none' / 'x.csv')) is None
    assert site.requested == []
    assert any('開始できません' in t for t in site.log)


def test_csv_locked_during_crawl_is_saved_under_another_name(site, tmp_path):
    def lock_and_serve(handler):
        os.mkdir(site.out)  # 巡回中に書き込めなくなった状態を再現
        return '<title>T</title>'

    site.pages['/'] = lock_and_serve
    rows = site.run()
    assert len(rows) == 1
    assert site.saved != site.out and os.path.dirname(site.saved) == str(tmp_path)


def test_results_are_saved_when_unexpected_error_occurs(site, monkeypatch):
    site.pages.update({'/': '<a href="/a/">a</a>', '/a/': 'A'})
    original = ce.extract_links

    def fail_on_second(html, url, *args):
        if url.endswith('/a/'):
            raise RuntimeError('boom')
        return original(html, url, *args)

    monkeypatch.setattr(ce, 'extract_links', fail_on_second)
    assert paths(site, site.run()) == ['/', '/a/']
    assert any('boom' in t for t in site.log)


def test_stop_is_immediate_and_keeps_results(site):
    site.pages.update({'/': '<a href="/a/">a</a>', '/a/': 'A'})
    stop = threading.Event()

    def log(text):
        if 'OK' in text:
            stop.set()

    started = time.monotonic()
    rows = site.run(stop=stop, log_fn=log, delay_sec=30)
    assert paths(site, rows) == ['/']
    assert time.monotonic() - started < 5


def test_query_is_ignored_by_default_and_kept_on_request(site):
    site.pages.update({
        '/': '<a href="/i.php?id=1">1</a><a href="/i.php?id=2&utm_source=x">2</a>',
        '/i.php': 'X', '/i.php?id=1': '<title>1</title>', '/i.php?id=2': '<title>2</title>',
    })
    assert paths(site, site.run()) == ['/', '/i.php']
    assert paths(site, site.run(keep_query=True)) == ['/', '/i.php?id=1', '/i.php?id=2']


def test_filters_apply_to_query_urls(site):
    site.pages.update({
        '/': '<a href="/l/?page=2">p</a><a href="/news/?id=1">1</a><a href="/news/?id=2">2</a>',
        '/l/?page=2': 'P', '/news/?id=1': 'N', '/news/?id=2': 'N',
    })
    rows = site.run(keep_query=True, skip_pagination=True, collapse_dirs=['/news/'])
    assert paths(site, rows) == ['/', '/news/?id=1']


def test_basic_auth_works_without_leaking_password(site, tmp_path):
    seen = []

    def top(handler):
        seen.append(handler.headers.get('Authorization'))
        if not seen[-1]:
            return 401, {}, ''
        return '<title>T</title><a href="/a/">a</a>'

    site.pages.update({'/': top, '/a/': 'A'})
    rows = site.run(start_url=f'http://user:s3cret@127.0.0.1:{site.port}/')
    assert paths(site, rows) == ['/', '/a/']
    assert seen == ['Basic dXNlcjpzM2NyZXQ=']
    for folder, _dirs, files in os.walk(tmp_path):
        for name in files:
            with open(os.path.join(folder, name), encoding='utf-8') as f:
                assert 's3cret' not in f.read()


def test_formula_in_title_is_neutralized(site):
    site.pages['/'] = '<title>=HYPERLINK("http://evil")</title><h1>普通</h1>'
    row = site.run()[0]
    assert row['title'] == row['seg0'] == '\'=HYPERLINK("http://evil")'
    assert row['h1'] == '普通'


def test_huge_page_is_truncated(site, monkeypatch):
    monkeypatch.setattr('crawler_common.MAX_BODY_BYTES', 1000)
    site.pages.update({'/': '<title>T</title><a href="/a/">a</a>' + 'x' * 5000 + '<a href="/b/">b</a>', '/a/': 'A'})
    assert paths(site, site.run()) == ['/', '/a/']


def test_progress_is_reported(site):
    site.pages.update({'/': '<a href="/a/">a</a>', '/a/': 'A'})
    progress = []

    def runner(config, log, done, stop):
        ce.run_crawler(config, log, done, stop, lambda *p: progress.append(p))

    site.run(runner=runner)
    assert progress[0] == (0, 1) and progress[-1] == (2, 0)


def test_checker_ignores_commented_out_library(site):
    lib = '<script src="/js/{0}@1.2.3/{0}.min.js"></script>'
    site.pages['/'] = ('<title>T</title>' + lib.format('swiper') + '<div class="swiper-slide"></div>'
                       + '<!--' + lib.format('splide') + '-->')
    rows = site.run(runner=ce.run_checker)
    assert [(r['library'], r['version'], r['status']) for r in rows] == [('Swiper', '1.2.3', '使用中')]


@pytest.mark.parametrize('override, ok', [
    ({}, True),
    ({'start_url': 'example.com'}, False),
    ({'start_url': 'https://'}, False),
    ({'start_url': 'http://[bad'}, False),
    ({'output_csv': ''}, False),
    ({'max_pages': 0}, False),
    ({'delay_sec': -1}, False),
    ({'timeout_sec': 0}, False),
    ({'retry_count': 0}, False),
])
def test_check_config(override, ok):
    config = dict(start_url='https://example.com/', output_csv='x.csv', max_pages=1,
                  delay_sec=0.5, timeout_sec=1, retry_count=1, retry_delay_sec=0)
    assert (ce.check_config({**config, **override}) is None) is ok
