# サイトクローラー

指定したURLを起点に同一ドメイン内のリンクを自動的に辿り、各ページの **title / description / H1** を収集して CSV に出力するツール。
Webサイトのディレクトリマップ（サイトマップ一覧）を作成する用途で使用する。

同じ仕組みでサイト全体を巡回し、スライドショー系JSライブラリの使用状況を調べる
**スライドライブラリチェッカー**も同梱している。

## 概要

- 開始URLから同一ドメインの `<a href>` リンクをBFS（幅優先探索）で巡回
- 各HTMLページから title, meta description, h1 を正規表現で抽出
- パスの階層構造をセグメント列（seg0, seg1, ...）としてCSVに展開
- GUI（tkinter）で操作し、PyInstallerで単体exeにビルド可能

## ファイル構成

```
サイトクローラー/
├── site_crawler_gui.py         # サイトクローラー本体（exe化対象）
├── slide_lib_checker_gui.py    # スライドライブラリチェッカー本体（exe化対象）
├── app_gui.py                  # 両ツール共通の画面（tkinter）
├── crawl_engine.py             # 両ツール共通の巡回処理・CSV出力（tkinter非依存）
├── crawler_common.py           # 両ツール共通のネットワーク・HTML解析ロジック（tkinter非依存）
├── slide_libs.py               # スライドライブラリ検出ロジック（tkinter非依存）
├── tests/
│   ├── test_crawl_engine.py    # 巡回・CSV出力のテスト（ローカルHTTPサーバーを使用）
│   └── test_pure_functions.py  # 純粋関数の挙動固定テスト（pytest）
├── .github/workflows/ci.yml    # CI（pytest 自動実行）
├── requirements.txt            # 実行時依存
├── requirements-dev.txt        # 開発用依存（pytest, pyinstaller）
├── サイトクローラー.spec          # PyInstaller ビルド設定
├── スライドライブラリチェッカー.spec  # PyInstaller ビルド設定
├── build.bat                   # exe ワンクリックビルド
├── .gitattributes
├── .gitignore
└── README.md
```

> `crawl_engine.py` / `crawler_common.py` / `slide_libs.py` は GUI（tkinter）に依存しないため、
> ヘッドレス環境でも import・テストが可能。GUI ファイルから import して使う。

### 実行時に生成されるファイル

| ファイル | 説明 |
|---------|------|
| `crawler_settings.json` | サイトクローラーのGUI設定の自動保存（URL、CSV保存先など） |
| `slidecheck_settings.json` | スライドライブラリチェッカーのGUI設定の自動保存 |
| `logs/crawl_YYYYMMDD_HHMMSS.log` | クロールログ（日時付き） |
| `logs/slidecheck_YYYYMMDD_HHMMSS.log` | チェッカーログ（日時付き） |
| 指定したCSVファイル | 実行結果 |

## 機能一覧

### 基本機能
- **BFSクロール**: 開始URLから同一ドメインのリンクを幅優先で巡回
- **HTML解析**: title, meta description, h1 を正規表現で抽出
- **CSV出力**: パス階層をセグメント列に展開し、UTF-8 BOM付きで出力
- **robots.txt対応**: robots.txt を読み込み、Disallow対象をスキップ（ON/OFF可能）。`SiteCrawlerBot` 宛ての指定があればそれに、なければ `*` の指定に従う
- **開始URLの転送に対応**: 開始URLが別ドメイン（`www` の有無など）へ転送される場合は、転送先のドメインを巡回する
- **URLの扱い**: 既定ではクエリ（`?` 以降）を取り除き、同じページとみなす。「『?』以降が違うURLを別ページとして扱う」をONにすると `?id=1` と `?id=2` を区別する（`utm_*` や `gclid` などの計測用・セッション用の項目は常に無視する）

### SSL互換性
- `_SSLAdapter` により、DH鍵サイズ不足等の古いサーバーにも接続可能
- SSLセキュリティレベルを `SECLEVEL=1` に緩和して対応

### robots.txt取得の改善
- Python標準の `urllib.robotparser.read()` ではなく、`requests` セッション経由で取得
- SSL対応アダプタが適用されるため、古いサーバーでもrobots.txt取得に失敗しない
- 取得失敗時は「robots.txtなし」として続行（全ページブロックにならない）

