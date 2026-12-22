#!/usr/bin/env python3
"""
crawl_engine.py
サイトクローラー / スライドライブラリチェッカーの巡回処理と CSV 出力（tkinter 非依存）。

- crawl_site   : 両ツール共通の BFS 巡回ループ。1ページごとに on_page を呼ぶ
- run_crawler  : サイトクローラーの実行（GUI からは別スレッドで呼ぶ）
- run_checker  : スライドライブラリチェッカーの実行（同上）
"""

import csv
import os
import re
import traceback
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlparse

import requests

from crawler_common import (
    BOT_NAME,
    USER_AGENT,
    SiteAuth,
    _SSLAdapter,
    decode_html,
    extract_description,
    extract_h1s,
    extract_links,
    extract_title,
    fetch_js_includes,
    fetch_with_retry,
    get_app_dir,
    get_path_segments,
    is_html_response,
    load_robots,
    normalize_url,
    path_in_dirs,
    setup_run_logging,
    split_credentials,
    strip_comments,
    url_path,
    wait,
)
from slide_libs import detect_slide_libs


@dataclass
class Page:
    """巡回した1ページ。取得に失敗したページは html が None になる。"""
    count: int
    url: str                        # 記録用URL（正常時はリダイレクト後のURL）
    status: object                  # HTTPステータス（int） / 'TIMEOUT' / 'ERROR'
    html: str = None                # コメント除去済みのHTML
    is_representative: bool = False  # 「まとめ」の代表ページか


def check_config(config):
    """入力値を検証し、問題があればエラーメッセージを、なければ None を返す。"""
    try:
        parsed = urlparse(config['start_url'])
        valid = parsed.scheme in ('http', 'https') and bool(parsed.hostname)
    except ValueError:
        valid = False
    if not valid:
        return 'URLは http:// または https:// で始まる正しい形式で入力してください'
    if not config['output_csv']:
        return 'CSVの保存先を指定してください'
    if config['max_pages'] < 1:
        return '最大ページ数は1以上にしてください'
    if config['delay_sec'] < 0 or config['retry_delay_sec'] < 0:
        return 'リクエスト間隔・リトライ待機は0以上にしてください'
    if config['timeout_sec'] <= 0:
        return 'タイムアウトは1以上にしてください'
    if config['retry_count'] < 1:
        return '試行回数は1以上にしてください'
    return None


