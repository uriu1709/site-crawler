#!/usr/bin/env python3
"""
crawler_common.py
サイトクローラー / スライドライブラリチェッカー 共通ロジック。

GUI（tkinter）に依存しない純粋なネットワーク・HTML解析ユーティリティをここに集約する。
tkinter 非依存のため、ヘッドレス環境（CI）でも import / テストが可能。
"""

import os
import re
import ssl
import sys
import time
import random
import subprocess
from datetime import datetime
import requests
from requests.adapters import HTTPAdapter
from requests.auth import HTTPBasicAuth
from urllib.parse import unquote, urljoin, urlparse
from urllib.robotparser import RobotFileParser
from html import unescape

# robots.txt の User-agent 判定に使う名前と、送信する User-Agent
BOT_NAME = 'SiteCrawlerBot'
USER_AGENT = f'{BOT_NAME}/1.0 (+https://github.com/uriu1709/site-crawler)'

# 1ページとして読み込む上限。巨大な応答でメモリを使い切らないようにする
MAX_BODY_BYTES = 5 * 1024 * 1024

# ページの内容に影響しない計測・セッション用のクエリ項目。
# クエリを区別する設定でも取り除き、同じページの重複取得を防ぐ
_IGNORED_QUERY_RE = re.compile(
    r'(utm_\w+|gclid|gbraid|wbraid|fbclid|yclid|msclkid|_ga|_gl|mc_cid|mc_eid'
    r'|phpsessid|jsessionid|replytocom)$', re.IGNORECASE)

# ========================================
# スキップする拡張子
# ========================================
SKIP_EXTENSIONS = {
    '.pdf', '.jpg', '.jpeg', '.png', '.gif', '.webp', '.svg',
    '.zip', '.docx', '.xlsx', '.pptx', '.doc', '.xls', '.ppt',
    '.mp4', '.mp3', '.mov', '.avi', '.wmv',
    '.css', '.js', '.ico', '.woff', '.woff2', '.ttf', '.eot',
    '.avif', '.bmp', '.webm', '.m4v', '.m4a', '.wav',
    '.rar', '.7z', '.gz', '.tar', '.lzh', '.exe', '.msi', '.dmg',
    '.csv', '.json', '.xml',
}


def wait(seconds, stop_event=None):
    """指定秒数待つ。stop_event を渡した場合は、中断されると直ちに戻る。"""
    if stop_event is None:
        time.sleep(seconds)
    else:
        stop_event.wait(seconds)


def get_app_dir():
    """exe（PyInstaller frozen）またはこのモジュールと同じ場所を返す。

    ログ・設定ファイルの保存先決定に使用する。frozen 時は実行ファイルの
    ディレクトリ、非frozen 時はこのソースファイルのディレクトリ。
    """
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def setup_run_logging(prefix, gui_log):
    """logs/ に日時付きログファイルを開き、(log_fn, log_file, log_path) を返す。

    返す log_fn はタイムスタンプ付きでファイルへ書き、同時に gui_log にも転送する。
    呼び出し側は finally で log_file.close() すること。
    """
    log_dir = os.path.join(get_app_dir(), 'logs')
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, datetime.now().strftime(f'{prefix}_%Y%m%d_%H%M%S.log'))
    log_file = open(log_path, 'w', encoding='utf-8')

    def log_fn(text):
        ts = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        log_file.write(f'{ts} {text}\n')
        log_file.flush()
        gui_log(text)

    return log_fn, log_file, log_path


# ========================================
# URL 正規化・判定
# ========================================
def normalize_query(query):
    """計測用の項目を除き、項目名の順に並べる（同名の項目の順序は保つ）"""
    items = [q for q in query.split('&') if q and not _IGNORED_QUERY_RE.match(q.split('=')[0])]
    return '&'.join(sorted(items, key=lambda q: q.split('=')[0]))


def split_credentials(url):
    """URL から Basic 認証の情報を切り離し、(URL, (ユーザー名, パスワード) または None) を返す"""
    parsed = urlparse(url)
    userinfo, at, host = parsed.netloc.rpartition('@')
    if not at:
        return url, None
    user, _, password = userinfo.partition(':')
    return parsed._replace(netloc=host).geturl(), (unquote(user), unquote(password))


