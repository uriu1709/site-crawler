#!/usr/bin/env python3
"""
スライドライブラリチェッカー GUI版
スライドショー系JSライブラリの使用状況をサイト全体で検出する
"""

from app_gui import CrawlAppBase, main
from crawl_engine import run_checker


class CheckerApp(CrawlAppBase):
    TITLE = 'スライドライブラリチェッカー'
    ACTION = 'チェック'
    SETTINGS_FILE = 'slidecheck_settings.json'
    DEFAULT_CSV = 'slidelib_result.csv'
    RUNNER = staticmethod(run_checker)


if __name__ == '__main__':
    main(CheckerApp)