### エンコーディング対応
- HTTPヘッダーの charset → `<meta charset>` → UTF-8 → 自動推定（`resp.apparent_encoding`）の順で文字コードを決定
- Shift_JIS は機種依存文字（①・㈱など）を含む cp932 として読み込む
- 日本語サイトの文字化けを防止

### フィルタ機能
- **除外ディレクトリ**: 指定パス配下を完全スキップ（例: `/wp-content/uploads/`）。`/old.html` のようなファイル単位の指定も可能
- **まとめるディレクトリ**: 指定パス配下のページを代表1件のみ記録（例: `/news/`）
- **WordPress投稿自動まとめ**: `/YYYY/MM/` 形式の日付パーマリンクを自動検出してまとめ
- **ページネーションスキップ**: `/page/N/`（クエリを区別する場合は `?page=N` `?paged=N` も）を自動除外

### JSインクルード対応
- jQuery `.load()` や `fetch()` でヘッダー・フッター等を動的に読み込むサイトに対応
- HTMLからインクルードパターンを自動検出し、`X-Requested-With: XMLHttpRequest` ヘッダー付きで取得
- インクルードファイル内のリンクもクロール対象に追加
- 同一ファイルはキャッシュして重複取得しない

### リトライ・エラー処理
- タイムアウト・接続エラー時に指定回数リトライ
- リトライ間隔を設定可能
- エラー種別（TIMEOUT / ERROR / HTTPステータス番号）をCSVに記録
- CSVに書き込めるかを巡回前に確認し、書き込めない場合は開始しない
- 巡回中にCSVがExcel等で開かれて保存できなくなった場合は、日時付きの別名で保存する
- 予期しないエラーで止まった場合や中断した場合も、それまでの結果をCSVに保存する

### ログ出力
- GUIのログエリアにリアルタイム表示
- `logs/` ディレクトリにタイムスタンプ付きログファイルを自動保存
- ログファイルはexe（またはスクリプト）と同じディレクトリに作成

### 設定の永続化
- GUI入力値を `crawler_settings.json` に自動保存
- 次回起動時に前回の設定を自動復元

### セキュリティ
- **Basic認証**: 開始URLに `https://user:pass@example.com/` の形で指定できる。パスワードは対象サイトにだけ送り、CSV・ログ・設定ファイルには残さない（次回起動時は再入力が必要）
- **CSVの数式対策**: `=` `+` `-` `@` で始まるタイトル等は、Excelで数式として実行されないよう先頭に `'` を付ける
- **巨大・不正なページへの対策**: 1ページの読み込みは5MBまで。閉じ忘れのタグを大量に含むページでも処理が止まらない
- **SSL**: 古いサーバーに接続するため暗号の強度の下限は緩めているが、証明書の検証は常に行う

### その他
- リダイレクト先URLの重複記録を防止
- 非HTMLコンテンツ（PDF、画像等）は拡張子ベースでスキップ
- クロール中断ボタンあり
- 巡回中は取得ページ数・残り件数・経過時間を表示
- 既存のCSVに上書きする場合は、開始時に確認する
- 完了後「CSVを開く」「保存先フォルダ」ボタンで結果を開ける

## GUI設定項目

| 項目 | デフォルト値 | 説明 |
|------|------------|------|
| クロール開始URL | （空欄） | クロールの起点URL |
| 出力CSVファイル | `<exeと同じ場所>/site_crawl_result.csv` | CSV出力先パス |
| 最大ページ数 | 2000 | 取得するページ数の上限（スキップしたURLは数えない） |
| リクエスト間隔 | 1.5秒 | ページ間の待機時間 |
| タイムアウト | 20秒 | 1リクエストのタイムアウト |
| 試行回数（リトライ含む） | 3回 | 1リクエストの最大試行回数。最低1（1=リトライなし） |
| リトライ待機 | 3.0秒 | リトライ前の待機時間 |
| robots.txt に従う | ON | robots.txtに従うか |
| 「?」以降が違うURLを別ページとして扱う | OFF | 商品詳細などがクエリだけで切り替わるサイト向け。カレンダーや並べ替えのURLが多いサイトではページ数が大きく増えることがある |
| WordPress投稿を1件にまとめる | OFF | 日付パーマリンク検出 |
| 一覧の2ページ目以降を除く | OFF | /page/N/ 除外 |

## CSV出力形式

```
seg0, seg1, seg2, ..., segN, url, status, title, description, h1
```

