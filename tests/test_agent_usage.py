"""bin/agent-usage のテスト。

実行: python3 -m unittest discover -s tests -p 'test_*.py'
"""
from __future__ import annotations

import datetime as dt
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "bin/agent-usage"
REX_CONFIG = Path(__file__).resolve().parent.parent / "config/rex/init.lua"
_loader = importlib.machinery.SourceFileLoader("agent_usage", str(SCRIPT))
_spec = importlib.util.spec_from_loader("agent_usage", _loader)
assert _spec is not None and _spec.loader is not None
agent_usage = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(agent_usage)


def _local_hm(ts: dt.datetime) -> str:
    return ts.astimezone().strftime("%m/%d %H:%M")


def _rpc_response(request_id: int, result: dict[str, object] | None = None, error: str | None = None) -> bytes:
    message: dict[str, object] = {"jsonrpc": "2.0", "id": request_id}
    if error is None:
        message["result"] = result or {}
    else:
        message["error"] = {"message": error}
    payload = json.dumps(message).encode()
    return f"Content-Length: {len(payload)}\r\n\r\n".encode() + payload


class AgentUsageTest(unittest.TestCase):
    def setUp(self) -> None:
        self.now = dt.datetime(2026, 12, 13, 9, 0, 0, tzinfo=dt.timezone.utc)

    def test_rex_モバイル用単独キー(self) -> None:
        config = REX_CONFIG.read_text(encoding="utf-8")
        self.assertIn('rex.bind("f12", "agent_usage")', config)
        self.assertNotIn('rex.bind("ctrl+t>u", "agent_usage")', config)

    def test_claude_正常系(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            claude_file = Path(tmp) / "rate-limits.json"
            reset_5h = self.now + dt.timedelta(hours=2)
            reset_7d = self.now + dt.timedelta(days=2)
            updated = self.now - dt.timedelta(minutes=5)
            claude_file.write_text(
                json.dumps({
                    "rate_limits": {
                        "five_hour": {"used_percentage": 30, "resets_at": reset_5h.timestamp()},
                        "seven_day": {"used_percentage": 70.4, "resets_at": reset_7d.timestamp()},
                    },
                    "ts": updated.timestamp(),
                }),
                encoding="utf-8",
            )

            items = agent_usage.collect_claude(claude_file, self.now)

        # Rex の一覧では detail が切れるため、枠ごとに行を分けて残り時間を detail に置く
        self.assertEqual(items, [
            {
                "id": "claude-5h", "title": "Claude Code (5h)", "icon": "code",
                "detail": "🟢 30% · 2h0m",
                "subtitle": f"reset {_local_hm(reset_5h)} (2h0m) · updated 5m ago",
            },
            {
                "id": "claude-7d", "title": "Claude Code (7d)", "icon": "code",
                "detail": "🟡 70% · 2d0h",
                "subtitle": f"reset {_local_hm(reset_7d)} (2d0h) · updated 5m ago",
            },
        ])

    def test_claude_ファイルなしとリセット済み(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.json"
            missing_items = agent_usage.collect_claude(missing, self.now)
            self.assertEqual([(i["id"], i["detail"]) for i in missing_items], [("claude", "no data")])

            passed_file = Path(tmp) / "passed.json"
            passed_reset = self.now - dt.timedelta(minutes=10)
            passed_file.write_text(
                json.dumps({
                    "rate_limits": {
                        "five_hour": {"used_percentage": 45, "resets_at": passed_reset.timestamp()},
                    },
                    "ts": (self.now - dt.timedelta(hours=1)).timestamp(),
                }),
                encoding="utf-8",
            )
            [item_passed] = agent_usage.collect_claude(passed_file, self.now)

        self.assertEqual(item_passed["detail"], "🟢 45%")
        self.assertIn("(passed)", item_passed["subtitle"])
        self.assertIn("updated 1h0m ago", item_passed["subtitle"])

    def test_codex_最新jsonlから非nullのrate_limitsを読む(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            codex_dir = Path(tmp) / "sessions/2026/12/13"
            codex_dir.mkdir(parents=True)
            reset_5h = self.now + dt.timedelta(hours=4, minutes=30)
            reset_7d = self.now + dt.timedelta(days=6)

            valid_line = json.dumps({
                "timestamp": (self.now - dt.timedelta(minutes=12)).isoformat(),
                "payload": {
                    "type": "token_count",
                    "rate_limits": {
                        "limit_id": "codex",
                        "primary": {"used_percent": 0.0, "window_minutes": 300, "resets_at": reset_5h.timestamp()},
                        "secondary": {"used_percent": 1.4, "window_minutes": 10080, "resets_at": reset_7d.timestamp()},
                        "plan_type": "plus",
                    },
                },
            })
            null_line = json.dumps({
                "timestamp": (self.now - dt.timedelta(minutes=1)).isoformat(),
                "payload": {"type": "token_count", "rate_limits": None},
            })
            session_file = codex_dir / "rollout-2026-12-13.jsonl"
            session_file.write_text(valid_line + "\n" + null_line + "\n", encoding="utf-8")

            items = agent_usage.collect_codex(Path(tmp) / "sessions", self.now)

        self.assertEqual([i["id"] for i in items], ["codex-5h", "codex-7d"])
        self.assertEqual([i["title"] for i in items], ["Codex (5h)", "Codex (7d)"])
        self.assertEqual([i["detail"] for i in items], ["🟢 0% · 4h30m", "🟢 1% · 6d0h"])
        self.assertEqual(items[0]["subtitle"], f"reset {_local_hm(reset_5h)} (4h30m) · plan: plus · updated 12m ago")

    def test_codex_取得できない場合は1行で返す(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            items = agent_usage.collect_codex(Path(tmp) / "missing", self.now)
        self.assertEqual([(i["id"], i["detail"]) for i in items], [("codex", "no data")])

    def test_agy_正常系と複数グループ(self) -> None:
        reset_time = self.now + dt.timedelta(days=6, hours=23)
        payload = {
            "status": "SUCCESS",
            "command": {
                "name": "usage",
                "data": {
                    "groups": [{
                        "name": "Gemini Models",
                        "description": "Models within this group: Gemini 4 Hydrogen",
                        "buckets": [{
                            "id": "gemini-weekly",
                            "window": "weekly",
                            "remaining_fraction": 0.8379064202308655,
                            "reset_time": reset_time.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        }],
                    }],
                },
            },
        }
        fake_proc = subprocess.CompletedProcess(
            args=["agy", "usage", "--json"],
            returncode=0,
            stdout=json.dumps(payload),
            stderr="",
        )
        with (
            mock.patch.object(agent_usage, "resolve_agy_binary", return_value="/usr/local/bin/agy"),
            mock.patch.object(agent_usage.subprocess, "run", return_value=fake_proc),
        ):
            items = agent_usage.collect_agy("agy", self.now)

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["title"], "Antigravity")
        self.assertEqual(items[0]["icon"], "code")
        self.assertEqual(items[0]["detail"], "🟢 7d: 16% (6d23h)")
        self.assertIn("Gemini 4 Hydrogen", items[0]["subtitle"])
        self.assertIn(f"7d reset {_local_hm(reset_time)} (6d23h)", items[0]["subtitle"])

        payload["command"]["data"]["groups"].append({
            "name": "Claude Models",
            "description": "Models within this group: Claude Sonnet",
            "buckets": [{"window": "weekly", "remaining_fraction": 0.5, "reset_time": reset_time.isoformat()}],
        })
        fake_proc.stdout = json.dumps(payload)
        with (
            mock.patch.object(agent_usage, "resolve_agy_binary", return_value="/usr/local/bin/agy"),
            mock.patch.object(agent_usage.subprocess, "run", return_value=fake_proc),
        ):
            multi_items = agent_usage.collect_agy("agy", self.now)

        self.assertEqual([i["title"] for i in multi_items], ["Antigravity (Gemini Models)", "Antigravity (Claude Models)"])
        self.assertEqual([i["icon"] for i in multi_items], ["code", "code"])
        self.assertEqual([i["detail"] for i in multi_items], ["🟢 7d: 16% (6d23h)", "🟡 7d: 50% (6d23h)"])

    def test_format_remaining_リセットまでの残り時間(self) -> None:
        # Rex の一覧では subtitle が切れてリセット時刻が見えないため、detail に残り時間を添える
        self.assertEqual(agent_usage.format_remaining(self.now + dt.timedelta(minutes=90), self.now), "1h30m")
        self.assertEqual(agent_usage.format_remaining(self.now - dt.timedelta(minutes=1), self.now), "")
        self.assertEqual(agent_usage.format_remaining(None, self.now), "")
        self.assertEqual(agent_usage.format_usage_metric("5h", 20, "1h30m"), "🟢 5h: 20% (1h30m)")
        self.assertEqual(agent_usage.format_usage_metric("5h", 20), "🟢 5h: 20%")

    def test_usage_badge_境界値(self) -> None:
        self.assertEqual(agent_usage.usage_badge(0), "🟢")
        self.assertEqual(agent_usage.usage_badge(49), "🟢")
        self.assertEqual(agent_usage.usage_badge(50), "🟡")
        self.assertEqual(agent_usage.usage_badge(79), "🟡")
        self.assertEqual(agent_usage.usage_badge(80), "🔴")
        self.assertEqual(agent_usage.usage_badge(100), "🔴")

    def test_agy_エラーや未検出を優雅に扱う(self) -> None:
        with mock.patch.object(agent_usage, "resolve_agy_binary", return_value=None):
            items = agent_usage.collect_agy("agy", self.now)
        self.assertEqual(items[0]["detail"], "unavailable")
        self.assertEqual(items[0]["title"], "Antigravity")
        self.assertEqual(items[0]["icon"], "code")

        with (
            mock.patch.object(agent_usage, "resolve_agy_binary", return_value="/usr/local/bin/agy"),
            mock.patch.object(agent_usage.subprocess, "run", side_effect=subprocess.TimeoutExpired("agy", 8)),
        ):
            timeout_items = agent_usage.collect_agy("agy", self.now)
        self.assertEqual(timeout_items[0]["detail"], "timeout")

    def test_agy_成功応答の構造が欠けても他の表示を妨げない(self) -> None:
        for payload in (
            {"status": "SUCCESS"},
            {"status": "SUCCESS", "command": None},
            {"status": "SUCCESS", "command": {"data": None}},
            {"status": "SUCCESS", "command": {"data": {"groups": None}}},
        ):
            with self.subTest(payload=payload):
                fake_proc = subprocess.CompletedProcess(
                    args=["agy", "usage", "--json"],
                    returncode=0,
                    stdout=json.dumps(payload),
                    stderr="",
                )
                with (
                    mock.patch.object(agent_usage, "resolve_agy_binary", return_value="/usr/local/bin/agy"),
                    mock.patch.object(agent_usage.subprocess, "run", return_value=fake_proc),
                ):
                    items = agent_usage.collect_agy("agy", self.now)
                self.assertEqual(items[0]["detail"], "no data")

    def test_copilot_rpc_応答を安全に読む(self) -> None:
        stream = _rpc_response(1, {"ok": True}) + _rpc_response(2, {"quotaSnapshots": {"chat": {}}})
        self.assertEqual(agent_usage._copilot_rpc_result(stream, 2), {"quotaSnapshots": {"chat": {}}})
        with self.assertRaisesRegex(ValueError, "not authenticated"):
            agent_usage._copilot_rpc_result(_rpc_response(2, error="not authenticated"), 2)
        for invalid in (b"", b"Content-Length: bad\r\n\r\n{}", b"Content-Length: 20\r\n\r\n{}"):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "invalid Copilot quota response"):
                agent_usage._copilot_rpc_result(invalid, 2)

    def test_copilot_使用率と対象外の枠(self) -> None:
        # 補完 (completions) は使わないため表示しない
        quota = {"quotaSnapshots": {
            "premium_interactions": {"hasQuota": False, "entitlementRequests": 0, "remainingPercentage": 0},
            "chat": {"hasQuota": True, "entitlementRequests": 200, "usedRequests": 70, "remainingPercentage": 65, "resetDate": "2026-12-14T11:47:18Z"},
            "completions": {"entitlementRequests": 2000, "usedRequests": 1500, "remainingPercentage": 25},
        }}
        auth = subprocess.CompletedProcess(args=["gh", "auth", "token"], returncode=0, stdout="secret-token\n", stderr="")
        rpc = subprocess.CompletedProcess(
            args=["copilot", "--headless", "--no-auto-update", "--stdio"],
            returncode=0,
            stdout=_rpc_response(1, {"ok": True}) + _rpc_response(2, quota),
            stderr=b"",
        )
        with (
            mock.patch.object(agent_usage, "resolve_copilot_binary", return_value="/bin/copilot"),
            mock.patch.object(agent_usage, "resolve_gh_binary", return_value="/bin/gh"),
            mock.patch.object(agent_usage.subprocess, "run", return_value=auth),
            mock.patch.object(agent_usage, "_copilot_exchange", return_value=rpc) as exchange,
        ):
            item = agent_usage.collect_copilot()

        self.assertEqual(item, {
            "id": "copilot", "title": "GitHub Copilot", "icon": "code",
            "detail": "🟢 chat: 35%",
            "subtitle": "chat 70/200",
        })
        self.assertNotIn("comp", item["detail"])
        self.assertNotIn("reset", item["subtitle"])
        self.assertEqual(exchange.call_args.args[2]["COPILOT_GITHUB_TOKEN"], "secret-token")

    def test_copilot_premium枠だけを表示する(self) -> None:
        auth = subprocess.CompletedProcess(args=["gh"], returncode=0, stdout="token", stderr="")
        quota = {"quotaSnapshots": {
            "premium_interactions": {"hasQuota": True, "entitlementRequests": 100, "usedRequests": 80, "remainingPercentage": 20},
            "chat": {"isUnlimitedEntitlement": True, "entitlementRequests": -1, "remainingPercentage": 100},
            "completions": {"entitlementRequests": 2000, "remainingPercentage": True},
        }}
        rpc = subprocess.CompletedProcess(args=["copilot"], returncode=0, stdout=_rpc_response(1, {"ok": True}) + _rpc_response(2, quota), stderr=b"")
        with (
            mock.patch.object(agent_usage, "resolve_copilot_binary", return_value="/bin/copilot"),
            mock.patch.object(agent_usage, "resolve_gh_binary", return_value="/bin/gh"),
            mock.patch.object(agent_usage.subprocess, "run", return_value=auth),
            mock.patch.object(agent_usage, "_copilot_exchange", return_value=rpc),
        ):
            item = agent_usage.collect_copilot()
        self.assertEqual(item["detail"], "🔴 premium: 80%")
        self.assertEqual(item["subtitle"], "premium 80/100")

    def test_copilot_取得不能でも一覧を返す(self) -> None:
        with mock.patch.object(agent_usage, "resolve_copilot_binary", return_value=None):
            self.assertEqual(agent_usage.collect_copilot()["detail"], "unavailable")
        with (
            mock.patch.object(agent_usage, "resolve_copilot_binary", return_value="/bin/copilot"),
            mock.patch.object(agent_usage, "resolve_gh_binary", return_value=None),
        ):
            self.assertEqual(agent_usage.collect_copilot()["detail"], "no data")

        auth_failure = subprocess.CompletedProcess(args=["gh"], returncode=1, stdout="", stderr="error")
        with (
            mock.patch.object(agent_usage, "resolve_copilot_binary", return_value="/bin/copilot"),
            mock.patch.object(agent_usage, "resolve_gh_binary", return_value="/bin/gh"),
            mock.patch.object(agent_usage.subprocess, "run", return_value=auth_failure),
        ):
            self.assertEqual(agent_usage.collect_copilot()["detail"], "no data")

        auth = subprocess.CompletedProcess(args=["gh"], returncode=0, stdout="token", stderr="")
        empty_quota = subprocess.CompletedProcess(args=["copilot"], returncode=0, stdout=_rpc_response(1, {"ok": True}) + _rpc_response(2, {"quotaSnapshots": {"premium_interactions": {"hasQuota": False}}}), stderr=b"")
        with (
            mock.patch.object(agent_usage, "resolve_copilot_binary", return_value="/bin/copilot"),
            mock.patch.object(agent_usage, "resolve_gh_binary", return_value="/bin/gh"),
            mock.patch.object(agent_usage.subprocess, "run", return_value=auth),
            mock.patch.object(agent_usage, "_copilot_exchange", return_value=empty_quota),
        ):
            self.assertEqual(agent_usage.collect_copilot()["detail"], "no data")
        rpc_error = subprocess.CompletedProcess(args=["copilot"], returncode=0, stdout=_rpc_response(1, {"ok": True}) + _rpc_response(2, error="Not authenticated"), stderr=b"")
        with (
            mock.patch.object(agent_usage, "resolve_copilot_binary", return_value="/bin/copilot"),
            mock.patch.object(agent_usage, "resolve_gh_binary", return_value="/bin/gh"),
            mock.patch.object(agent_usage.subprocess, "run", return_value=auth),
            mock.patch.object(agent_usage, "_copilot_exchange", return_value=rpc_error),
        ):
            self.assertEqual(agent_usage.collect_copilot()["detail"], "error")
        with (
            mock.patch.object(agent_usage, "resolve_copilot_binary", return_value="/bin/copilot"),
            mock.patch.object(agent_usage, "resolve_gh_binary", return_value="/bin/gh"),
            mock.patch.object(agent_usage.subprocess, "run", return_value=auth),
            mock.patch.object(agent_usage, "_copilot_exchange", side_effect=subprocess.TimeoutExpired("copilot", 6)),
        ):
            self.assertEqual(agent_usage.collect_copilot()["detail"], "timeout")

    def test_copilot_mise_installを解決する(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            copilot = Path(tmp) / ".local/share/mise/installs/npm-github-copilot/latest/bin/copilot"
            copilot.parent.mkdir(parents=True)
            copilot.touch()
            copilot.chmod(0o755)
            with (
                mock.patch.object(agent_usage.shutil, "which", return_value=None),
                mock.patch.object(agent_usage.Path, "home", return_value=Path(tmp)),
            ):
                self.assertEqual(agent_usage.resolve_copilot_binary("copilot"), str(copilot))

    def test_gh_mise_installを解決する(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gh = Path(tmp) / ".local/share/mise/installs/gh/latest/bin/gh"
            gh.parent.mkdir(parents=True)
            gh.touch()
            gh.chmod(0o755)
            with (
                mock.patch.object(agent_usage.shutil, "which", return_value=None),
                mock.patch.object(agent_usage.Path, "home", return_value=Path(tmp)),
            ):
                self.assertEqual(agent_usage.resolve_gh_binary("gh"), str(gh))

    def test_tool_env_PATHとHOMEが欠けた環境を補う(self) -> None:
        # Rex などの GUI から PATH / HOME なしで起動されると copilot のラッパーと gh auth が失敗していた
        with (
            mock.patch.dict(agent_usage.os.environ, {}, clear=True),
            mock.patch.object(agent_usage.Path, "home", return_value=Path("/home/me")),
        ):
            env = agent_usage.tool_env("/opt/copilot/bin/copilot")
        self.assertEqual(env["HOME"], "/home/me")
        self.assertEqual(
            env["PATH"].split(":"),
            ["/opt/copilot/bin", "/home/me/.local/share/mise/shims", "/usr/bin", "/bin", "/usr/sbin", "/sbin"],
        )

    def test_tool_env_既存のPATHを優先し重複させない(self) -> None:
        with mock.patch.dict(agent_usage.os.environ, {"HOME": "/h", "PATH": "/custom:/usr/bin"}, clear=True):
            env = agent_usage.tool_env("copilot")
        self.assertEqual(env["PATH"].split(":"), ["/custom", "/usr/bin", "/h/.local/share/mise/shims", "/bin", "/usr/sbin", "/sbin"])

    def test_copilot_子プロセスに補完した環境を渡す(self) -> None:
        auth = subprocess.CompletedProcess(args=["gh"], returncode=0, stdout="token", stderr="")
        quota = {"quotaSnapshots": {"chat": {"entitlementRequests": 200, "usedRequests": 6, "remainingPercentage": 97}}}
        rpc = subprocess.CompletedProcess(args=["copilot"], returncode=0, stdout=_rpc_response(1, {"ok": True}) + _rpc_response(2, quota), stderr=b"")
        with (
            mock.patch.dict(agent_usage.os.environ, {}, clear=True),
            mock.patch.object(agent_usage, "resolve_copilot_binary", return_value="/opt/copilot/bin/copilot"),
            mock.patch.object(agent_usage, "resolve_gh_binary", return_value="/opt/gh/bin/gh"),
            mock.patch.object(agent_usage.subprocess, "run", return_value=auth) as run,
            mock.patch.object(agent_usage, "_copilot_exchange", return_value=rpc) as exchange,
        ):
            item = agent_usage.collect_copilot()
        self.assertEqual(item["detail"], "🟢 chat: 3%")
        gh_env = run.call_args.kwargs["env"]
        copilot_env = exchange.call_args.args[2]
        self.assertIn("HOME", gh_env)
        self.assertIn("/usr/bin", copilot_env["PATH"].split(":"))
        self.assertIn("/opt/copilot/bin", copilot_env["PATH"].split(":"))
        self.assertEqual(copilot_env["COPILOT_GITHUB_TOKEN"], "token")

    def test_main_json出力(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            claude_file = Path(tmp) / "rate-limits.json"
            codex_dir = Path(tmp) / "sessions"
            buf = io.StringIO()
            with (
                mock.patch.object(agent_usage, "resolve_agy_binary", return_value=None),
                mock.patch.object(agent_usage, "collect_copilot", return_value={"id": "copilot", "title": "GitHub Copilot", "icon": "code", "detail": "no data", "subtitle": ""}),
                redirect_stdout(buf),
            ):
                rc = agent_usage.main([
                    "--format",
                    "json",
                    "--claude-file",
                    str(claude_file),
                    "--codex-dir",
                    str(codex_dir),
                    "--cache-dir",
                    str(Path(tmp) / "cache"),
                ])

        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual([i["id"] for i in parsed["items"]], ["claude", "codex", "agy", "copilot"])
        self.assertEqual([i["icon"] for i in parsed["items"]], ["code", "code", "code", "code"])

# stdin が閉じられると応答せずに終了する Copilot CLI の代役。実際の CLI もこの挙動で失敗していた
FAKE_COPILOT = r"""
import os, select, sys, time
data = b""
while data.count(b"Content-Length") < 2 or not data.endswith(b"}"):
    chunk = os.read(0, 65536)
    if not chunk:
        sys.exit(1)
    data += chunk
if sys.argv[1] == "hang":
    time.sleep(30)
ready, _, _ = select.select([0], [], [], 0.2)
if ready and os.read(0, 1) == b"":
    sys.exit(1)
for rid in (1, 2):
    body = ('{"jsonrpc":"2.0","id":%d,"result":{"quotaSnapshots":{}}}' % rid).encode()
    os.write(1, b"Content-Length: %d\r\n\r\n" % len(body) + body)
while os.read(0, 65536):
    pass
"""


class CopilotExchangeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.requests = agent_usage._copilot_rpc_frame("connect", 1) + agent_usage._copilot_rpc_frame("account.getQuota", 2)

    def test_応答が届くまでstdinを開けておく(self) -> None:
        proc = agent_usage._copilot_exchange(
            [sys.executable, "-c", FAKE_COPILOT, "ok"], self.requests, {}, 5, 2,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(agent_usage._copilot_rpc_result(proc.stdout, 2), {"quotaSnapshots": {}})

    def test_応答がなければタイムアウトする(self) -> None:
        started = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            agent_usage._copilot_exchange([sys.executable, "-c", FAKE_COPILOT, "hang"], self.requests, {}, 0.5, 2)
        self.assertLess(time.monotonic() - started, 5)

    def test_エラー応答も受信完了とみなす(self) -> None:
        self.assertTrue(agent_usage._copilot_has_response(_rpc_response(2, error="boom"), 2))
        self.assertTrue(agent_usage._copilot_has_response(_rpc_response(2, {"ok": True}), 2))
        self.assertFalse(agent_usage._copilot_has_response(_rpc_response(1, {"ok": True}), 2))


class CacheTest(unittest.TestCase):
    ok_items = [{"id": "agy", "detail": "🟢 7d: 2%"}]

    def test_新しいキャッシュはfetchせずに返す(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            first = agent_usage.cached_items("agy", cache_dir, 300, lambda: self.ok_items)
            fetch = mock.Mock(return_value=[{"id": "agy", "detail": "🔴 7d: 99%"}])
            second = agent_usage.cached_items("agy", cache_dir, 300, fetch)
        self.assertEqual(first, self.ok_items)
        self.assertEqual(second, self.ok_items)
        fetch.assert_not_called()

    def test_期限切れやrefreshなら取り直す(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            (cache_dir / "agy.json").write_text(json.dumps({"ts": time.time() - 301, "items": [{"id": "old"}]}), encoding="utf-8")
            self.assertEqual(agent_usage.cached_items("agy", cache_dir, 300, lambda: self.ok_items), self.ok_items)
            fresh = [{"id": "agy", "detail": "🟢 7d: 3%"}]
            self.assertEqual(agent_usage.cached_items("agy", cache_dir, 0, lambda: fresh), fresh)
            self.assertEqual(json.loads((cache_dir / "agy.json").read_text(encoding="utf-8"))["items"], fresh)

    def test_失敗した結果はキャッシュしない(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            for detail in ("error", "timeout", "unavailable", "no data"):
                with self.subTest(detail=detail):
                    agent_usage.cached_items("copilot", cache_dir, 300, lambda d=detail: [{"id": "copilot", "detail": d}])
                    self.assertFalse((cache_dir / "copilot.json").exists())

    def test_壊れたキャッシュは無視する(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            (cache_dir / "agy.json").write_text("{broken", encoding="utf-8")
            self.assertEqual(agent_usage.cached_items("agy", cache_dir, 300, lambda: self.ok_items), self.ok_items)

    def test_agyとcopilotを並行して取得する(self) -> None:
        def slow_agy(*_args: object) -> list[dict[str, object]]:
            time.sleep(0.4)
            return [{"id": "agy", "detail": "🟢 7d: 2%"}]

        def slow_copilot(*_args: object) -> dict[str, object]:
            time.sleep(0.4)
            return {"id": "copilot", "detail": "🟢 chat: 3%"}

        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.object(agent_usage, "collect_agy", side_effect=slow_agy),
            mock.patch.object(agent_usage, "collect_copilot", side_effect=slow_copilot),
        ):
            started = time.monotonic()
            result = agent_usage.collect_all(Path(tmp) / "none.json", Path(tmp) / "none", "agy", cache_dir=None)
            elapsed = time.monotonic() - started
        self.assertLess(elapsed, 0.75)
        self.assertEqual([i["id"] for i in result["items"]], ["claude", "codex", "agy", "copilot"])



class HelperFunctionTest(unittest.TestCase):
    """時刻・表示まわりの小さな関数の境界値。"""

    def setUp(self) -> None:
        self.now = dt.datetime(2026, 12, 13, 9, 0, 0, tzinfo=dt.timezone.utc)

    def test_parse_timestamp_受け付ける形式と捨てる値(self) -> None:
        epoch = dt.datetime(2026, 12, 13, 9, 0, 0, tzinfo=dt.timezone.utc)
        sec = epoch.timestamp()
        cases: list[tuple[object, dt.datetime | None]] = [
            (None, None),
            (True, None),
            (sec, epoch),
            (sec * 1000, epoch),
            (1e300, None),
            ("", None),
            ("   ", None),
            (str(int(sec)), epoch),
            ("2026-12-13T09:00:00Z", epoch),
            ("2026-12-13T18:00:00+09:00", epoch),
            ("2026-12-13T09:00:00", epoch),
            ("not a date", None),
            (["2026-12-13"], None),
        ]
        for value, expected in cases:
            with self.subTest(value=value):
                self.assertEqual(agent_usage.parse_timestamp(value), expected)

    def test_format_duration_単位の切り替え(self) -> None:
        for seconds, expected in ((0, "now"), (-5, "now"), (59, "0m"), (300, "5m"), (3600 + 1200, "1h20m"), (86400 * 2 + 3 * 3600, "2d3h")):
            with self.subTest(seconds=seconds):
                self.assertEqual(agent_usage.format_duration(seconds), expected)

    def test_format_age_更新からの経過(self) -> None:
        self.assertEqual(agent_usage.format_age(None, self.now), "")
        self.assertEqual(agent_usage.format_age(self.now - dt.timedelta(seconds=30), self.now), "just now")
        self.assertEqual(agent_usage.format_age(self.now - dt.timedelta(minutes=90), self.now), "1h30m ago")

    def test_format_reset_未来と過去(self) -> None:
        future = self.now + dt.timedelta(hours=2)
        past = self.now - dt.timedelta(minutes=1)
        self.assertEqual(agent_usage.format_reset(None, self.now), "")
        self.assertEqual(agent_usage.format_reset(future, self.now), f"{_local_hm(future)} (2h0m)")
        self.assertEqual(agent_usage.format_reset(past, self.now), f"{_local_hm(past)} (passed)")

    def test_window_label_from_minutes_枠の長さ(self) -> None:
        for minutes, expected in ((None, "limit"), (0, "limit"), (True, "1m"), (10080, "7d"), (300, "5h"), (45, "45m")):
            with self.subTest(minutes=minutes):
                self.assertEqual(agent_usage.window_label_from_minutes(minutes), expected)

    def test_agy_window_label(self) -> None:
        self.assertEqual(agent_usage._agy_window_label("weekly"), "7d")
        self.assertEqual(agent_usage._agy_window_label("5h"), "5h")
        self.assertEqual(agent_usage._agy_window_label(""), "limit")
        self.assertEqual(agent_usage._agy_window_label(None), "limit")

    def test_render_text_subtitleは字下げして続ける(self) -> None:
        result = {"items": [
            {"title": "Claude Code (5h)", "detail": "🟢 10%", "subtitle": "reset 12/13 11:00"},
            {"title": "Codex", "detail": "no data"},
        ]}
        self.assertEqual(
            agent_usage.render_text(result),
            "Claude Code (5h): 🟢 10%\n  reset 12/13 11:00\nCodex: no data",
        )
        self.assertEqual(agent_usage.render_text({}), "")


class CollectorErrorPathTest(unittest.TestCase):
    """各エージェントのデータが壊れている・欠けているときに 1 行で状態を返すこと。"""

    def setUp(self) -> None:
        self.now = dt.datetime(2026, 12, 13, 9, 0, 0, tzinfo=dt.timezone.utc)

    def _claude(self, content: str) -> list[dict[str, object]]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rate-limits.json"
            path.write_text(content, encoding="utf-8")
            return agent_usage.collect_claude(path, self.now)

    def test_claude_壊れたJSONや想定外の形(self) -> None:
        cases = [
            ("{broken", "error", "failed to read"),
            ("[]", "error", "unexpected JSON root"),
            ("{}", "no data", "rate_limits missing"),
            (json.dumps({"rate_limits": {"five_hour": "x", "seven_day": {"used_percentage": True}}}), "no data", "rate_limits empty"),
        ]
        for content, detail, subtitle in cases:
            with self.subTest(content=content):
                items = self._claude(content)
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0]["detail"], detail)
                self.assertIn(subtitle, str(items[0]["subtitle"]))

    def test_claude_tsが無ければファイルの更新時刻を使う(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rate-limits.json"
            path.write_text(json.dumps({"rate_limits": {"five_hour": {"used_percentage": 12.4}}}), encoding="utf-8")
            mtime = (self.now - dt.timedelta(minutes=10)).timestamp()
            os.utime(path, (mtime, mtime))
            items = agent_usage.collect_claude(path, self.now)
        self.assertEqual([i["id"] for i in items], ["claude-5h"])
        self.assertEqual(items[0]["detail"], "🟢 12%")
        self.assertEqual(items[0]["subtitle"], "updated 10m ago")

    def test_find_rate_limits_入れ子と深さの上限(self) -> None:
        rl = {"primary": {"used_percent": 1}}
        self.assertEqual(agent_usage._find_rate_limits({"payload": {"info": {"rate_limits": rl}}}), rl)
        self.assertIsNone(agent_usage._find_rate_limits({"rate_limits": None, "x": 1}))
        self.assertIsNone(agent_usage._find_rate_limits("not a dict"))
        deep: dict[str, object] = {"rate_limits": rl}
        for _ in range(5):
            deep = {"nested": deep}
        self.assertIsNone(agent_usage._find_rate_limits(deep))

    def test_codex_ログが無いか壊れているか中身が無い(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sessions = Path(tmp)
            items = agent_usage.collect_codex(sessions, self.now)
            self.assertEqual(items[0]["subtitle"], f"no session logs in {sessions}")

            log = sessions / "2026/12/13/rollout.jsonl"
            log.parent.mkdir(parents=True)
            log.write_text(
                "\n".join([
                    json.dumps({"rate_limits": {"primary": {"used_percent": "x"}, "secondary": "y"}}),
                    '{"rate_limits": broken',
                    json.dumps({"type": "other"}),
                ]),
                encoding="utf-8",
            )
            items = agent_usage.collect_codex(sessions, self.now)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["detail"], "no data")
        self.assertEqual(items[0]["subtitle"], "rate_limits empty in recent session")

    def test_codex_タイムスタンプが無ければファイルの更新時刻を使う(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sessions = Path(tmp)
            log = sessions / "rollout.jsonl"
            log.write_text(json.dumps({"rate_limits": {"primary": {"used_percent": 40, "window_minutes": 300}}}), encoding="utf-8")
            mtime = (self.now - dt.timedelta(minutes=3)).timestamp()
            os.utime(log, (mtime, mtime))
            items = agent_usage.collect_codex(sessions, self.now)
        self.assertEqual([i["id"] for i in items], ["codex-5h"])
        self.assertEqual(items[0]["detail"], "🟢 40%")
        self.assertIn("updated 3m ago", str(items[0]["subtitle"]))

    def test_resolve_agy_binary_パス指定とmiseの配置(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            explicit = home / "bin/agy"
            explicit.parent.mkdir(parents=True)
            explicit.touch()
            with mock.patch.object(agent_usage.shutil, "which", return_value=None):
                self.assertIsNone(agent_usage.resolve_agy_binary(str(explicit)))
                explicit.chmod(0o755)
                self.assertEqual(agent_usage.resolve_agy_binary(str(explicit)), str(explicit))

                with mock.patch.object(agent_usage.Path, "home", return_value=home):
                    self.assertIsNone(agent_usage.resolve_agy_binary("agy"))
                    shim = home / ".local/share/mise/shims/agy"
                    shim.parent.mkdir(parents=True)
                    shim.touch()
                    shim.chmod(0o755)
                    self.assertEqual(agent_usage.resolve_agy_binary("agy"), str(shim))
            with mock.patch.object(agent_usage.shutil, "which", return_value="/usr/bin/agy"):
                self.assertEqual(agent_usage.resolve_agy_binary("agy"), "/usr/bin/agy")

    def _agy(self, *, proc: subprocess.CompletedProcess[str] | None = None, error: BaseException | None = None) -> list[dict[str, object]]:
        run = mock.Mock(side_effect=error) if error is not None else mock.Mock(return_value=proc)
        with (
            mock.patch.object(agent_usage, "resolve_agy_binary", return_value="/usr/local/bin/agy"),
            mock.patch.object(agent_usage.subprocess, "run", run),
        ):
            return agent_usage.collect_agy("agy", self.now)

    def test_agy_実行失敗と不正な応答(self) -> None:
        def done(returncode: int, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(["agy"], returncode, stdout, stderr)

        items = self._agy(error=OSError("permission denied"))
        self.assertEqual(items[0]["detail"], "error")
        self.assertEqual(items[0]["subtitle"], "failed to run agy: permission denied")

        cases: list[tuple[subprocess.CompletedProcess[str], str]] = [
            (done(2, stderr="first\nnot logged in\n"), "not logged in"),
            (done(3), "exit code 3"),
            (done(0, stdout="not json"), "invalid JSON from agy usage"),
            (done(0, stdout=json.dumps({"status": "ERROR"})), "agy usage status: ERROR"),
            (done(0, stdout=json.dumps([1])), "agy usage status: unknown"),
        ]
        for proc, subtitle in cases:
            with self.subTest(subtitle=subtitle):
                items = self._agy(proc=proc)
                self.assertEqual(items[0]["detail"], "error")
                self.assertIn(subtitle, str(items[0]["subtitle"]))

    def test_agy_グループや枠の欠けた要素は飛ばす(self) -> None:
        payload = {"status": "SUCCESS", "command": {"data": {"groups": [
            {"name": "Gemini", "buckets": ["x", {"window": "weekly", "remaining_fraction": True}]},
        ]}}}
        items = self._agy(proc=subprocess.CompletedProcess(["agy"], 0, json.dumps(payload), ""))
        self.assertEqual(items, [{"id": "agy", "title": "Antigravity", "icon": "code", "detail": "no data", "subtitle": ""}])