def normalize_url(url, keep_query=False):
    """同じページを指すURLを1つの表記に揃える。

    クエリは既定では取り除く。keep_query=True なら計測用の項目だけを除いて残す。
    """
    parsed = urlparse(url)
    path = parsed.path
    if not path:
        # パスなし（例: https://example.com）は https://example.com/ に統一し、
        # ルートページが重複クロールされないようにする
        path = '/'
    else:
        # 拡張子のないパスは末尾スラッシュに統一（例: /international → /international/）
        # 拡張子ありのパスはそのまま（例: /page.html はスラッシュ不要）
        filename = path.split('/')[-1]
        if filename and '.' not in filename and not path.endswith('/'):
            path = path + '/'
    # ホスト名は小文字に、既定ポートは省略に統一する。
    # 認証情報（user:pass@）はCSVやログに残さないよう取り除く
    host = parsed.netloc.rpartition('@')[2].lower()
    default_port = {'http': ':80', 'https': ':443'}.get(parsed.scheme)
    if default_port and host.endswith(default_port):
        host = host[:-len(default_port)]
    query = normalize_query(parsed.query) if keep_query else ''
    return parsed._replace(netloc=host, path=path, query=query, fragment='').geturl()


def is_skip_url(url):
    path = urlparse(url).path.lower()
    filename = path.split('/')[-1]
    if '.' in filename:
        ext = '.' + filename.rsplit('.', 1)[1]
        return ext in SKIP_EXTENSIONS
    return False


def get_path_segments(url):
    path = urlparse(url).path
    return [s for s in path.strip('/').split('/') if s]


def url_path(url):
    """URL のパスを、%エンコードを戻した形で返す（日本語パスの比較用）"""
    return unquote(urlparse(url).path)


def path_in_dirs(url, dirs):
    """URL のパスが dirs（parse_dir_list の戻り値）のいずれかの配下か"""
    path = url_path(url)
    return any(path.startswith(d) for d in dirs)


def parse_dir_list(text):
    """GUI の「1行1パス」入力をパスのリストに変換する。

    先頭の / の付け忘れや URL ごとの貼り付けを補正する。
    ファイル名（/old.html 等）には末尾スラッシュを付けない。
    """
    dirs = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith(('http://', 'https://')):
            line = re.sub(r'^https?://[^/]*', '', line)
        path = '/' + unquote(line).lstrip('/')
        if not path.endswith('/') and '.' not in path.rsplit('/', 1)[1]:
            path += '/'
        dirs.append(path)
    return dirs


# ========================================
# SSL 互換アダプタ
# ========================================
class _SSLAdapter(HTTPAdapter):
    """古いサーバー（DH鍵サイズ不足等）にも接続できるよう SSL セキュリティレベルを緩和"""
    def _create_ssl_context(self):
        ctx = ssl.create_default_context()
        # LibreSSL（macOS 等）は @SECLEVEL 指定をサポートせず SSLError になるため、
        # 失敗時は通常の DEFAULT 暗号スイートにフォールバックする
        try:
            ctx.set_ciphers('DEFAULT:@SECLEVEL=1')
        except ssl.SSLError:
            ctx.set_ciphers('DEFAULT')
        return ctx

    def init_poolmanager(self, *args, **kwargs):
        kwargs['ssl_context'] = self._create_ssl_context()
        return super().init_poolmanager(*args, **kwargs)

    def proxy_manager_for(self, proxy, **proxy_kwargs):
        # プロキシ経由のHTTPS接続でも同じ緩和SSLコンテキストを適用する。
        # （requests はプロキシ用プールを proxy_manager_for で構築するため、
        #  init_poolmanager だけでは直接接続にしか効かない）
        proxy_kwargs['ssl_context'] = self._create_ssl_context()
        return super().proxy_manager_for(proxy, **proxy_kwargs)


class SiteAuth(HTTPBasicAuth):
    """対象サイトにだけ Basic 認証を送る（CDN など他のホストへパスワードを漏らさない）"""
    def __init__(self, start_url, credentials):
        super().__init__(*credentials)
        self._site = urlparse(normalize_url(start_url))

    def __call__(self, request):
        target = urlparse(normalize_url(request.url))
        # https で始めた場合は、暗号化されない http には送らない
        if target.netloc == self._site.netloc and (self._site.scheme, target.scheme) != ('https', 'http'):
            return super().__call__(request)
        return request