- **seg0**: ルート（トップページ）のタイトルが入る
- **seg1〜segN**: 各階層。そのページが属する最下層のセグメント列にのみタイトルを配置
- **上位階層のセルは空**: ツリー構造を表現するため、タイトルは最深セグメントにのみ出力
- **列数は自動可変**: クロール結果の最深パスに合わせてseg列数が決まる
- **エンコーディング**: UTF-8 BOM付き（Excelで直接開いても文字化けしない）

### 出力例

| seg0 | seg1 | seg2 | url | status | title |
|------|------|------|-----|--------|-------|
| トップページ | | | https://example.com/ | 200 | トップページ |
| | 会社概要 | | https://example.com/about/ | 200 | 会社概要 |
| | | 代表挨拶 | https://example.com/about/greeting/ | 200 | 代表挨拶 |
| | お知らせ | | https://example.com/news/ | 200 | お知らせ |

## スライドライブラリチェッカー

サイト内の各ページを巡回し、読み込まれているスライドショー系ライブラリとバージョンを
CSV（`url, title, library, version, status, load_url`）に出力する。
設定項目はサイトクローラーと共通（まとめ・ページネーションの設定を除く）。

**検出対象**: Swiper / Slick / Owl Carousel / Splide / Glide.js / bxSlider / Flickity / Tiny Slider / lightSlider / Keen Slider

| status | 意味 |
|--------|------|
| 使用中 | ライブラリの読み込みと、スライド用のHTML構造の両方がある |
| 初期化のみ（HTML構造なし） | 読み込みと、ページ内 `<script>` での初期化コードがある |
| 読み込みのみ | 読み込みだけを確認できた |

> 「読み込みのみ」は未使用とは限らない。JavaScript は実行しないため、外部の js ファイルで
> 初期化しているページ（Slick や bxSlider に多い）も「読み込みのみ」になる。

## スキップ対象の拡張子

以下の拡張子を持つURLはクロール対象外（キューに追加しない）:

`.pdf` `.jpg` `.jpeg` `.png` `.gif` `.webp` `.svg` `.zip` `.docx` `.xlsx` `.pptx` `.doc` `.xls` `.ppt` `.mp4` `.mp3` `.mov` `.avi` `.wmv` `.css` `.js` `.ico` `.woff` `.woff2` `.ttf` `.eot` `.avif` `.bmp` `.webm` `.m4v` `.m4a` `.wav` `.rar` `.7z` `.gz` `.tar` `.lzh` `.exe` `.msi` `.dmg` `.csv` `.json` `.xml`

## 動作環境

- **OS**: Windows 10/11
- **Python**: 3.10以上
- **依存パッケージ**: `requests`（標準ライブラリ以外で必要なのはこれのみ）

## セットアップ

```bash
pip install -r requirements.txt
```

## 実行方法

### スクリプトとして実行

```bash
python site_crawler_gui.py        # サイトクローラー
python slide_lib_checker_gui.py   # スライドライブラリチェッカー
```

## テスト

GUI に依存しないロジック（`crawl_engine.py` / `crawler_common.py` / `slide_libs.py`）には
pytest テストを用意している（外部ネットワークは不要）。push / PR 時に GitHub Actions（`.github/workflows/ci.yml`）で
Python 3.10〜3.12 に対して自動実行される。

```bash
pip install -r requirements-dev.txt
pytest -v
```

### exeビルド

#### かんたんビルド（推奨）

`build.bat` を**ダブルクリック**するだけで、2つのexeが生成される。
内部で次を自動実行する: Python検出 → 仮想環境（`.venv`）作成 → 依存パッケージ
インストール → 両 `.spec` を PyInstaller でビルド。完了後 `dist` フォルダが開く。

> 事前に Python 3.10以上のインストールが必要（インストール時に「Add Python to PATH」を
> 有効にしておくこと）。それ以外の準備は不要。

#### 手動ビルド

```bash
pip install pyinstaller
pyinstaller サイトクローラー.spec
pyinstaller スライドライブラリチェッカー.spec
```

ビルド後、`dist/サイトクローラー.exe` と `dist/スライドライブラリチェッカー.exe` が生成される。

### exe実行時の注意

- `crawler_settings.json` と `logs/` ディレクトリはexeと同じ場所に作成される
- exeを更新（再ビルド）する際は、実行中のexeを先に閉じること（PermissionError防止）

## リポジトリ

GitHub: [uriu1709/site-crawler](https://github.com/uriu1709/site-crawler)