# ========================================
# 巡回ループ
# ========================================
def crawl_site(config, session, log_fn, stop_event, on_page, on_progress=None):
    """開始URLから同一ドメインを幅優先で巡回し、1ページごとに on_page(Page) を呼ぶ。

    on_progress(取得ページ数, 残りのURL数) を渡すと、進み具合を随時通知する。
    同時接続は意図的に1本に制限している。並列化するとサーバ負荷が
    delay 設定を簡単に突破するため。

    戻り値: {'fetched': 取得ページ数, 'filter': 除外件数, 'collapse': まとめ件数}
    """
    keep_query      = config.get('keep_query', False)
    start_url       = normalize_url(config['start_url'], keep_query)
    max_pages       = config['max_pages']
    timeout_sec     = config['timeout_sec']
    exclude_dirs    = config.get('exclude_dirs', [])
    collapse_dirs   = config.get('collapse_dirs', [])
    wp_auto_detect  = config.get('wp_auto_detect', False)
    skip_pagination = config.get('skip_pagination', False)

    site        = urlparse(start_url)
    base_domain = site.netloc

    log_fn(f'開始URL: {start_url}')
    log_fn(f'ドメイン: {base_domain} / 最大ページ数: {max_pages}')
    log_fn(f'試行回数: {config["retry_count"]}回 / リトライ待機: {config["retry_delay_sec"]}秒')
    if exclude_dirs:
        log_fn(f'除外ディレクトリ: {", ".join(exclude_dirs)}')
    if collapse_dirs:
        log_fn(f'まとめるディレクトリ: {", ".join(collapse_dirs)}')
    if wp_auto_detect:
        log_fn('WordPress投稿自動まとめ: ON')
    if skip_pagination:
        log_fn('ページネーションスキップ: ON')
    if keep_query:
        log_fn('クエリ（?以降）の違いを区別: ON')
    log_fn('-' * 60)

    def setup_robots(parsed):
        """robots.txt を読み、(パーサ, 実際に使うリクエスト間隔) を返す"""
        delay = config['delay_sec']
        if not config['respect_robots']:
            return None, delay
        robots = load_robots(session, f'{parsed.scheme}://{parsed.netloc}', timeout_sec, log_fn)
        crawl_delay = robots.crawl_delay(BOT_NAME)
        if crawl_delay and float(crawl_delay) > delay:
            log_fn(f'robots.txt の Crawl-delay={crawl_delay}秒を採用（設定値 {delay}秒より優先）')
            delay = float(crawl_delay)
        return robots, delay

    rp, delay = setup_robots(site)

    def is_allowed(url):
        return rp is None or rp.can_fetch(BOT_NAME, url)

    def is_filtered(url):
        """除外ディレクトリ・ページネーション"""
        if path_in_dirs(url, exclude_dirs):
            return True
        if not skip_pagination:
            return False
        return bool(re.search(r'/page/\d+(/|$)', url_path(url))
                    or re.search(r'(^|&)paged?=\d+(&|$)', urlparse(url).query))

    def collapse_group(url):
        """「まとめ」の対象ならグループ名を、対象外なら None を返す"""
        path = url_path(url)
        for d in collapse_dirs:
            if path_in_dirs(url, [d]) and (path.rstrip('/') != d.rstrip('/') or urlparse(url).query):
                return f'manual:{d}'
        if wp_auto_detect:
            m = re.search(r'/\d{4}/\d{2}/', path)
            if m:
                return f'wp:{path[:m.start()]}/'
        return None

    queue     = deque([start_url])
    queued    = {start_url}   # これまでにキューへ入れたURL（重複追加の防止）
    visited   = set()
    collapsed = set()         # 代表ページを取得済みのまとめグループ
    include_cache = {}
    stats = {'fetched': 0, 'filter': 0, 'collapse': 0}

    while queue and stats['fetched'] < max_pages:
        if on_progress:
            on_progress(stats['fetched'], len(queue))
        if stop_event.is_set():
            break

        url = queue.popleft()
        if url in visited:
            continue
        visited.add(url)

        if is_filtered(url):
            log_fn(f'[SKIP:フィルタ] {url}')
            stats['filter'] += 1
            continue
        # robots で禁止されたURLを代表にしないよう、まとめ判定より先に確認する
        if not is_allowed(url):
            log_fn(f'[SKIP:robots] {url}')
            continue
        group = collapse_group(url)
        if group in collapsed:
            log_fn(f'[SKIP:まとめ] {url}')
            stats['collapse'] += 1
            continue
        if group:
            collapsed.add(group)

        resp, error = fetch_with_retry(session, url, timeout_sec, config['retry_count'],
                                       config['retry_delay_sec'], log_fn, stop_event)
        if error == 'STOPPED':
            break

        if resp is None:
            stats['fetched'] += 1
            status = 'TIMEOUT' if error == 'TIMEOUT' else 'ERROR'
            log_fn(f'[{stats["fetched"]:4d}] {status} {url}')
            on_page(Page(stats['fetched'], url, status))
            wait(delay, stop_event)
            continue

        final_url = normalize_url(resp.url, keep_query)
        if final_url != url:
            if final_url in visited:
                log_fn(f'       SKIP:リダイレクト先処理済 {url} → {final_url}')
                wait(delay, stop_event)
                continue
            visited.add(final_url)

            final = urlparse(final_url)
            if url == start_url:
                # 開始URLが別ドメインへ転送される場合（wwwの有無など）は、
                # 転送先をクロール対象のサイトとして扱う
                if final.netloc != base_domain:
                    log_fn(f'開始URLが {final.netloc} へ転送されたため、このドメインを対象にします')
                    base_domain = final.netloc
                    rp, delay = setup_robots(final)
                site = final
            if final.netloc != base_domain:
                log_fn(f'       SKIP:外部リダイレクト {url} → {final_url}')
                wait(delay, stop_event)
                continue
            if is_filtered(final_url) or not is_allowed(final_url):
                log_fn(f'       SKIP:リダイレクト先が対象外 {url} → {final_url}')
                wait(delay, stop_event)
                continue

        stats['fetched'] += 1
        count = stats['fetched']

        if resp.status_code != 200:
            log_fn(f'[{count:4d}] HTTP_{resp.status_code} {url}')
            on_page(Page(count, url, resp.status_code))
            wait(delay, stop_event)
            continue

        if not is_html_response(resp):
            log_fn(f'[{count:4d}] SKIP:非HTML ({resp.headers.get("Content-Type", "")}) {url}')
            wait(delay, stop_event)
            continue

        html = strip_comments(decode_html(resp))
        on_page(Page(count, final_url, 200, html, is_representative=bool(group)))

        links = extract_links(html, final_url, base_domain, keep_query)
        links |= fetch_js_includes(session, html, final_url, base_domain, timeout_sec,
                                   delay, include_cache, log_fn, is_allowed, stop_event, keep_query)
        for link in sorted(links):
            # https のサイト内に残る http リンクは https に揃える（同じページの二重取得を防ぐ）
            if site.scheme == 'https' and link.startswith('http://'):
                link = 'https://' + link[len('http://'):]
            if link in visited or link in queued or is_filtered(link):
                continue
            if collapse_group(link) in collapsed:
                continue
            queue.append(link)
            queued.add(link)

        wait(delay, stop_event)

    if on_progress:
        on_progress(stats['fetched'], len(queue))
    if stop_event.is_set():
        log_fn('\n⛔ 中断されました（ここまでの結果を保存します）')
    elif queue:
        log_fn(f'最大ページ数に達しました（未取得のURL: {len(queue)}件）')
    return stats