def limited_get(session, url, timeout_sec, html_only=True, **kwargs):
    """本文を MAX_BODY_BYTES までに制限して GET する。

    html_only=True なら、HTML 以外の本文（動画・圧縮ファイル等）は読み込まない。
    """
    resp = session.get(url, timeout=timeout_sec, stream=True, **kwargs)
    try:
        body = bytearray()
        if not html_only or is_html_response(resp):
            for chunk in resp.iter_content(chunk_size=65536):
                body += chunk
                if len(body) >= MAX_BODY_BYTES:
                    break
        resp._content = bytes(body[:MAX_BODY_BYTES])
        resp._content_consumed = True
    finally:
        resp.close()
    return resp


# ========================================
# robots.txt
# ========================================
def load_robots(session, base_url, timeout_sec, log_fn):
    """requests セッションで robots.txt を取得し解析する"""
    rp = RobotFileParser()
    robots_url = base_url.rstrip('/') + '/robots.txt'
    rp.set_url(robots_url)
    try:
        resp = limited_get(session, robots_url, timeout_sec, html_only=False)
        if resp.status_code in (401, 403):
            log_fn(f'robots.txt: HTTP {resp.status_code} — 全URLが禁止として扱われます')
            rp.disallow_all = True
        elif resp.status_code >= 400:
            log_fn(f'robots.txt: HTTP {resp.status_code} — robots.txt なしとして続行')
            rp.allow_all = True
        else:
            # BOM が残ると先頭の User-agent 行が無視されるため utf-8-sig で読む
            rp.parse(resp.content.decode('utf-8-sig', errors='replace').splitlines())
            log_fn(f'robots.txt読み込み完了: {robots_url}')
    except Exception as e:
        log_fn(f'robots.txt取得失敗（robots.txt なしとして続行）: {e}')
        rp.allow_all = True
    return rp


# ========================================
# HTML 解析
# ========================================
_META_CHARSET_RE = re.compile(rb'<meta[^>]+charset\s*=\s*["\']?\s*([\w-]+)', re.IGNORECASE)


def is_html_response(resp):
    content_type = resp.headers.get('Content-Type', '').lower()
    return 'text/html' in content_type or 'application/xhtml+xml' in content_type


def decode_html(resp):
    """レスポンス本文を文字列にする。

    文字コードは HTTPヘッダー → <meta charset> → UTF-8 → 推定 の順で決める。
    ヘッダーに指定がないとき requests は ISO-8859-1 を仮定するため、
    ISO-8859-1 は「指定なし」とみなす。
    """
    candidates = []
    if resp.encoding and resp.encoding.lower() != 'iso-8859-1':
        candidates.append(resp.encoding)
    else:
        m = _META_CHARSET_RE.search(resp.content[:4096])
        if m:
            candidates.append(m.group(1).decode('ascii', errors='ignore'))
    for enc in candidates:
        # Shift_JIS と宣言されたページの多くは機種依存文字（①・㈱等）を含む cp932
        if enc.lower().replace('-', '_') in ('shift_jis', 'x_sjis', 'sjis'):
            enc = 'cp932'
        try:
            return resp.content.decode(enc, errors='replace')
        except LookupError:
            pass  # 存在しない文字コード名
    try:
        return resp.content.decode('utf-8-sig')
    except UnicodeDecodeError:
        return resp.content.decode(resp.apparent_encoding or 'utf-8', errors='replace')


def strip_comments(html):
    """HTMLコメントを取り除く（<script> の中身には触れない）。

    閉じ忘れが大量にあるHTMLでも処理時間が膨らまないよう、先頭から1回だけ走査する。
    """
    out = []
    pos = 0
    while True:
        m = re.compile(r'<!--|<script(?=[\s/>])', re.IGNORECASE).search(html, pos)
        if not m:
            break
        if m.group() == '<!--':
            end = html.find('-->', m.start() + 2)
            if end < 0:
                break
            out.append(html[pos:m.start()])
            pos = end + 3
        else:
            close = re.compile(r'</script\s*>', re.IGNORECASE).search(html, m.end())
            if not close:
                break
            out.append(html[pos:close.end()])
            pos = close.end()
    out.append(html[pos:])
    return ''.join(out)


def iter_elements(html, name):
    """指定した名前の要素を順に探し、(開始タグ, 中身) を返す"""
    opening = re.compile(rf'<{name}(?=[\s/>])[^<>]*>', re.IGNORECASE)
    closing = re.compile(rf'</{name}\s*>', re.IGNORECASE)
    pos = 0
    while True:
        start = opening.search(html, pos)
        end = start and closing.search(html, start.end())
        if not end:
            return
        yield start.group(), html[start.end():end.start()]
        pos = end.end()


