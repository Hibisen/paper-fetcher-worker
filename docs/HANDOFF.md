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

**テスト:** `python3 -m unittest discover -s tests -v` → **15/15 OK**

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

- **パーツA（実装済み）:** `config/query_bank.yaml`、`scripts/incoming_common.py`（NFKC・クエリローテーション・`logs/query_history.jsonl`・`url_filter` / `license_nc` 事前除外）。HTTP 検索・PDF 抽出は未実装。
- 依存: PyYAML（`import yaml`）。ローカルテストは `python3 -m unittest discover -s tests -v`。

## 運用コマンド（GitLab 作業ディレクトリ）

```bash
python3 scripts/promote_incoming.py manifests/incoming_reports/<batch>.json --cluster CLU-XXXX
python3 scripts/build_digest.py CLU-XXXX --output-dir digests/clusters --write-index
```

環境変数 `PROMOTE_CLUSTER_ID` は `--cluster` の既定。

## 退避

- GitLab ブランチ **`backup/pre-promote-test`** は削除しない（プロモート試験前スナップショット）。

実装詳細: [gitlab-promote-sync.md](./gitlab-promote-sync.md)