# ========================================
# CSV 出力
# ========================================
def check_csv_writable(path):
    """CSV に書き込めるか巡回前に確認する。書き込めなければ OSError を送出する。"""
    existed = os.path.exists(path)
    with open(path, 'a', encoding='utf-8-sig'):
        pass
    if not existed:
        os.remove(path)


def _safe_cell(value):
    """Excel が数式として実行しうる文字で始まる値の先頭に ' を付ける。

    title 等は巡回先のサイトが自由に決められるため、CSVを開いただけで
    数式が動くこと（CSVインジェクション）を防ぐ。
    """
    if isinstance(value, str) and value.startswith(('=', '+', '-', '@')):
        return "'" + value
    return value


def write_csv(path, fieldnames, rows, log_fn):
    """CSV を書き出し、実際の保存先を返す。

    巡回中に Excel で開かれた等で書き込めない場合は、結果を失わないよう
    日時を付けた別名（同じフォルダ → exe と同じフォルダの順）で保存する。
    """
    stem, ext = os.path.splitext(path)
    alt = f'{stem}_{datetime.now():%Y%m%d_%H%M%S}{ext}'
    candidates = [path, alt, os.path.join(get_app_dir(), os.path.basename(alt))]
    for i, target in enumerate(candidates):
        try:
            with open(target, 'w', newline='', encoding='utf-8-sig') as f:
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows({k: _safe_cell(v) for k, v in row.items()} for row in rows)
            return target
        except OSError as e:
            if i == len(candidates) - 1:
                raise
            log_fn(f'⚠ {target} に保存できないため、別の場所に保存します: {e}')


def crawl_rows(results):
    """クロール結果を (列名, 行) に変換する。

    seg0=ルート, seg1=第1階層, ... とし、タイトルを最下層のセルに置く。
    """
    depths = [len(get_path_segments(r['url'])) for r in results]
    segs = [f'seg{i}' for i in range(max(depths, default=0) + 1)]
    rows = [{**dict.fromkeys(segs, ''), f'seg{d}': r['title'], **r} for d, r in zip(depths, results)]
    return segs + ['url', 'status', 'title', 'description', 'h1'], rows


# ========================================
# 実行
# ========================================
def _log_traceback(log_fn):
    log_fn('=' * 60)
    log_fn('❌ 予期しないエラーで中断しました:')
    for line in traceback.format_exc().rstrip().splitlines():
        log_fn('  ' + line)


