# 引き継ぎ — 論文収集 GitLab / promote-sync

最終更新: 2026-12-31（JST）

## リポジトリと PR

| リポジトリ | 役割 |
|------------|------|
| [Hibisen/paper-fetcher-worker](https://github.com/Hibisen/paper-fetcher-worker) | 昇格・digest スクリプト、GitHub Actions（promote-sync） |
| GitLab `collecting-research-papers` | 正本データ（`papers.csv`、`papers/`、ログ、L1 digest） |

**マージ済み PR（paper-fetcher-worker）**

- **#4** — `url_filter` 組み込み、`build_digest` 初版
- **#5** — `fetch_error` / `short_or_empty` の skip ログ、NC 除外、`skipped_promoted` と cooldown 分離
- **#6** — L1 digest ワークフロー、`--cluster`、10k 分割・`digests/index.md`

**マージ済み（続き）:** **#7〜#11** — HANDOFF / incoming fetcher パーツA〜D（検索アダプタ・本文取得・`incoming_adapter`・昇格結合）

**テスト:** `python3 -m unittest discover -s tests -v` → **58/58 OK**（未登録ID前段チェック追加後は件数が増える）

## SSOT とスキップ記録

- 台帳はリポジトリ直下 **`papers.csv` のみ**（`manifests/papers.csv` は作らない・使わない）。
- 旧 **`保留_再利用` 表記は廃止**した。再利用抑制は次の JSONL に統一する。

| ファイル | 用途 |
|----------|------|
| `logs/promote_skip.jsonl` | 永久スキップ（`fetch_error`、`short_or_empty` 等）。`(reason, url_key)` または `(reason, paper_id)` で重複追記しない。 |
| `logs/license_excluded.jsonl` | NC（非営利）ライセンス除外。`papers/` と `papers.csv` には書かない。 |

`skipped_promoted`（CSV 上 `fetched` 済み）は **skip JSONL に書かず**、CSV のみで判定する。

## L1 / L2 digest

- **L1**（採用済み `papers/<cluster>/*.json` のみ）  
  - 出力: `digests/clusters/<cluster>-L1-<NNNN>.md`（**枝番ではなく4桁連番**、例: `CLU-0001-L1-0001`）  
  - 1万字超過時も `<cluster>-L1-0002` のように **別連番ファイル**に分割（`CLU-0001-2` のような枝番は使わない）。  
  - 一覧: `digests/index.md`（article_id・cluster・paper_ids・除外サマリー）。複数クラスタ実行時は index をマージする。
- **L2**（未常設）  
  - 設計: **L1 記事 100 本単位**で上位移行。  
  - **20 本 × 5 本の中間サマリー**はリポジトリに永続化しない **一時生成物**（ローカルまたは CI 実行時のみ）。

## 前段ワーカー（incoming fetcher）

- **パーツA〜D（実装済み）:** `query_bank` / `incoming_common` / `search_adapters` / `fetch_incoming` / `incoming_adapter` + `promote_incoming` 結合。
- 依存: PyYAML（`import yaml`）。ローカルテストは `python3 -m unittest discover -s tests -v`。

### 昇格前の `papers.csv` 登録（必須）

- レポートで **`fetch_status` / `status` が `ok` の `paper_id` は、昇格前に直下 `papers.csv` に行を用意すること**（例: `MEGA-CACHE`）。推奨: `status=pending`、先頭6列 `paper_id,cluster_id,url,status,title,license` の順を維持。
- **未登録IDは一時保留**であり、`logs/promote_skip.jsonl`（永久スキップ）や `logs/license_excluded.jsonl` には**書かない**（誤って永久除外しない）。

### `check_registered_papers.py`（前段チェック）

| モード | 用途 | 挙動 |
|--------|------|------|
| `warn` | `dry_run` / 手元確認 | `missing_in_csv` を一覧表示し **exit 0** |
| `strict` | 本番昇格（非 dry-run） | `missing_in_csv` が1件でもあれば **exit 1** で昇格を止める |

```bash
python3 scripts/check_registered_papers.py \
  --report-dir manifests/incoming_reports \
  --manifest papers.csv \
  --cluster CLU-TEST \
  --mode warn
```

GitHub Actions `promote-sync-gitlab.yml` では、`dry_run: true` のとき `warn`、`dry_run: false` のとき `strict` で **Promote の直前**に実行する。

### HTTP トランスポート（`incoming_transport.py` / `fetch_incoming.py`）

| スイッチ | 意味 |
|----------|------|
| 既定（オフライン） | 検索は空ペイロード、本文取得なし。実通信しない。 |
| `--live` または `INCOMING_LIVE_HTTP=1` | `urllib` ベースの本番トランスポート（`User-Agent`・15s タイムアウト・同一ドメイン 1.0s 間隔・429/5xx 最大2回リトライは `RetryHttpClient`）。 |
| `INCOMING_REQUIRE_CINII_KEY=1` 等 | 対応する `CINII_API_KEY` / `JSTAGE_API_KEY` / `IRDB_OAI_API_KEY` が未設定のとき **そのアダプタのみ**空返却＋警告（他は継続）。 |

```bash
python3 scripts/fetch_incoming.py --cluster CLU-TEST --papers-csv papers.csv
python3 scripts/fetch_incoming.py --cluster CLU-TEST --live --papers-csv papers.csv
```

### 長文本文キャッシュ（`text_path`）

- 5,000 字超の本文は **リポジトリルート直下** `.cache/extracted/<batch_id>/<paper_id>.txt` にのみ保存する。
- レポートの `text_path` は **`.cache/extracted/` からの相対パス**のみ昇格・抽出で読める（`incoming_adapter.safe_resolve_text_path`）。
- `.cache/` は **Git 管理外**（`.gitignore`）。手元でバッチ検証後に削除してよい。許可外パス・欠損時は `short_or_empty` 扱い。

### 昇格 `--min-chars`

- `promote_incoming.py` の既定は **300** 文字（`fetch_incoming` の `ok` しきい値と同一）。レガシー `papers/incoming/*.json` 経路は従来どおり `--min-chars` で調整可能。

## 運用コマンド（GitLab 作業ディレクトリ）

```bash
python3 scripts/promote_incoming.py manifests/incoming_reports/<batch>.json --cluster CLU-XXXX
python3 scripts/build_digest.py CLU-XXXX --output-dir digests/clusters --write-index
```

環境変数 `PROMOTE_CLUSTER_ID` は `--cluster` の既定。

## 退避

- GitLab ブランチ **`backup/pre-promote-test`** は削除しない（プロモート試験前スナップショット）。

実装詳細: [gitlab-promote-sync.md](./gitlab-promote-sync.md)