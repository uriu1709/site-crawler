#!/usr/bin/env python3
"""
サイトクローラー GUI版
tkinterでURL・各種設定を入力し、クロール結果をCSV出力
"""

import tkinter as tk
from tkinter import ttk

from app_gui import CrawlAppBase, main
from crawl_engine import run_crawler


class CrawlerApp(CrawlAppBase):
    TITLE = 'サイトクローラー'
    ACTION = 'クロール'
    SETTINGS_FILE = 'crawler_settings.json'
    DEFAULT_CSV = 'site_crawl_result.csv'
    RUNNER = staticmethod(run_crawler)
    EXCLUDE_EXAMPLE = '/wp-content/uploads/'

    def build_filters(self, parent):
        parent.columnconfigure((0, 1), weight=1, uniform='dirs')
        self._vars['wp_auto_detect'] = tk.BooleanVar(value=False)
        self._vars['skip_pagination'] = tk.BooleanVar(value=False)
        ttk.Checkbutton(parent, text='WordPress投稿を1件にまとめる（/年/月/ のURL）',
                        variable=self._vars['wp_auto_detect']).grid(row=0, column=0, sticky='w', pady=(0, 4))
        ttk.Checkbutton(parent, text='一覧の2ページ目以降を除く（/page/2/ など）',
                        variable=self._vars['skip_pagination']).grid(row=0, column=1, sticky='w', padx=(10, 0), pady=(0, 4))
        self.add_dir_text(parent, 'exclude_dirs', '除外ディレクトリ', self.EXCLUDE_EXAMPLE, 1, 0)
        self.add_dir_text(parent, 'collapse_dirs', '1件にまとめるディレクトリ', '/news/', 1, 1)


if __name__ == '__main__':
    main(CrawlerApp)
