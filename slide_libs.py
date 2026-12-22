#!/usr/bin/env python3
"""
slide_libs.py
スライドショー系JSライブラリの検出ロジック（tkinter 非依存）。

スライドライブラリチェッカー本体（slide_lib_checker_gui.py）から利用する。
ヘッドレス環境（CI）でも import / テストが可能。
"""

import re
from urllib.parse import urljoin

from crawler_common import iter_tags

# ========================================
# 検出対象ライブラリ定義
#   load_re : <script src> / <link href> に含まれるパターン（読み込み検出）
#   init_re : インライン <script> 内の初期化コード（使用検出）
#   html_re : HTML クラス名等による使用の痕跡（使用検出）
#   ver_re  : URL 文字列からバージョンを抽出
# ========================================
SLIDE_LIBS = [
    {
        'name':    'Swiper',
        'load_re': re.compile(r'swiper', re.I),
        'init_re': re.compile(r'new\s+Swiper\s*\(', re.I),
        'html_re': re.compile(r'class=["\'][^"\']*swiper-(?:container|wrapper|slide)\b', re.I),
        'ver_re':  re.compile(r'swiper[@/.\-]v?(\d+(?:\.\d+)+)', re.I),
    },
    {
        'name':    'Slick',
        'load_re': re.compile(r'slick(?:\.min)?\.(?:js|css)|jquery\.slick', re.I),
        'init_re': re.compile(r'\.slick\s*\(', re.I),
        'html_re': re.compile(r'class=["\'][^"\']*slick-(?:slider|list|track)\b', re.I),
        'ver_re':  re.compile(r'slick(?:-carousel)?[@/.\-]v?(\d+(?:\.\d+)+)', re.I),
    },
    {
        'name':    'Owl Carousel',
        'load_re': re.compile(r'owl\.carousel', re.I),
        'init_re': re.compile(r'\.owlCarousel\s*\(', re.I),
        'html_re': re.compile(r'class=["\'][^"\']*owl-(?:carousel|stage|item)\b', re.I),
        'ver_re':  re.compile(r'owl[.\-]?carousel2?[@/.\-]v?(\d+(?:\.\d+)+)', re.I),
    },
    {
        'name':    'Splide',
        'load_re': re.compile(r'splide', re.I),
        'init_re': re.compile(r'new\s+Splide\s*\(', re.I),
        'html_re': re.compile(r'class=["\'][^"\']*\bsplide\b', re.I),
        'ver_re':  re.compile(r'splide[@/.\-]v?(\d+(?:\.\d+)+)', re.I),
    },
    {
        'name':    'Glide.js',
        'load_re': re.compile(r'glidejs|glide(?:\.min)?\.js|glide@\d', re.I),
        'init_re': re.compile(r'new\s+Glide\s*\(', re.I),
        'html_re': re.compile(r'class=["\'][^"\']*\bglide\b', re.I),
        'ver_re':  re.compile(r'glide(?:\.js)?[@/.\-]v?(\d+(?:\.\d+)+)', re.I),
    },
    {
        'name':    'bxSlider',
        'load_re': re.compile(r'bxslider', re.I),
        'init_re': re.compile(r'\.bxSlider\s*\(', re.I),
        'html_re': re.compile(r'class=["\'][^"\']*bx-(?:wrapper|viewport|pager)\b', re.I),
        'ver_re':  re.compile(r'bxslider[@/.\-]v?(\d+(?:\.\d+)+)', re.I),
    },
    {
        'name':    'Flickity',
        'load_re': re.compile(r'flickity', re.I),
        'init_re': re.compile(r'new\s+Flickity\s*\(|\.flickity\s*\(', re.I),
        'html_re': re.compile(r'class=["\'][^"\']*flickity-(?:viewport|slider)\b', re.I),
        'ver_re':  re.compile(r'flickity[@/.\-]v?(\d+(?:\.\d+)+)', re.I),
    },
    {
        'name':    'Tiny Slider',
        'load_re': re.compile(r'tiny-?slider', re.I),
        'init_re': re.compile(r'\btns\s*\(\s*\{', re.I),
        'html_re': re.compile(r'class=["\'][^"\']*tns-(?:outer|inner|slider)\b', re.I),
        'ver_re':  re.compile(r'tiny-?slider[@/.\-]v?(\d+(?:\.\d+)+)', re.I),
    },
    {
        'name':    'lightSlider',
        'load_re': re.compile(r'lightslider', re.I),
        'init_re': re.compile(r'\.lightSlider\s*\(', re.I),
        'html_re': re.compile(r'class=["\'][^"\']*lS(?:Slide|slider)\b', re.I),
        'ver_re':  re.compile(r'lightslider[@/.\-]v?(\d+(?:\.\d+)+)', re.I),
    },
    {
        'name':    'Keen Slider',
        'load_re': re.compile(r'keen-slider', re.I),
        'init_re': re.compile(r'new\s+KeenSlider\s*\(', re.I),
        'html_re': re.compile(r'class=["\'][^"\']*\bkeen-slider\b', re.I),
        'ver_re':  re.compile(r'keen-slider[@/.\-]v?(\d+(?:\.\d+)+)', re.I),
    },
]

