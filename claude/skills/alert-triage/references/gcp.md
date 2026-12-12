# GCP 調査コマンド(gcloud CLI MCP 経由)

MCP のコマンド実行ツールに渡すときは先頭の `gcloud` を省く場合がある。ツールの説明に従う。
すべて読み取り専用のコマンドに限る。

## 対象プロジェクト

| プロジェクト | 備考 |
|---|---|
| memo-398111 | Dataform(oura ほか)、BigQuery、Cloud Run など |

## 収集

```bash
# ログベースアラートのポリシーと条件(filter)を取得
gcloud alpha monitoring policies list --project=memo-398111 \
  --format='json(name,displayName,enabled,conditions[].conditionMatchedLog.filter)'

# 各ポリシーの filter で直近24時間を取得(成功通知用のポリシーはスクリプト側で落ちる)
gcloud logging read '<filter>' --project=memo-398111 --freshness=1d --format=json --limit=500

# アラート未設定の失敗も拾う
gcloud logging read 'severity>=ERROR' --project=memo-398111 --freshness=1d --format=json --limit=1000

# 発火中のインシデント(参考情報。取得できない環境ならスキップ)
gcloud alpha monitoring incidents list --project=memo-398111 --format=json 2>/dev/null
```

2 つの取得結果は 1 つの JSON 配列に結合してから `group_gcp_logs.py` に渡す(同じ insertId の重複はグルーピングで件数が増えるだけなので、気になる場合は結合時に insertId で重複排除する)。

## 調査

```bash
# 特定リソースの前後ログ(エラー前の WARNING/INFO に原因があることが多い)
gcloud logging read 'resource.type="<type>" AND resource.labels.<label>="<name>" AND timestamp>="<first_seen>"' \
  --project=memo-398111 --limit=50 --format='value(timestamp,severity,textPayload,jsonPayload.message)'

# Dataform の実行結果(gcloud CLI MCP には dataform サブコマンドが無い。ログと BigQuery から追う)
gcloud logging read 'logName="projects/memo-398111/logs/dataform.googleapis.com%2Fworkflow_invocation_completion" AND jsonPayload.terminalState="FAILED"' \
  --project=memo-398111 --freshness=1d --format=json --limit=20
# 失敗したアクション(アサーション等)は BigQuery の監査ログに出る。エラー文とクエリを読む
gcloud logging read 'resource.type="bigquery_resource" AND severity>=ERROR AND timestamp>="<first_seen>"' \
  --project=memo-398111 --limit=20 --format='json(timestamp,protoPayload.status.message,protoPayload.serviceData.jobCompletedEvent.job.jobConfiguration.query.query)'

# Cloud Run
gcloud run services describe <service> --region=asia-northeast1 --project=memo-398111 --format=json
gcloud run jobs executions list --job=<job> --region=asia-northeast1 --project=memo-398111 --limit=5

# Workflows
gcloud workflows executions list <workflow> --location=asia-northeast1 --project=memo-398111 --limit=5

# BigQuery ジョブ失敗(テーブルの中身は bigquery MCP の execute_sql_readonly で読む。
# 例: アサーション uniqueKey(date) の失敗なら SELECT date, COUNT(1) c FROM <table> GROUP BY date HAVING c>1)
gcloud logging read 'resource.type="bigquery_resource" AND severity>=ERROR' --project=memo-398111 --freshness=1d --format=json --limit=50
```

## リソース→リポジトリの特定

1. **Dataform**: ログの `resource.labels.repository_id` を下表で引く。表に無ければ swfz の `<id>-dataform` / `dataform-<id>` を探す
   (gcloud CLI MCP では `gcloud dataform repositories describe` が使えない)。
2. **Cloud Run / Functions**: `describe` の image 名・labels・`run.googleapis.com/source-location` から推定し、`gh search code --owner swfz '<service名>'` で確認。
3. **Workflows / Scheduler / logging sink**: terraform 管理なら `gh search code --owner swfz 'google_workflows_workflow'` などで定義リポジトリを探す(例: memo-collector)。
4. 特定できたら下表に追記する PR を dotfiles に出してよい(次回から探索不要にするため)。

| GCP リソース | リポジトリ |
|---|---|
| Workflows collect-* / logging sink | swfz/memo-collector |
| Dataform repository obsidian(dataset obsidian_dataform) | swfz/obsidian-dataform |
