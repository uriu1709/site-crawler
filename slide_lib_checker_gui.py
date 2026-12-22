#!/usr/bin/env python3
"""
スライドライブラリチェッカー GUI版
スライドショー系JSライブラリの使用状況をサイト全体で検出する
"""

import tkinter as tk
from tkinter import ttk, filedialog, scrolledtext, messagebox
import threading
import json
import sys
import os
import traceback

from crawl_engine import check_config, run_checker
from crawler_common import get_app_dir, open_path, parse_dir_list


# ========================================
# GUI アプリ
# ========================================
class CheckerApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title('スライドライブラリチェッカー')
        self.resizable(True, True)
        self.minsize(640, 660)

        self._stop_event   = threading.Event()
        self._check_thread = None

        self._app_dir = get_app_dir()
        self._config_path = os.path.join(self._app_dir, 'slidecheck_settings.json')

        self._build_ui()
        self._load_settings()
        self.protocol('WM_DELETE_WINDOW', self._on_close)

    def _load_settings(self):
        try:
            with open(self._config_path, 'r', encoding='utf-8') as f:
                s = json.load(f)
            if s.get('start_url'):     self.var_url.set(s['start_url'])
            if s.get('output_csv'):    self.var_csv.set(s['output_csv'])
            if 'max_pages'      in s:  self.var_max.set(s['max_pages'])
            if 'delay_sec'      in s:  self.var_delay.set(s['delay_sec'])
            if 'timeout_sec'    in s:  self.var_timeout.set(s['timeout_sec'])
            if 'retry_count'    in s:  self.var_retry.set(s['retry_count'])
            if 'retry_delay_sec'in s:  self.var_retry_delay.set(s['retry_delay_sec'])
            if 'respect_robots' in s:  self.var_robots.set(s['respect_robots'])
            if s.get('exclude_dirs'):  self.txt_exclude.insert('1.0', s['exclude_dirs'])
        except Exception:
            pass  # 初回起動でファイルがない、または壊れている場合は既定値のまま

    def _save_settings(self, config):
        s = {k: config[k] for k in config}
        s['exclude_dirs'] = self.txt_exclude.get('1.0', 'end').strip()
        try:
            with open(self._config_path, 'w', encoding='utf-8') as f:
                json.dump(s, f, ensure_ascii=False, indent=2)
        except Exception:
            pass

    def _build_ui(self):
        cfg = ttk.LabelFrame(self, text='設定', padding=10)
        cfg.pack(fill='x', padx=12, pady=(12, 4))
        cfg.columnconfigure(1, weight=1)

        def lbl(text, r):
            ttk.Label(cfg, text=text).grid(row=r, column=0, sticky='w', padx=(0, 8), pady=3)

        lbl('チェック開始URL', 0)
        self.var_url = tk.StringVar()
        ttk.Entry(cfg, textvariable=self.var_url).grid(row=0, column=1, columnspan=2, sticky='ew')

        lbl('出力CSVファイル', 1)
        self.var_csv = tk.StringVar(value=os.path.join(self._app_dir, 'slidelib_result.csv'))
        ttk.Entry(cfg, textvariable=self.var_csv).grid(row=1, column=1, sticky='ew')
        ttk.Button(cfg, text='参照…', command=self._browse_csv, width=7).grid(row=1, column=2, padx=(4, 0))

        lbl('最大ページ数', 2)
        self.var_max = tk.IntVar(value=2000)
        ttk.Spinbox(cfg, textvariable=self.var_max, from_=1, to=99999, width=8).grid(row=2, column=1, sticky='w')

        lbl('リクエスト間隔（秒）', 3)
        self.var_delay = tk.DoubleVar(value=1.5)
        ttk.Spinbox(cfg, textvariable=self.var_delay, from_=0.5, to=30.0, increment=0.1, format='%.1f', width=8).grid(row=3, column=1, sticky='w')

        lbl('タイムアウト（秒）', 4)
        self.var_timeout = tk.IntVar(value=20)
        ttk.Spinbox(cfg, textvariable=self.var_timeout, from_=1, to=120, width=8).grid(row=4, column=1, sticky='w')

        lbl('試行回数（リトライ含む）', 5)
        self.var_retry = tk.IntVar(value=3)
        ttk.Spinbox(cfg, textvariable=self.var_retry, from_=1, to=10, width=8).grid(row=5, column=1, sticky='w')

        lbl('リトライ待機（秒）', 6)
        self.var_retry_delay = tk.DoubleVar(value=3.0)
        ttk.Spinbox(cfg, textvariable=self.var_retry_delay, from_=0.0, to=60.0, increment=0.5, format='%.1f', width=8).grid(row=6, column=1, sticky='w')

        lbl('robots.txt を尊重', 7)
        self.var_robots = tk.BooleanVar(value=True)
        ttk.Checkbutton(cfg, variable=self.var_robots).grid(row=7, column=1, sticky='w')

        filter_frame = ttk.LabelFrame(self, text='フィルタ設定', padding=10)
        filter_frame.pack(fill='x', padx=12, pady=(4, 4))
        filter_frame.columnconfigure(0, weight=1)

        ttk.Label(filter_frame, text='除外ディレクトリ（1行1パス、例: /news/）',
                  font=('', 8)).grid(row=0, column=0, sticky='w')
        self.txt_exclude = tk.Text(filter_frame, height=3, font=('Consolas', 9))
        self.txt_exclude.grid(row=1, column=0, sticky='ew', pady=(0, 4))

        btn_frame = ttk.Frame(self)
        btn_frame.pack(fill='x', padx=12, pady=4)
        self.btn_start = ttk.Button(btn_frame, text='▶ チェック開始', command=self._start, width=18)
        self.btn_start.pack(side='left')
        self.btn_stop = ttk.Button(btn_frame, text='⛔ 中断', command=self._stop, width=10, state='disabled')
        self.btn_stop.pack(side='left', padx=(8, 0))
        self.btn_open = ttk.Button(btn_frame, text='📂 CSVを開く', command=self._open_csv, width=14, state='disabled')
        self.btn_open.pack(side='right')

        log_frame = ttk.LabelFrame(self, text='ログ', padding=6)
        log_frame.pack(fill='both', expand=True, padx=12, pady=(4, 12))
        self.log_area = scrolledtext.ScrolledText(
            log_frame, state='disabled', wrap='none',
            font=('Consolas', 9) if os.name == 'nt' else ('Menlo', 10),
            bg='#1e1e1e', fg='#d4d4d4', insertbackground='white',
        )
        self.log_area.pack(fill='both', expand=True)

    def _browse_csv(self):
        path = filedialog.asksaveasfilename(
            defaultextension='.csv',
            filetypes=[('CSV ファイル', '*.csv'), ('すべてのファイル', '*.*')],
            initialfile='slidelib_result.csv',
        )
        if path:
            self.var_csv.set(path)

    def _log(self, text):
        def _write():
            self.log_area.config(state='normal')
            self.log_area.insert('end', text + '\n')
            self.log_area.see('end')
            self.log_area.config(state='disabled')
        self.after(0, _write)

    def _start(self):
        try:
            config = {
                'start_url':       self.var_url.get().strip(),
                'output_csv':      self.var_csv.get().strip(),
                'max_pages':       self.var_max.get(),
                'delay_sec':       self.var_delay.get(),
                'timeout_sec':     self.var_timeout.get(),
                'retry_count':     self.var_retry.get(),
                'retry_delay_sec': self.var_retry_delay.get(),
                'respect_robots':  self.var_robots.get(),
                'exclude_dirs':    parse_dir_list(self.txt_exclude.get('1.0', 'end')),
            }
        except tk.TclError:
            messagebox.showerror('入力エラー', '数値の項目が空欄か、数値以外になっています')
            return
        error = check_config(config)
        if error:
            messagebox.showerror('入力エラー', error)
            return

        self._save_settings(config)
        self._stop_event.clear()
        self.btn_start.config(state='disabled')
        self.btn_stop.config(state='normal')
        self.btn_open.config(state='disabled')
        self._last_csv = None

        self.log_area.config(state='normal')
        self.log_area.delete('1.0', 'end')
        self.log_area.config(state='disabled')

        self._check_thread = threading.Thread(
            target=run_checker,
            args=(config, self._log, self._on_done, self._stop_event),
            daemon=True,
        )
        self._check_thread.start()

    def _stop(self):
        self._stop_event.set()
        self.btn_stop.config(state='disabled')

    def _on_close(self):
        if self._check_thread and self._check_thread.is_alive():
            if not messagebox.askyesno(
                    '確認', 'チェックの実行中です。閉じると結果は保存されません。\n'
                    '結果を残す場合は「中断」を押してください。\n\n閉じますか？'):
                return
        self.destroy()

    def _on_done(self, csv_path):
        # csv_path が None ならエラー終了。開始ボタンは復帰させるが「CSVを開く」は無効のまま。
        self._last_csv = csv_path
        def _update():
            self.btn_start.config(state='normal')
            self.btn_stop.config(state='disabled')
            self.btn_open.config(state='normal' if csv_path else 'disabled')
        self.after(0, _update)

    def _open_csv(self):
        if self._last_csv and os.path.exists(self._last_csv):
            open_path(self._last_csv)

# ========================================
# エントリーポイント
# ========================================
if __name__ == '__main__':

    def _handle_exception(exc_type, exc_value, exc_tb):
        msg = ''.join(traceback.format_exception(exc_type, exc_value, exc_tb))
        try:
            import tkinter.messagebox as mb
            mb.showerror('起動エラー', msg)
        except Exception:
            pass

    sys.excepthook = _handle_exception

    try:
        app = CheckerApp()
        app.report_callback_exception = lambda *args: _handle_exception(*args)
        app.mainloop()
    except Exception:
        _handle_exception(*sys.exc_info())
