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

---

## Step 1 補強検証（2026-12-31、PR #15 マージ後 `main` @ `325e039`）

### 1) `query_bank` 全テンプレート `repr()` 制御文字検査（オフライン）

ローダ: `incoming_common._template_queries`（`cluster_rotation` × `enabled_axes` × `axes.*.templates` + `apply_global_excludes`）。

| cluster | index | axis | has_ctrl | detected_chars | repr_preview |
|---------|------:|------|:--------:|----------------|--------------|
| CLU-0001 | 1 | A | false | - | `'日本環境論文 環境 法令 日本 -広告 -PR記事 -プレスリリース'` |
| CLU-0001 | 2 | A | false | - | `'日本環境論文 環境省 規制 -広告 -PR記事 -プレスリリース'` |
| CLU-0001 | 3 | B | false | - | `'日本環境論文 企業 環境 取り組み -広告 -PR記事 -プレスリリース'` |
| CLU-0001 | 4 | B | false | - | `'日本環境論文 ESG サプライチェーン -広告 -PR記事 -プレスリリース'` |
| CLU-0001 | 5 | C | false | - | `'日本環境論文 地域 環境 ボランティア -広告 -PR記事 -プレスリリース'` |
| CLU-0001 | 6 | C | false | - | `'日本環境論文 自治体 環境政策 -広告 -PR記事 -プレスリリース'` |
| CLU-0001 | 7 | D | false | - | `'日本環境論文 環境 学術 要旨 filetype:pdf -広告 -PR記事 -プレスリリース'` |
| CLU-0001 | 8 | D | false | - | `'日本環境論文 環境 博士論文 審査要旨 -広告 -PR記事 -プレスリリース'` |
| CLU-TEST | 9 | D | false | - | `'テストクラスタ 環境 学術 要旨 filetype:pdf -広告 -PR記事 -プレスリリース'` |
| CLU-TEST | 10 | D | false | - | `'テストクラスタ 環境 博士論文 審査要旨 -広告 -PR記事 -プレスリリース'` |

- **合計 10 件 / 制御文字ヒット 0 件**（`[\\x00-\\x1f\\x7f]`）。YAML 側に改行・タブ・NUL は無し。
- 補足（オフライン）: 上記 10 クエリ × 3 アダプタ = **30 URL** を `url_build` で組み立て・`validate_http_request_url` 通過を確認（**URL_VALIDATION_ERROR なし**）。

### 2) 修正前後比較（Actions `promote-sync-gitlab` / CLU-TEST / `enable_fetch=true`）

| 指標 | Run #23（修正前） | **Run #24（修正後）** |
|------|------------------|----------------------|
| **Run ID / URL** | [52897582540](https://github.com/Hibisen/paper-fetcher-worker/actions/runs/52897582540) | **[53050313903](https://github.com/Hibisen/paper-fetcher-worker/actions/runs/53050313903)** |
| **日時 (UTC)** | 2026-12-31T03:57:19Z | **2026-12-31T22:43:22Z** |
| **head SHA** | `dcf9e5b`（PR #14、`#15` 未反映） | **`97988e9d`**（PR #15 + #16 マージ済み `main`） |
| **入力** | CLU-TEST, enable_fetch=true, dry_run=true | 同上 |
| **fetch 出力 `count`** | **0** | **0** |
| **`report_path`** | `null`（fetch `--dry-run`） | **`null`**（workflow `dry_run=true` → fetch `--dry-run`） |
| **fetch JSON 行** | `batch_id=20261231T035732Z` | `batch_id=20261231T224335Z`, `live_http=true` |
| **precheck** | `promote_ok=0 csv=8 missing=0` | `promote_ok=0 csv=8 missing=0` |
| **promote dry-run** | `promoted=0`（TEST-0001 skip） | 同左 |

**Run #23 ソース別（ログ要約）**

| source | 成功（HTTP まで到達） | 失敗 | 主因ラベル |
|--------|----------------------:|-----:|------------|
| cinii | 0 | 1 | `URL_VALIDATION_ERROR`（未エンコードスペース） |
| jstage | 0 | 1 | `URL_VALIDATION_ERROR` |
| irdb_oai | 0 | 1 | `URL_VALIDATION_ERROR` |
| **合算候補** | **0** | — | `{"batch_id":"20261231T035732Z","count":0,"live_http":true,"report_path":null}` |

**Run #24 ソース別（Incoming fetch ログ）**

| source | URL エンコード | HTTP / 挙動 | 候補件数 | ラベル |
|--------|:-------------:|-------------|---------:|--------|
| **cinii** | OK | 警告なし（空応答または 0 件 JSON） | **0** | `QUERY_TOO_NARROW` / `PARSER_ISSUE` |
| **jstage** | OK（percent-encoded） | **404** → 空 JSON フォールバック | **0** | **`HTTP_ERROR`** |
| **irdb_oai** | OK | 警告なし | **0** | `QUERY_TOO_NARROW`（`set=CLU-TEST` 無効の可能性） |
| **合算** | — | `{"batch_id":"20261231T224335Z","count":0,"live_http":true,"report_path":null}` | **0** | URL 層問題は解消 |

- クエリ: `テストクラスタ 環境 学術 要旨 filetype:pdf -広告 -PR記事 -プレスリリース`
- API キー env は未設定（検索は live 試行継続）。

### 3) 0 件クエリの原因分類（Run #23 vs #24）

| 分類 | Run #23 | Run #24 | 次アクション |
|------|---------|---------|------------|
| `URL_VALIDATION_ERROR` | **3**（全ソース） | **0** | クローズ（PR #15） |
| `HTTP_ERROR` | 0 | **1**（jstage **404**） | J-STAGE API URL／バージョン確認 |
| `QUERY_TOO_NARROW` | 未到達 | **0〜2**（cinii/irdb 無警告 0 件） | クエリ緩和・`filetype:pdf` 見直し |
| `PARSER_ISSUE` | 未到達 | 要調査 | 空 200 応答ならパーサ／フィールド名 |
| `AUTH_OR_RATE_LIMIT` | 未到達 | 0（404 のみ明示） | 必要なら API キー追加 |

**優先対応順（Run #24 反映後）**

1. **jstage 404** と **irdb `set=CLU-TEST`** のアダプタ／エンドポイントを確認（Step 2 候補）。
2. **GitLab** `feat/clu-test-pending-papers-csv` マージ（`CLU-TEST-SRC-322abf9d0cd6`）。
3. fetch で `count>0` かつ `ok` 出現後、`dry_run=false`（fetch は workflow `dry_run=false` 時にレポート書き出し）。