# 属性1つ分。クォートあり（" / '）・なしの両方に対応する
_ATTR_RE = re.compile(
    r"""[\s/"']*([^\s"'<>/=]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>"'][^\s>]*)))?""")


def _unescape_attr(value):
    """属性値の文字参照を戻す。

    ?a=1&region=2 の &reg のように、; のない名前は文字参照とみなさない。
    """
    return re.sub(r'&(?:#\d+;?|#x[0-9a-f]+;?|[a-z][a-z0-9]*;)',
                  lambda m: unescape(m.group()), value, flags=re.IGNORECASE)


def iter_tags(html, name):
    """指定した名前の開始タグを順に探し、属性の辞書（名前は小文字）を返す。

    属性を先頭から1つずつ読むため、値の中の > や別種のクォート、
    data-href のような似た名前の属性に影響されない。
    """
    for tag in re.finditer(rf'<{name}(?=[\s/>])', html, re.IGNORECASE):
        attrs = {}
        pos = tag.end()
        while True:
            m = _ATTR_RE.match(html, pos)
            if not m:
                break
            value = m.group(2) or m.group(3) or m.group(4) or ''
            attrs.setdefault(m.group(1).lower(), _unescape_attr(value).strip())
            pos = m.end()
        yield attrs


def extract_title(html):
    for _tag, inner in iter_elements(html, 'title'):
        return ' '.join(unescape(inner).split())
    return ''


def extract_description(html):
    for attrs in iter_tags(html, 'meta'):
        if attrs.get('name', '').lower() == 'description' and 'content' in attrs:
            return ' '.join(attrs['content'].split())
    return ''


def extract_h1s(html):
    cleaned = []
    for _tag, inner in iter_elements(html, 'h1'):
        text = ' '.join(unescape(re.sub(r'<[^<>]+>', '', inner)).split())
        if text:
            cleaned.append(text)
    return cleaned


def get_link_base(html, page_url):
    """相対URLの基準を返す（<base href> があればそれに従う）"""
    for attrs in iter_tags(html, 'base'):
        if attrs.get('href'):
            try:
                return urljoin(page_url, attrs['href'])
            except ValueError:
                break
    return page_url


def extract_links(html, current_url, base_domain, keep_query=False):
    links = set()
    link_base = get_link_base(html, current_url)
    for attrs in iter_tags(html, 'a'):
        href = attrs.get('href', '')
        if not href or href.startswith(('#', 'javascript:', 'mailto:', 'tel:')):
            continue
        try:
            abs_url = normalize_url(urljoin(link_base, href), keep_query)
            parsed = urlparse(abs_url)
        except ValueError:
            continue  # http://[ のような壊れたURL
        if parsed.netloc == base_domain and parsed.scheme in ('http', 'https'):
            if not is_skip_url(abs_url):
                links.add(abs_url)
    return links


# ========================================
# JS インクルード（.load() / fetch() で読み込まれるパーシャル）
# ========================================
def detect_js_includes(html):
    """HTMLからJSインクルードパターン（.load(), fetch()等）のパスを検出"""
    paths = set()
    for m in re.findall(r'(?:\.load|fetch)\(\s*["\']([^"\']+)["\']', html):
        # jQuery の .load("header.html #nav") はセレクタ部分を除く
        path = m.split()[0] if m.split() else ''
        if path.split('?')[0].endswith(('.html', '.htm', '.php', '.shtml')):
            paths.add(path)
    return paths


def fetch_js_includes(session, html, current_url, base_domain, timeout_sec, delay_sec, cache, log_fn,
                      is_allowed=None, stop_event=None, keep_query=False):
    """JSインクルードファイルを取得し、追加リンクを抽出して返す。

    cache には取得したHTMLを入れる。相対リンクは読み込み元ページを基準に
    解決されるため、リンクではなくHTMLを保持してページごとに抽出する。
    """
    extra_links = set()
    link_base = get_link_base(html, current_url)
    for path in sorted(detect_js_includes(html)):
        try:
            abs_url = urljoin(link_base, path)
            parsed_abs = urlparse(abs_url)
        except ValueError:
            continue
        # 同一ドメイン・http(s) のみ取得する（外部絶対URLへの
        # 意図しないリクエスト＝SSRF/情報漏洩を防ぐ）
        if parsed_abs.netloc != base_domain or parsed_abs.scheme not in ('http', 'https'):
            continue
        if abs_url not in cache:
            if is_allowed is not None and not is_allowed(abs_url):
                cache[abs_url] = ''
                continue
            wait(delay_sec, stop_event)
            if stop_event is not None and stop_event.is_set():
                break
            cache[abs_url] = _fetch_include(session, abs_url, path, current_url, timeout_sec, log_fn)
        extra_links |= extract_links(cache[abs_url], link_base, base_domain, keep_query)
    return extra_links


