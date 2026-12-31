# GitLab promote-sync（promote-sync-gitlab.yml）

`promote-sync-gitlab` は GitLab 上の incoming を `promote_incoming.py` で昇格し、`bot/promote-*` ブランチを push したうえで MR を API 作成する。

## GitHub Secrets

| Secret | 用途 |
|--------|------|
| `GITLAB_URL` | 例: `https://gitlab.com/group/collecting-research-papers.git`（グループ/プロジェクトパス必須） |
| `GITLAB_PROJECT_WRITE_TOKEN` | `git clone` / `git push`（Basic `oauth2:TOKEN`）と MR API（`PRIVATE-TOKEN` ヘッダー）の両方 |
| `GEMINI_API_KEY` | `promote_incoming.py` 実行時に参照（現行スクリプトは未使用だが workflow で渡している） |

## 人間が行うこと: 403 insufficient_scope の解消

`git push` まで成功して MR だけ **HTTP 403** / `insufficient_scope` になる場合、YAML や JSON 形式ではなく **トークンスコープ** が不足していることが多い。

1. **GitLab**（対象プロジェクトまたは親グループ）
   - **Settings → Access tokens**（Personal / Project / Group のいずれか、運用に合わせる）
   - 新規発行または既存を確認
   - **Scopes**: 少なくとも **`api`**（MR 作成に必須）。`read_repository` / `write_repository` だけでは MR API が拒否されることがある
   - **Role**: 対象プロジェクトで **Developer 以上**（Maintainer 推奨）
2. **GitHub**（`Hibisen/paper-fetcher-worker`）
   - **Settings → Secrets and variables → Actions**
   - `GITLAB_PROJECT_WRITE_TOKEN` を上記トークンで **更新**（値はチャットやログに貼らない）
3. **Actions** で **Promote and Sync to GitLab** を **Run workflow** で再実行

## 再実行後の HTTP ステータス

| Status | 意味 | 対応 |
|--------|------|------|
| **201** | MR 新規作成成功 | 下記「201 通過後の確認」へ |
| **409** | 同じ `source_branch` 向け MR が既に存在 | 下記「409 のとき」へ |
| **403** | 権限・スコープ不足 | トークン手順をやり直す |
| その他 | ブランチ名不一致・プロジェクトパス誤り等 | ログの JSON と `GITLAB_URL` の group/repo を確認 |

### 409 のとき

1. GitLab プロジェクト → **Merge requests** で `bot/promote-` で始まるブランチの MR を検索
2. 中身が今回 push と同じなら **その MR をマージまたはクローズ** してから再実行、または MR をそのままレビューしてマージ
3. 古い `bot/promote-*` ブランチが残っている場合は、マージ済みなら削除してよい（MR 作成時 `remove_source_branch: true` 想定）

## 201 通過後の確認（コード側で自動化していない部分）

### 1. paper_id の欠番（例: JP-ENV-0005）

- **正本 CSV**: リポジトリルートの **`papers.csv` のみ**（`PAPERS_MANIFEST` / `--manifest` で上書き可。`manifests/papers.csv` は不可）
- GitLab リポを clone し、`paper_id` 列をソートして欠番を洗う（例: `JP-ENV-0004` の次が `JP-ENV-0006` なら `0005` が欠番）
- 欠番の典型理由:
  - キューからスキップ・quarantine（`papers/quarantine/`）
  - fetch バッチで `status != ok`
  - 手動削除・未登録のまま promote 未実行
- 対応: 該当 ID を `papers.csv` に意図的に入れないのか、再 fetch / 行復旧が必要かを判断

### 2. マニフェスト正本

- **正本**: ルート `papers.csv` のみ。`manifests/papers.csv` は作成・参照しない。
- マニフェストに行が無いスキップは `logs/promote_skip.jsonl` に追記される（任意参照）
- `promote_incoming.py` は起動時に `load_cache(papers.csv, logs/promote_skip.jsonl)` で URL 重複・除外を判定し、昇格前に `url_filter` の stats をログする
- まとめ記事は `python scripts/build_digest.py <cluster>`（`papers/` 実在 JSON のみ、`digests/<cluster>.md` 出力）
- 永久スキップ（`fetch_error` / `short_or_empty`）は `logs/promote_skip.jsonl`（重複追記なし）。NC 除外は `logs/license_excluded.jsonl`。`skipped_promoted` は CSV 昇格済み判定のみで skip JSONL には書かない。
- promote-sync は `PROMOTE_CLUSTER_ID=CLU-0001` で昇格後、`python3 scripts/build_digest.py CLU-0001 --output-dir digests/clusters --write-index` で L1（`CLU-0001-L1-0001` 形式の連番）と `digests/index.md` を生成し `digests/` を push する。

### 3. まとめ記事（Markdown）の保存先（GitLab 内設計案）

昇格済み JSON（`papers/<cluster>/<paper_id>.json`）と issue 向けまとめ記事を同居させる例:

```text
papers.csv                   # 台帳（正本・ルート）
manifests/
  incoming_reports/          # fetch バッチメタ
papers/
  incoming/<cluster>/        # 未昇格 JSON
  quarantine/<cluster>/      # 検疫
  <cluster>/<paper_id>.json  # 昇格済み本文ペイロード
articles/                    # まとめ記事（Markdown）
  issue/
    <cluster>/
      S0000123.md            # サイト issue ID または slug
  drafts/
    <cluster>/
      <theme-slug>.md        # 執筆前・統合前
```

- 命名: cluster は `JP-ENV` 等 fetch と同じ ID、ファイル名はサイトの issue ID（`S…`）かテーマ slug（英数字とハイフン）
- promote ワークフローは現状 `papers/` と CSV のみ push; まとめ記事を載せる場合は `articles/` を同じ commit に含めるよう将来 `PATHS_TO_ADD` を拡張する（別 GO）

## API 実装の参照（レビュー用）

- エンドポイント: `POST https://{host}/api/v4/projects/{urlencoded_path}/merge_requests`
- 認証: ヘッダー `PRIVATE-TOKEN: <token>`（push 時の `oauth2:TOKEN` Basic とは別要求だが **同じ Secret 値** でよい）
- ボディ: `source_branch`, `target_branch`, `title`, `description`, `remove_source_branch`

実装: `scripts/create_gitlab_mr.py`