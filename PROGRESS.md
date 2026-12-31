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

| 指標 | Run #23（修正前） | Run（修正後 @ `325e039`） |
|------|------------------|---------------------------|
| **Run ID / URL** | [52897582540](https://github.com/Hibisen/paper-fetcher-worker/actions/runs/52897582540) | **未実行**（下記） |
| **日時 (UTC)** | 2026-12-31T03:57:19Z | — |
| **head SHA** | `dcf9e5b`（PR #14、`#15` 未反映） | `325e039`（PR #15 マージ済み）必須 |
| **入力** | CLU-TEST, enable_fetch=true, dry_run=true | 同上 |
| **fetch 出力 `count`** | **0** | **未取得** |
| **`report_path`** | `null`（fetch `--dry-run`） | **未取得** |
| **cinii** | 失敗（0 候補） | — |
| **jstage** | 失敗（0 候補） | — |
| **irdb_oai** | 失敗（0 候補） | — |

**Run #23 ソース別（ログ要約）**

| source | 成功（HTTP まで到達） | 失敗 | 主因ラベル |
|--------|----------------------:|-----:|------------|
| cinii | 0 | 1 | `URL_VALIDATION_ERROR`（未エンコードスペース） |
| jstage | 0 | 1 | `URL_VALIDATION_ERROR` |
| irdb_oai | 0 | 1 | `URL_VALIDATION_ERROR` |
| **合算候補** | **0** | — | `{"batch_id":"20261231T035732Z","count":0,"live_http":true,"report_path":null}` |

**修正後 Actions 取得状況**

- Cloud Agent の GitHub トークンは **`workflow_dispatch` 権限なし（HTTP 403）** のため、本セッションでは **`promote-sync-gitlab` を自動起動できず**、実ネットワーク結果は未回収。
- **手動実行（隆馬）**: Actions → Promote and Sync to GitLab → branch `main` → `cluster=CLU-TEST`, `enable_fetch=true`, `dry_run=true`。
- 実行後: 新 Run ID を本節の表に追記すること。
- **自動再チェック（2026-12-31T22:43Z）**: `promote-sync-gitlab` 総 Run 数 **23 のまま**（最新も Run #23 @ `dcf9e5b`）。**`325e039` 上の Run はまだ無し**。

### 3) 0 件クエリの原因分類（Run #23 時点）

| 分類 | 件数（ソース×クエリ） | 該当 | 次アクション |
|------|----------------------:|------|------------|
| `URL_VALIDATION_ERROR` | **3** | CLU-TEST 先頭クエリ × cinii/jstage/irdb_oai すべて | **PR #15 で対応済み**（要: 修正後 Actions で再計測） |
| `QUERY_TOO_NARROW` | 0（未到達） | — | 修正後 HTTP 到達後に再分類 |
| `HTTP_ERROR` | 0（未到達） | — | 同上 |
| `PARSER_ISSUE` | 0（未到達） | — | 同上 |
| `AUTH_OR_RATE_LIMIT` | 0（ログ上キー未設定だが未到達） | API キー env 空 | 必要ソースのみ Secrets 追加を検討 |

**優先対応順**

1. **Actions 手動実行**（`main` @ `325e039`）で修正後 `count` / ソース別ログを取得。
2. 依然 0 なら **`QUERY_TOO_NARROW` / `HTTP_ERROR` / `PARSER_ISSUE`** をログ・レスポンス先頭バイトで切り分け。
3. **GitLab** `feat/clu-test-pending-papers-csv` マージ（strict 用 pending 行）。
4. `dry_run=false` は上記完了後。