def _run(prefix, config, log_fn, done_fn, stop_event, progress_fn, make_on_page, to_csv, summarize):
    """ログ設定・例外処理・CSV保存・後始末を担う共通の実行処理。

    巡回中に予期しない例外が出ても、それまでの結果は必ず保存する。
    done_fn には保存した CSV のパス（保存できなければ None）を渡す。
    """
    log_file = None
    saved = None
    try:
        log_fn, log_file, log_path = setup_run_logging(prefix, log_fn)
        try:
            check_csv_writable(config['output_csv'])
        except OSError as e:
            log_fn('❌ CSVファイルに書き込めないため開始できません。')
            log_fn('   保存先フォルダがあるか、Excel等で開いていないか確認してください:')
            log_fn(f'  {e}')
            return

        results = []
        stats = None
        with requests.Session() as session:
            session.headers.update({'User-Agent': USER_AGENT})
            session.mount('https://', _SSLAdapter())
            # URL の認証情報（user:pass@）は切り離し、対象サイトへの送信にだけ使う
            start_url, credentials = split_credentials(config['start_url'])
            config = {**config, 'start_url': start_url}
            if credentials:
                session.auth = SiteAuth(start_url, credentials)
            try:
                stats = crawl_site(config, session, log_fn, stop_event,
                                   make_on_page(results, session, log_fn), progress_fn)
            except Exception:
                _log_traceback(log_fn)
                if not results:
                    return
                log_fn('ここまでの結果を保存します')

        fieldnames, rows = to_csv(results)
        saved = write_csv(config['output_csv'], fieldnames, rows, log_fn)
        log_fn('=' * 60)
        if stats is not None:
            summarize(results, stats, log_fn)
        log_fn(f'   保存先: {saved}')
        log_fn(f'   ログ: {log_path}')
    except Exception:
        _log_traceback(log_fn)
    finally:
        if log_file is not None:
            log_file.close()
        done_fn(saved)


def run_crawler(config, log_fn, done_fn, stop_event, progress_fn=None):
    """サイトクローラー: 各ページの title / description / h1 を CSV に出力する。"""
    def make_on_page(results, session, log):
        def on_page(page):
            row = {'url': page.url, 'status': page.status, 'title': '', 'description': '', 'h1': ''}
            # まとめの代表ページは、ツリー構造の代表として残すだけなのでメタデータを空にする
            if page.html is not None and not page.is_representative:
                row['title']       = extract_title(page.html)
                row['description'] = extract_description(page.html)
                row['h1']          = ', '.join(extract_h1s(page.html))
            results.append(row)
            if page.html is not None:
                log(f'[{page.count:4d}] OK{" (まとめ代表)" if page.is_representative else ""} {page.url}')
        return on_page

    def summarize(results, stats, log):
        log(f'✅ クロール完了: {len(results)}ページ')
        if stats['filter']:
            log(f'   フィルタでスキップ: {stats["filter"]}件')
        if stats['collapse']:
            log(f'   まとめでスキップ: {stats["collapse"]}件')

    _run('crawl', config, log_fn, done_fn, stop_event, progress_fn, make_on_page, crawl_rows, summarize)


def run_checker(config, log_fn, done_fn, stop_event, progress_fn=None):
    """スライドライブラリチェッカー: 検出したライブラリを CSV に出力する。"""
    def make_on_page(results, session, log):
        version_cache = {}  # JS/CSS ファイルのバージョンキャッシュ（URL → バージョン文字列）

        def on_page(page):
            if page.html is None:
                return
            detected = detect_slide_libs(page.html, page.url, session,
                                         config['timeout_sec'], version_cache)
            title = extract_title(page.html)
            for d in detected:
                log(f'[{page.count:4d}] ✅ {d["name"]} v{d["version"] or "不明"} [{d["status"]}] {page.url}')
                results.append({
                    'url':      page.url,
                    'title':    title,
                    'library':  d['name'],
                    'version':  d['version'],
                    'status':   d['status'],
                    'load_url': d['load_url'],
                })
            if not detected:
                log(f'[{page.count:4d}] — {page.url}')
        return on_page

    def to_csv(results):
        return ['url', 'title', 'library', 'version', 'status', 'load_url'], results

    def summarize(results, stats, log):
        log(f'✅ チェック完了: {stats["fetched"]}ページ確認')
        counts = {}
        for r in results:
            counts[r['library']] = counts.get(r['library'], 0) + 1
        for lib, cnt in sorted(counts.items()):
            log(f'   {lib}: {cnt}ページで検出')
        if not results:
            log('   スライドライブラリ: 検出なし')

    _run('slidecheck', config, log_fn, done_fn, stop_event, progress_fn, make_on_page, to_csv, summarize)
