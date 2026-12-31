# paper-fetcher-worker — 進捗メモ

## Step 1: 検索アダプタ URL エンコード修正（2026-12-31）

### 原因（`repr()` 仮説検証）

- `config/query_bank.yaml` の CLU-TEST 向けクエリ（`select_next_query` 結果）:
  - `repr`: `'テストクラスタ 環境 学術 要旨 filetype:pdf -広告 -PR記事 -プレスリリース'`
  - **改行・タブ等の制御文字は YAML 側に無し**（ASCII スペース `0x20` と日本語・記号のみ）。
- **仮説「アダプタの未エンコード直埋め」は当たり**。`cinii` / `jstage` / `irdb_oai` が `f"...q={query}..."` でクエリをそのまま連結し、Actions Run #23 で `URL can't contain control characters`（スペース含む）が発生。

### 修正内容

- 新規 `scripts/search_adapters/url_build.py`:
  - `sanitize_search_query`（前後 trim、`\\r\\n\\t` → 空白、連続空白正規化）
  - `encode_query_param` / `urlencode` による組み立て
  - `validate_http_request_url`（`http(s)`・netloc・未エンコード空白・`[\\x00-\\x1f\\x7f]` ガード → `SearchAdapterUrlError`）
- `cinii.py` / `jstage.py` / `irdb_oai.py` を上記ヘルパー経由に変更（IRDB の resumptionToken もエンコード）。

### TDD 経過

- **RED（修正前）**: `python3 -m unittest tests.test_search_adapter_url_encoding -v` → **4 failures**（URL に生スペース・`\\r\\n\\t` が残る）。
- **GREEN（修正後）**: `python3 -m unittest discover -s tests` → **81 tests OK**（+4 新規、既存 77 含む）。

### 残課題

- **GitLab**: `feat/clu-test-pending-papers-csv` → `main` MR マージ待ち（`CLU-TEST-SRC-322abf9d0cd6`）。
- **Actions**: 本 PR マージ後、`enable_fetch=true` + `dry_run=true` で `count > 0` / レポート生成を再確認。
- **Step 2 以降**: `dry_run=false` は strict 突合・GitLab 台帳整備後。