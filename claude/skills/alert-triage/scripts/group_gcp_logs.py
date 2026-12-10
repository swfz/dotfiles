#!/usr/bin/env python3
"""gcloud logging read の結果(JSON配列)を「同じ原因」単位にまとめる。

日次で数百件出るエラーログをそのままエージェントに渡すとコンテキストを圧迫し、
同じ原因の失敗を何度も調査してしまう。そこで次のキーでグルーピングする:

    (resource.type, リソース名, 正規化したメッセージ)

正規化では数字・UUID・16進ハッシュ・引用符内の値をプレースホルダに置き換え、
実行IDや時刻だけが違うログを同一グループにする。

成功状態を示すエントリ(Dataform の state=SUCCEEDED など)は除外する。
ログベースアラートには成功通知も混ざっているため、ここで落としておく。

使い方:
    gcloud logging read 'severity>=ERROR' --freshness=1d --format=json > logs.json
    python3 group_gcp_logs.py logs.json --project memo-398111 --output groups.json
    cat logs.json | python3 group_gcp_logs.py - --project memo-398111

出力はグループの JSON 配列(件数の多い順)。対象がゼロなら空配列。
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote

# 成功・正常終了を示す state 値。これらはアラート対象外として捨てる。
SUCCESS_STATES = {"SUCCEEDED", "SUCCESS", "COMPLETED", "OK", "DONE"}

# resource.labels のうち「どのリソースか」を表すラベル。先に見つかったものを採用する。
RESOURCE_NAME_LABELS = (
    "service_name",  # Cloud Run service
    "job_name",  # Cloud Run job / Cloud Scheduler
    "function_name",  # Cloud Functions
    "workflow_id",  # Workflows
    "repository_id",  # Dataform
    "dataset_id",  # BigQuery
    "topic_id",
    "subscription_id",
    "instance_id",
)

MESSAGE_MAX = 300

_NORMALIZERS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"), "<uuid>"),
    (re.compile(r"\b[0-9a-fA-F]{16,}\b"), "<hex>"),
    (re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?Z?"), "<ts>"),
    (re.compile(r"'[^']*'"), "'<v>'"),
    (re.compile(r'"[^"]*"'), '"<v>"'),
    (re.compile(r"\d+"), "<n>"),
    (re.compile(r"\s+"), " "),
]

_SEVERITY_ORDER = ["DEFAULT", "DEBUG", "INFO", "NOTICE", "WARNING", "ERROR", "CRITICAL", "ALERT", "EMERGENCY"]


def extract_message(entry: dict[str, Any]) -> str:
    """LogEntry から人が読むべきメッセージを取り出す。"""
    if isinstance(entry.get("textPayload"), str):
        return str(entry["textPayload"])
    payload = entry.get("jsonPayload")
    if isinstance(payload, dict):
        for key in ("message", "error", "msg", "errorMessage", "status"):
            value = payload.get(key)
            if isinstance(value, str) and value:
                return value
            if isinstance(value, dict) and isinstance(value.get("message"), str):
                return str(value["message"])
        return json.dumps(payload, ensure_ascii=False, sort_keys=True)
    proto = entry.get("protoPayload")
    if isinstance(proto, dict):
        status = proto.get("status")
        if isinstance(status, dict) and isinstance(status.get("message"), str):
            return str(status["message"])
        method = proto.get("methodName")
        if isinstance(method, str):
            return method
    return ""


def normalize(message: str) -> str:
    """実行ごとに変わる値を潰して、同じ原因のメッセージを同じ文字列にする。"""
    text = message.strip().splitlines()[0] if message.strip() else ""
    for pattern, repl in _NORMALIZERS:
        text = pattern.sub(repl, text)
    return text.strip()[:MESSAGE_MAX]


def is_success(entry: dict[str, Any]) -> bool:
    """成功状態を示すエントリなら True。"""
    candidates: list[Any] = []
    labels = entry.get("labels")
    if isinstance(labels, dict):
        candidates.append(labels.get("state"))
    payload = entry.get("jsonPayload")
    if isinstance(payload, dict):
        candidates.append(payload.get("state"))
        candidates.append(payload.get("terminalState"))
    return any(isinstance(c, str) and c.upper() in SUCCESS_STATES for c in candidates)


def resource_name(entry: dict[str, Any]) -> str:
    resource = entry.get("resource")
    labels = resource.get("labels") if isinstance(resource, dict) else None
    if isinstance(labels, dict):
        for key in RESOURCE_NAME_LABELS:
            value = labels.get(key)
            if isinstance(value, str) and value:
                return value
    log_name = entry.get("logName")
    if isinstance(log_name, str) and "/logs/" in log_name:
        return log_name.rsplit("/logs/", 1)[1]
    return "unknown"


def resource_type(entry: dict[str, Any]) -> str:
    resource = entry.get("resource")
    if isinstance(resource, dict) and isinstance(resource.get("type"), str):
        return str(resource["type"])
    return "unknown"


def severity_rank(severity: str) -> int:
    try:
        return _SEVERITY_ORDER.index(severity.upper())
    except ValueError:
        return 0


def console_url(project: str, insert_id: str) -> str:
    query = quote(f'insertId="{insert_id}"', safe="")
    return f"https://console.cloud.google.com/logs/query;query={query}?project={project}"


def group_entries(entries: list[dict[str, Any]], project: str) -> list[dict[str, Any]]:
    """エントリをグループ化し、件数の多い順に並べて返す。"""
    groups: dict[str, dict[str, Any]] = {}
    for entry in entries:
        if not isinstance(entry, dict) or is_success(entry):
            continue
        rtype = resource_type(entry)
        rname = resource_name(entry)
        raw = extract_message(entry)
        norm = normalize(raw)
        fingerprint = hashlib.sha1(f"{rtype}|{rname}|{norm}".encode()).hexdigest()[:12]
        ts = str(entry.get("timestamp") or entry.get("receiveTimestamp") or "")
        severity = str(entry.get("severity") or "DEFAULT")
        insert_id = str(entry.get("insertId") or "")

        group = groups.get(fingerprint)
        if group is None:
            group = {
                "fingerprint": fingerprint,
                "resource_type": rtype,
                "resource_name": rname,
                "severity": severity,
                "count": 0,
                "first_seen": ts,
                "last_seen": ts,
                "normalized_message": norm,
                "sample_message": raw[:MESSAGE_MAX],
                "sample_insert_id": insert_id,
                "console_url": console_url(project, insert_id) if insert_id else "",
            }
            groups[fingerprint] = group
        group["count"] += 1
        if severity_rank(severity) > severity_rank(group["severity"]):
            group["severity"] = severity
        if ts and (not group["first_seen"] or ts < group["first_seen"]):
            group["first_seen"] = ts
        if ts and ts > group["last_seen"]:
            # 最新のサンプルを残す(原因調査は直近のログから始めたいため)
            group["last_seen"] = ts
            group["sample_message"] = raw[:MESSAGE_MAX]
            group["sample_insert_id"] = insert_id
            group["console_url"] = console_url(project, insert_id) if insert_id else ""

    return sorted(groups.values(), key=lambda g: (-g["count"], g["fingerprint"]))


def load_entries(path: str) -> list[dict[str, Any]]:
    text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    text = text.strip()
    if not text:
        return []
    data = json.loads(text)
    if isinstance(data, dict):
        # MCP の応答などで {"entries": [...]} の形に包まれている場合に対応する
        inner = data.get("entries") or data.get("result") or []
        data = inner
    if not isinstance(data, list):
        raise ValueError("入力は LogEntry の JSON 配列である必要があります")
    return [e for e in data if isinstance(e, dict)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("input", help="gcloud logging read --format=json の出力ファイル。'-' で標準入力")
    parser.add_argument("--project", required=True, help="Cloud Console リンク生成用の GCP プロジェクト ID")
    parser.add_argument("--output", help="出力先ファイル。省略時は標準出力")
    args = parser.parse_args(argv)

    try:
        entries = load_entries(args.input)
    except (OSError, ValueError) as e:
        print(f"[error] {e}", file=sys.stderr)
        return 1

    result = json.dumps(group_entries(entries, args.project), ensure_ascii=False, indent=2)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(result + "\n")
    else:
        print(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
