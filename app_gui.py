#!/usr/bin/env python3
"""
app_gui.py
サイトクローラー / スライドライブラリチェッカー共通の画面（tkinter）。

各ツールは CrawlAppBase を継承し、名前・実行関数・固有の設定項目だけを定義する。
"""

import json
import os
import sys
import threading
import time
import tkinter as tk
import traceback
from tkinter import filedialog, messagebox, scrolledtext, ttk

from crawl_engine import check_config
from crawler_common import get_app_dir, open_path, parse_dir_list, split_credentials

MAX_LOG_LINES = 5000  # 画面に残すログの行数（全文はログファイルに残る）


class CrawlAppBase(tk.Tk):
    # --- 各ツールで定義する ---
    TITLE = ''
    ACTION = ''            # 'クロール' / 'チェック'
    SETTINGS_FILE = ''
    DEFAULT_CSV = ''
    RUNNER = None          # staticmethod(run_crawler) など
    EXCLUDE_EXAMPLE = '/news/'

    def __init__(self):
        super().__init__()
        self.title(self.TITLE)
        # 画面の小さいノートPCでもボタンやログがはみ出さない高さにする
        self.geometry(f'820x{min(760, self.winfo_screenheight() - 120)}')

        self._stop_event = threading.Event()
        self._thread = None
        self._last_csv = None
        self._started_at = 0.0
        self._progress = (0, 0)
        self._app_dir = get_app_dir()
        self._config_path = os.path.join(self._app_dir, self.SETTINGS_FILE)

        # 設定キー → 変数 / テキスト欄。保存・復元・config 作成はこの2つを元に行う
        self._vars = {
            'start_url':       tk.StringVar(),
            'output_csv':      tk.StringVar(value=os.path.join(self._app_dir, self.DEFAULT_CSV)),
            'max_pages':       tk.IntVar(value=2000),
            'delay_sec':       tk.DoubleVar(value=1.5),
            'timeout_sec':     tk.IntVar(value=20),
            'retry_count':     tk.IntVar(value=3),
            'retry_delay_sec': tk.DoubleVar(value=3.0),
            'respect_robots':  tk.BooleanVar(value=True),
            'keep_query':      tk.BooleanVar(value=False),
        }
        self._texts = {}

        self._build_ui()
        self.update_idletasks()
        self.minsize(self.winfo_reqwidth(), self.winfo_reqheight())
        self._load_settings()
        self.protocol('WM_DELETE_WINDOW', self._on_close)

    # ---------- 各ツールで上書きする ----------
    def build_filters(self, parent):
        """フィルタ設定欄を作る。既定では除外ディレクトリのみ。"""
        parent.columnconfigure(0, weight=1)
        self.add_dir_text(parent, 'exclude_dirs', '除外ディレクトリ', self.EXCLUDE_EXAMPLE, 0, 0)

    # ---------- UI構築 ----------
    def _build_ui(self):
        self._settings = ttk.Frame(self)
        self._settings.pack(fill='x', padx=12, pady=(10, 0))

        cfg = ttk.LabelFrame(self._settings, text='設定', padding=8)
        cfg.pack(fill='x')
        cfg.columnconfigure(1, weight=1)
        cfg.columnconfigure(3, weight=1)

        def label(text, row, col=0):
            ttk.Label(cfg, text=text).grid(row=row, column=col, sticky='w', padx=(0, 8), pady=3)

        def spin(text, key, row, col, **opts):
            label(text, row, col)
            ttk.Spinbox(cfg, textvariable=self._vars[key], width=8, **opts).grid(
                row=row, column=col + 1, sticky='w')

        label(f'{self.ACTION}開始URL', 0)
        self._url_entry = ttk.Entry(cfg, textvariable=self._vars['start_url'])
        self._url_entry.grid(row=0, column=1, columnspan=4, sticky='ew')
        self._url_entry.bind('<Return>', lambda _e: self._start())
        self._url_entry.focus_set()

        label('出力CSVファイル', 1)
        ttk.Entry(cfg, textvariable=self._vars['output_csv']).grid(row=1, column=1, columnspan=3, sticky='ew')
        ttk.Button(cfg, text='参照…', command=self._browse_csv, width=7).grid(row=1, column=4, padx=(4, 0))

        spin('最大ページ数', 'max_pages', 2, 0, from_=1, to=99999)
        spin('リクエスト間隔（秒）', 'delay_sec', 2, 2, from_=0.5, to=30.0, increment=0.1, format='%.1f')
        spin('タイムアウト（秒）', 'timeout_sec', 3, 0, from_=1, to=120)
        spin('試行回数（リトライ含む）', 'retry_count', 3, 2, from_=1, to=10)
        spin('リトライ待機（秒）', 'retry_delay_sec', 4, 0, from_=0.0, to=60.0, increment=0.5, format='%.1f')
        ttk.Checkbutton(cfg, text='robots.txt に従う', variable=self._vars['respect_robots']).grid(
            row=4, column=2, columnspan=3, sticky='w')
        ttk.Checkbutton(cfg, text='「?」以降が違うURLを別ページとして扱う（例: ?id=1 と ?id=2）',
                        variable=self._vars['keep_query']).grid(row=5, column=0, columnspan=5, sticky='w', pady=(3, 0))

        filters = ttk.LabelFrame(self._settings, text='フィルタ設定', padding=8)
        filters.pack(fill='x', pady=(6, 0))
        self.build_filters(filters)

        # --- ボタン ---
        buttons = ttk.Frame(self)
        buttons.pack(fill='x', padx=12, pady=(8, 4))
        self.btn_start = ttk.Button(buttons, text=f'▶ {self.ACTION}開始', command=self._start, width=18)
        self.btn_start.pack(side='left')
        self.btn_stop = ttk.Button(buttons, text='⛔ 中断', command=self._stop, width=10, state='disabled')
        self.btn_stop.pack(side='left', padx=(8, 0))
        self.btn_folder = ttk.Button(buttons, text='保存先フォルダ', command=self._open_folder, width=14, state='disabled')
        self.btn_folder.pack(side='right')
        self.btn_open = ttk.Button(buttons, text='📂 CSVを開く', command=self._open_csv, width=14, state='disabled')
        self.btn_open.pack(side='right', padx=(0, 8))

        # --- 進み具合 ---
        status = ttk.Frame(self)
        status.pack(fill='x', padx=12)
        self.var_status = tk.StringVar(value=f'URLを入力して「{self.ACTION}開始」を押してください')
        ttk.Label(status, textvariable=self.var_status).pack(side='left')
        self._bar = ttk.Progressbar(status, mode='indeterminate', length=140)

        # --- ログ ---
        log_frame = ttk.LabelFrame(self, text='ログ', padding=6)
        log_frame.pack(fill='both', expand=True, padx=12, pady=(4, 10))
        self.log_area = scrolledtext.ScrolledText(
            log_frame, state='disabled', wrap='none', height=6,
            font=('Consolas', 9) if os.name == 'nt' else ('Menlo', 10),
            bg='#1e1e1e', fg='#d4d4d4', insertbackground='white',
        )
        self.log_area.pack(fill='both', expand=True)

    def add_dir_text(self, parent, key, title, example, row, col):
        """「1行1パス」の入力欄を追加する"""
        cell = ttk.Frame(parent)
        cell.grid(row=row, column=col, sticky='ew', padx=(0 if col == 0 else 10, 0))
        ttk.Label(cell, text=f'{title}（1行に1つ、例: {example}）').pack(anchor='w')
        text = tk.Text(cell, height=3, width=30, font=('Consolas', 9))
        text.pack(fill='x')
        # Tab は入力ではなく次の項目への移動に使う
        text.bind('<Tab>', lambda e: (e.widget.tk_focusNext().focus_set(), 'break')[1])
        self._texts[key] = text

    # ---------- 設定の保存・復元 ----------
    def _load_settings(self):
        try:
            with open(self._config_path, 'r', encoding='utf-8') as f:
                saved = json.load(f)
            for key, var in self._vars.items():
                if saved.get(key) not in (None, ''):
                    var.set(saved[key])
            for key, text in self._texts.items():
                text.insert('1.0', saved.get(key) or '')
        except Exception:
            pass  # 初回起動でファイルがない、または壊れている場合は既定値のまま

    def _save_settings(self, config):
        saved = {key: config[key] for key in self._vars}
        # URL に含まれる Basic 認証のパスワードはファイルに残さない
        saved['start_url'] = split_credentials(config['start_url'])[0]
        for key, text in self._texts.items():
            saved[key] = text.get('1.0', 'end').strip()
        try:
            with open(self._config_path, 'w', encoding='utf-8') as f:
                json.dump(saved, f, ensure_ascii=False, indent=2)
        except OSError:
            pass

    # ---------- 開始・中断・終了 ----------
    def _start(self):
        if self._thread and self._thread.is_alive():
            return
        url = self._vars['start_url'].get().strip()
        if url and '://' not in url:
            url = 'https://' + url
        self._vars['start_url'].set(url)

        try:
            config = {key: var.get() for key, var in self._vars.items()}
        except tk.TclError:
            messagebox.showerror('入力エラー', '数値の項目が空欄か、数値以外になっています')
            return
        config['output_csv'] = config['output_csv'].strip()
        for key, text in self._texts.items():
            config[key] = parse_dir_list(text.get('1.0', 'end'))
        error = check_config(config)
        if error:
            messagebox.showerror('入力エラー', error)
            return
        if os.path.exists(config['output_csv']) and not messagebox.askyesno(
                '上書きの確認', f'次のCSVファイルは既にあります。上書きしますか？\n\n{config["output_csv"]}'):
            return

        self._save_settings(config)
        self._stop_event.clear()
        self._last_csv = None
        self._progress = (0, 0)
        self._started_at = time.monotonic()
        self.log_area.config(state='normal')
        self.log_area.delete('1.0', 'end')
        self.log_area.config(state='disabled')
        self._set_running(True)

        self._thread = threading.Thread(
            target=self.RUNNER,
            args=(config, self._log, self._on_done, self._stop_event, self._on_progress),
            daemon=True,
        )
        self._thread.start()
        self._tick()

    def _stop(self):
        self._stop_event.set()
        self.btn_stop.config(state='disabled')
        self.var_status.set('中断しています…')

    def _set_running(self, running):
        """実行中は設定欄を操作できないようにする（変更しても反映されないため）"""
        def apply(widget):
            for child in widget.winfo_children():
                if isinstance(child, tk.Text):
                    child.config(state='disabled' if running else 'normal')
                elif isinstance(child, (ttk.Entry, ttk.Button, ttk.Checkbutton)):
                    child.state(['disabled' if running else '!disabled'])
                apply(child)
        apply(self._settings)
        self.btn_start.config(state='disabled' if running else 'normal')
        self.btn_stop.config(state='normal' if running else 'disabled')
        result = 'normal' if self._last_csv and not running else 'disabled'
        self.btn_open.config(state=result)
        self.btn_folder.config(state=result)
        if running:
            self._bar.pack(side='right')
            self._bar.start(15)
        else:
            self._bar.stop()
            self._bar.pack_forget()

    def _status_text(self):
        minutes, seconds = divmod(int(time.monotonic() - self._started_at), 60)
        return f'{self._progress[0]}ページ取得 / 残り{self._progress[1]}件 / 経過 {minutes}:{seconds:02d}'

    def _tick(self):
        if str(self.btn_start['state']) == 'disabled':
            if not self._stop_event.is_set():
                self.var_status.set(f'{self.ACTION}中… {self._status_text()}')
            self.after(500, self._tick)

    def _on_close(self):
        if self._thread and self._thread.is_alive():
            if not messagebox.askyesno(
                    '確認', f'{self.ACTION}の実行中です。閉じると結果は保存されません。\n'
                    '結果を残す場合は「中断」を押してください。\n\n閉じますか？'):
                return
        self.destroy()

    # ---------- 実行スレッドからの通知 ----------
    def _log(self, text):
        self.after(0, self._append_log, text)

    def _append_log(self, text):
        # 過去のログを読んでいる間は、最新行へ引き戻さない
        at_bottom = self.log_area.yview()[1] >= 0.999
        self.log_area.config(state='normal')
        self.log_area.insert('end', text + '\n')
        extra = int(self.log_area.index('end-1c').split('.')[0]) - 1 - MAX_LOG_LINES
        if extra > 0:
            self.log_area.delete('1.0', f'{extra + 1}.0')
        if at_bottom:
            self.log_area.see('end')
        self.log_area.config(state='disabled')

    def _on_progress(self, fetched, waiting):
        self._progress = (fetched, waiting)  # 画面への反映は _tick が行う

    def _on_done(self, csv_path):
        """csv_path が None ならエラー終了"""
        self.after(0, self._finish, csv_path)

    def _finish(self, csv_path):
        self._last_csv = csv_path
        self._set_running(False)
        if csv_path is None:
            result = '❌ エラーで終了しました（ログを確認してください）'
        elif self._stop_event.is_set():
            result = '中断しました（途中までの結果を保存済み）'
        else:
            result = '✅ 完了しました'
        self.var_status.set(f'{result}  {self._status_text()}')
        self.bell()

    # ---------- ファイル ----------
    def _browse_csv(self):
        current = self._vars['output_csv'].get().strip()
        path = filedialog.asksaveasfilename(
            defaultextension='.csv',
            filetypes=[('CSV ファイル', '*.csv'), ('すべてのファイル', '*.*')],
            initialdir=os.path.dirname(current) or self._app_dir,
            initialfile=os.path.basename(current) or self.DEFAULT_CSV,
            confirmoverwrite=False,  # 上書きは開始時にまとめて確認する
        )
        if path:
            self._vars['output_csv'].set(path)

    def _open_csv(self):
        if self._last_csv and os.path.exists(self._last_csv):
            open_path(self._last_csv)

    def _open_folder(self):
        if self._last_csv:
            open_path(os.path.dirname(os.path.abspath(self._last_csv)))


def main(app_class):
    """アプリを起動する。捕捉されなかった例外はダイアログで知らせる。"""
    def show_exception(*exc_info):
        try:
            messagebox.showerror('予期しないエラー', ''.join(traceback.format_exception(*exc_info)))
        except Exception:
            pass

    sys.excepthook = show_exception
    try:
        app = app_class()
        app.report_callback_exception = show_exception
        app.mainloop()
    except Exception:
        show_exception(*sys.exc_info())
