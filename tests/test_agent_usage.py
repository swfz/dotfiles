"""bin/agent-usage のテスト。

実行: python3 -m unittest discover -s tests -p 'test_*.py'
"""
from __future__ import annotations

import datetime as dt
import importlib.machinery
import importlib.util
import io
import json
import subprocess
import tempfile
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

            item = agent_usage.collect_claude(claude_file, self.now)

        self.assertEqual(item["id"], "claude")
        self.assertEqual(item["title"], "Claude Code")
        self.assertEqual(item["icon"], "code")
        self.assertEqual(item["detail"], "🟢 5h: 30% | 🟡 7d: 70%")
        self.assertIn(f"5h reset {_local_hm(reset_5h)} (2h0m)", item["subtitle"])
        self.assertIn(f"7d reset {_local_hm(reset_7d)} (2d0h)", item["subtitle"])
        self.assertIn("updated 5m ago", item["subtitle"])

    def test_claude_ファイルなしとリセット済み(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.json"
            item_missing = agent_usage.collect_claude(missing, self.now)
            self.assertEqual(item_missing["detail"], "no data")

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
            item_passed = agent_usage.collect_claude(passed_file, self.now)

        self.assertEqual(item_passed["detail"], "🟢 5h: 45%")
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

            item = agent_usage.collect_codex(Path(tmp) / "sessions", self.now)

        self.assertEqual(item["id"], "codex")
        self.assertEqual(item["title"], "Codex")
        self.assertEqual(item["icon"], "code")
        self.assertEqual(item["detail"], "🟢 5h: 0% | 🟢 7d: 1%")
        self.assertIn("plan: plus", item["subtitle"])
        self.assertIn(f"5h reset {_local_hm(reset_5h)} (4h30m)", item["subtitle"])
        self.assertIn("updated 12m ago", item["subtitle"])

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
        self.assertEqual(items[0]["detail"], "🟢 7d: 16%")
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
        self.assertEqual([i["detail"] for i in multi_items], ["🟢 7d: 16%", "🟡 7d: 50%"])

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

    def test_main_json出力(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            claude_file = Path(tmp) / "rate-limits.json"
            codex_dir = Path(tmp) / "sessions"
            buf = io.StringIO()
            with (
                mock.patch.object(agent_usage, "resolve_agy_binary", return_value=None),
                redirect_stdout(buf),
            ):
                rc = agent_usage.main([
                    "--format",
                    "json",
                    "--claude-file",
                    str(claude_file),
                    "--codex-dir",
                    str(codex_dir),
                ])

        self.assertEqual(rc, 0)
        parsed = json.loads(buf.getvalue())
        self.assertEqual([i["id"] for i in parsed["items"]], ["claude", "codex", "agy"])
        self.assertEqual([i["icon"] for i in parsed["items"]], ["code", "code", "code"])
