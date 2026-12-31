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
- 実行後: 新 Run ID を本節の表に追記すること（10 分タイマー購読で再チェック予定）。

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

---

## Step 1 未完分（2026-12-31、ブランチ `fix/step1-jstage-irdb-logging`、ベース `main` @ `97988e9d`）

### jstage HTTP 404 — 原因と公式 API 突合

| 項目 | Run #24 / 修正前 | 本 PR（公式仕様） |
|------|------------------|-------------------|
| **ベース URL** | `https://api.jstage.jst.go.jp/searchapi/do/search`（**マニュアルに無い `/search` パス**） | `https://api.jstage.jst.go.jp/searchapi/do` |
| **クエリ** | `q=...` & `format=json`（**未記載パラメータ**） | `service=3`（論文検索）+ `keyword=` + `count=`（1〜1000） |
| **レスポンス** | JSON を `json.loads`（実 API は **Atom/XML のみ**） | `opensearch:totalResults` + `entry` / `article_link` 等を XML パース |

**根拠**: J-STAGE Web API 利用マニュアル（`manual_api.pdf`、サービス説明 TAB3）— エンドポイント `…/searchapi/do`、`service=3` が論文検索、レスポンスは Atom + OpenSearch 拡張。

**ローカル live 検証（`INCOMING_LIVE_HTTP=1`、CLU-TEST 先頭クエリ）**: HTTP **200**、`raw_response_hits=1` → `extracted_candidates_count=1`（404 解消）。

### `set=CLU-TEST` 混入と分離

| 箇所 | 修正前 | 修正後 |
|------|--------|--------|
| `url_build.build_irdb_oai_list_records_url` | `set={cluster_id}` → **CLU-TEST が OAI set に直結** | `query_bank` の `irdb_oai_set`（ListSets の **setSpec `irdb`**） |
| 同上 | 非標準 `query=` クエリパラメータ | **削除**（OAI-PMH ListRecords には無い） |
| `metadataPrefix` | 存在しない `irdb` | **`jpcoar_2.0`**（`ListMetadataFormats` で確認） |
| resumption URL | `metadataPrefix` + token 同時指定 | **`verb` + `resumptionToken` のみ**（OAI 2.0） |
| `config/query_bank.yaml` | — | `CLU-0001` / `CLU-TEST` に `irdb_oai_set` / `irdb_oai_metadata_prefix` を明示 |

### 2 段ログ（`raw_response_hits` / `extracted_candidates_count`）

- `search_adapters/search_metrics.py` — 各アダプタの `search()` 終端で INFO 出力。
- `incoming_transport` — 成功時も `… search HTTP status=…` を INFO。

### dry-run 結果（ソース別）

**Actions `workflow_dispatch`**: Cloud Agent は **403** のため未起動。PR マージ後は手動: `cluster=CLU-TEST`, `enable_fetch=true`, `dry_run=true`。

**ローカル live（本ブランチ HEAD、CLU-TEST ローテーション先頭クエリ、limit=3）**:

| source | HTTP | raw_response_hits | extracted_candidates_count | 0 件時の切り分け |
|--------|-----:|------------------:|---------------------------:|------------------|
| cinii | 200 | 0 | 0 | レスポンスに `items` 0 件（クエリ狭すぎ候補） |
| jstage | 200 | 1 | 1 | — |
| irdb_oai | 200 | 0 | 0 | OAI 本文が `<error code="badArgument">`（**setSpec は `irdb` だが ListRecords は公開ハベスト向け制限の可能性**；cluster id 混入は解消済み） |

**Run #25（Actions）**: 未実行 — マージ後に Run ID をここへ追記。

### テスト

- `python3 -m unittest discover -s tests` → **81 OK**（オフラインのみ）。