# JS/CSS ファイル内のバージョン文字列を探す正規表現
# 例: /*! Swiper v8.4.5  /  version:"8.4.5"  /  e.version="8.4.5"
# 2つ目のパターンは (?:(?!\*/).)*? でコメント終端 */ を超えずに走査し、
# re.DOTALL により複数行バナーコメント（各行頭に * があるもの）でも
# "Owl Carousel" 等スペース入りライブラリ名のバージョンを抽出できる。
VERSION_IN_CONTENT_RE = re.compile(
    r'(?:version|VERSION)\s*[:=]\s*["\']v?(\d+(?:\.\d+)+)["\']'
    r'|/\*!?\s*(?:(?!\*/).)*?\s+v?(\d+(?:\.\d+)+)',
    re.I | re.DOTALL,
)


def fetch_lib_version(url, session, timeout_sec, cache):
    """JS/CSS ファイルの先頭 8KB からバージョン文字列を取得（キャッシュ付き）"""
    if url in cache:
        return cache[url]
    version = ''
    try:
        with session.get(url, timeout=timeout_sec, stream=True) as resp:
            if resp.status_code == 200:
                # 最初の1チャンクが 8192B 未満になる場合に備え、最大8192Bまで蓄積する
                chunks = []
                bytes_read = 0
                for c in resp.iter_content(chunk_size=4096):
                    chunks.append(c)
                    bytes_read += len(c)
                    if bytes_read >= 8192:
                        break
                chunk = b''.join(chunks)[:8192]
                content = chunk.decode('utf-8', errors='ignore')
                m = VERSION_IN_CONTENT_RE.search(content)
                version = next((g for g in m.groups() if g), '') if m else ''
    except Exception:
        version = ''
    cache[url] = version
    return version


def detect_slide_libs(html, page_url, session, timeout_sec, version_cache):
    """
    HTMLからスライドショーライブラリを検出する。

    Returns: list of dict
        name     : ライブラリ名
        version  : バージョン文字列（不明の場合は空文字）
        status   : '使用中' | '初期化のみ（HTML構造なし）' | '読み込みのみ'
        load_url : 検出した script src / link href の URL
    """
    # <script src> と <link href> を収集（絶対URLに変換）
    raw_urls = [a.get('src') for a in iter_tags(html, 'script')]
    raw_urls += [a.get('href') for a in iter_tags(html, 'link')]
    load_urls = []
    for u in filter(None, raw_urls):
        try:
            load_urls.append(urljoin(page_url, u))
        except ValueError:
            pass  # 壊れたURL

    # インライン <script> の内容を結合（src 属性のないものだけ）
    # \s+src\s*= で実際の src 属性のみを除外条件にする（id="src-..." 等の
    # 単語 src を含む他属性での誤除外を防ぐ）。
    inline_js = '\n'.join(
        re.findall(r'<script(?![^>]*\s+src\s*=)[^>]*>(.*?)</script>', html, re.I | re.DOTALL)
    )

    results = []
    for lib in SLIDE_LIBS:
        # 読み込みチェック（本体のほか swiper-init.js 等の自作ファイルも該当しうる）
        matched = [u for u in load_urls if lib['load_re'].search(u)]
        if not matched:
            continue

        # バージョン抽出: まず全候補のURLから、なければファイルを順に取得して探す
        matched_url, version = matched[0], ''
        for u in matched:
            m = lib['ver_re'].search(u)
            if m:
                matched_url, version = u, m.group(1)
                break
        else:
            for u in matched:
                version = fetch_lib_version(u, session, timeout_sec, version_cache)
                if version:
                    matched_url = u
                    break

        # 使用チェック（二段階）
        has_init = bool(lib['init_re'].search(inline_js))
        has_html = bool(lib['html_re'].search(html))

        if has_html:
            status = '使用中'
        elif has_init:
            status = '初期化のみ（HTML構造なし）'
        else:
            status = '読み込みのみ'

        results.append({
            'name':     lib['name'],
            'version':  version,
            'status':   status,
            'load_url': matched_url,
        })

    return results
