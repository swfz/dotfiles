# Artifact「Alert triage」の DB スキーマ

- slug: `97b6f0a9-2918-4b6e-8237-087b9fc6cf5e`
- URL: https://claude.ai/artifact/KjbQmweEfdpDMVAHwStVMX
- ページのソース: `../assets/triage-page.html`(変更したら publish_files で再公開する)
- ルール: `runs` は閲覧者が読み取り、書き込みはオーナーのみ

## `runs/<YYYY-MM-DD>`(JST の日付。1日1ドキュメント)

```json
{
  "date": "2026-12-10",
  "generated_at": "2026-12-10T01:05:00Z",
  "window_hours": 24,
  "raw_count": 412,
  "headline": "GCP 3件中2件に修正PR、Dataform oura は権限エラーで要判断",
  "items": [
    {
      "source": "gcp",
      "target": "memo-398111 / dataform oura",
      "title": "Dataform workflow invocation FAILED: Access Denied ...",
      "fingerprint": "a1b2c3d4e5f6",
      "count": 3,
      "severity": "ERROR",
      "first_seen": "2026-12-09T13:00:00Z",
      "last_seen": "2026-12-09T22:00:00Z",
      "status": "needs_human",
      "cause": "サービスアカウントにテーブルへの書き込み権限が無い",
      "action": "IAM 付与が必要。terraform 管理外のため手動対応",
      "pr_url": "",
      "links": [{"label": "ログ", "url": "https://console.cloud.google.com/logs/query;..."}]
    },
    {
      "source": "ci-pr",
      "target": "swfz/foo",
      "title": "chore(deps): update dependency vite to v8 — test 失敗",
      "count": 1,
      "status": "delegated",
      "pr_url": "https://github.com/swfz/foo/pull/12",
      "delegate": {
        "to": "deps-handler",
        "result": "in_progress",
        "note": "CI 失敗中。bot 以外のコミットあり(対応中)",
        "untouched_days": 0,
        "checked_at": "2026-12-10T01:05:00Z"
      }
    }
  ]
}
```

| フィールド | 値 |
|---|---|
| `source` | `gcp` / `ci-default` / `ci-pr` |
| `status` | `needs_human`(要判断) / `pr_opened`(今回PR作成) / `pr_exists`(既存PRで対応中) / `delegated`(deps-handler 等に委譲) / `transient`(一過性) |
| `target` | GCP は `<project> / <resource>`、CI は `swfz/<repo>` |
| `title` | 失敗の要約1行(CI はワークフロー名 + 失敗ステップ) |
| `delegate` | `delegated` の item だけ。`to`(委譲先)、`result`(`merged` / `closed` / `ci_green` / `running` / `in_progress` / `untouched` / `unknown`。check_delegated.py の出力)、`note`、`untouched_days`、`checked_at` |
| `carried_over` | 前回の委譲分で今回は検出されなかったもの(マージ・クローズ等)に `true`。件数の集計からは除く |
| `links` | `https://` で始まる URL のみ(ページ側で他は表示しない) |

- `raw_count` は GCP の生ログ件数(グルーピング前)。
- 失敗ゼロの日も `items: []` で書く(「見た」記録を残すため)。
- ログ本文の秘密情報らしき値は書かない。