def _fetch_include(session, abs_url, path, current_url, timeout_sec, log_fn):
    """インクルードファイルのHTMLを返す。使えない場合は空文字。"""
    try:
        resp = limited_get(session, abs_url, timeout_sec,
                           headers={'X-Requested-With': 'XMLHttpRequest',
                                    'Referer': current_url})
        # リダイレクトで元ページに戻された場合は使わない
        if (resp.status_code != 200 or not is_html_response(resp)
                or normalize_url(resp.url) == normalize_url(current_url)):
            return ''
        log_fn(f'  JSインクルード検出: {path}')
        return strip_comments(decode_html(resp))
    except Exception as e:
        # 取得失敗の原因を追えるようログに残す（処理は続行）
        log_fn(f'  JSインクルード取得失敗: {path} - {e}')
        return ''


# ========================================
# 取得（リトライ付き）
# ========================================
def fetch_with_retry(session, url, timeout_sec, retry_count, retry_delay_sec, log_fn, stop_event=None):
    """指数バックオフ＋ジッターでリトライしつつ GET する。

    retry_count は「試行回数」。0 以下が渡されても最低 1 回は試行する
    （多重防御。GUI 側でも下限 1 を設定している）。
    リトライ待機中に stop_event で中断された場合は (None, 'STOPPED') を返す。
    """
    retry_count = max(1, retry_count)
    last_error = None
    for attempt in range(1, retry_count + 1):
        if stop_event is not None and stop_event.is_set():
            return None, 'STOPPED'
        try:
            resp = limited_get(session, url, timeout_sec)
            # 429/503 は Retry-After ヘッダがあれば従い、なければ指数バックオフ
            if resp.status_code in (429, 503):
                ra = resp.headers.get('Retry-After')
                delay = int(ra) if ra and ra.isdigit() else retry_delay_sec * (2 ** (attempt - 1))
                delay = min(delay, 120)
                if attempt < retry_count:
                    log_fn(f'  HTTP {resp.status_code} (試行{attempt}/{retry_count}) — {delay}秒後リトライ')
                    wait(delay, stop_event)
                    continue
            return resp, None
        except requests.Timeout:
            last_error = 'TIMEOUT'
            delay = min(retry_delay_sec * (2 ** (attempt - 1)) + random.uniform(0, 1), 60)
            if attempt < retry_count:
                log_fn(f'  TIMEOUT (試行{attempt}/{retry_count}) — {delay:.1f}秒後リトライ')
                wait(delay, stop_event)
            else:
                log_fn(f'  TIMEOUT (試行{attempt}/{retry_count}、リトライ上限)')
        except Exception as e:
            last_error = f'ERROR: {e}'
            delay = min(retry_delay_sec * (2 ** (attempt - 1)) + random.uniform(0, 1), 60)
            if attempt < retry_count:
                log_fn(f'  ERROR (試行{attempt}/{retry_count}) {e} — {delay:.1f}秒後リトライ')
                wait(delay, stop_event)
            else:
                log_fn(f'  ERROR (試行{attempt}/{retry_count}、リトライ上限) {e}')
    return None, last_error


def open_path(path):
    """OS に応じてファイルを既定アプリで開く（Windows / macOS / Linux 対応）。

    シェルを介さず引数をリストで渡すことで、パスにシェル特殊文字
    （`"`, `;`, `&`, `|` 等）が含まれていてもコマンドインジェクションが
    起きないようにする。xdg-open 等が存在しない環境でも例外で落ちないよう
    OSError は握りつぶす。相対パス／カレントディレクトリ変更時にも確実に
    開けるよう絶対パスへ変換する。
    """
    try:
        abs_path = os.path.abspath(path)
        if os.name == 'nt':
            os.startfile(abs_path)  # type: ignore[attr-defined]
        elif sys.platform == 'darwin':
            subprocess.Popen(['open', abs_path],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(['xdg-open', abs_path],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass
