"""claude/skills/alert-triage/scripts/group_gcp_logs.py のテスト。

gcloud は呼ばず、LogEntry 形式の JSON を直接渡して検証する。
実行: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "claude/skills/alert-triage/scripts/group_gcp_logs.py"
_spec = importlib.util.spec_from_file_location("group_gcp_logs", SCRIPT)
assert _spec is not None and _spec.loader is not None
g = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(g)

PROJECT = "memo-398111"


def entry(
    message: str = "boom",
    *,
    rtype: str = "cloud_run_revision",
    labels: dict[str, str] | None = None,
    severity: str = "ERROR",
    ts: str = "2026-12-09T01:00:00Z",
    insert_id: str = "id1",
    payload: str = "text",
    entry_labels: dict[str, str] | None = None,
) -> dict[str, Any]:
    e: dict[str, Any] = {
        "resource": {"type": rtype, "labels": labels if labels is not None else {"service_name": "api"}},
        "severity": severity,
        "timestamp": ts,
        "insertId": insert_id,
        "logName": f"projects/{PROJECT}/logs/run.googleapis.com%2Fstderr",
    }
    if payload == "text":
        e["textPayload"] = message
    elif payload == "json":
        e["jsonPayload"] = {"message": message}
    if entry_labels is not None:
        e["labels"] = entry_labels
    return e


class ExtractMessageTest(unittest.TestCase):
    def test_text_payload(self) -> None:
        self.assertEqual(g.extract_message({"textPayload": "hello"}), "hello")

    def test_json_payload_message(self) -> None:
        self.assertEqual(g.extract_message({"jsonPayload": {"message": "m"}}), "m")

    def test_json_payload_nested_error(self) -> None:
        self.assertEqual(g.extract_message({"jsonPayload": {"error": {"message": "nested"}}}), "nested")

    def test_json_payload_without_known_key_is_dumped(self) -> None:
        self.assertEqual(g.extract_message({"jsonPayload": {"b": 1, "a": 2}}), '{"a": 2, "b": 1}')

    def test_proto_payload_status(self) -> None:
        e = {"protoPayload": {"status": {"message": "denied"}, "methodName": "x"}}
        self.assertEqual(g.extract_message(e), "denied")

    def test_proto_payload_method_fallback(self) -> None:
        self.assertEqual(g.extract_message({"protoPayload": {"methodName": "jobservice.insert"}}), "jobservice.insert")

    def test_empty(self) -> None:
        self.assertEqual(g.extract_message({}), "")


class NormalizeTest(unittest.TestCase):
    def test_numbers_uuid_hex_ts_quotes(self) -> None:
        a = g.normalize("Job 123 failed at 2026-12-09T01:02:03Z id=2761a00a-eb33-4f22-84bf-2f5532a07360 'x'")
        b = g.normalize("Job 999 failed at 2026-12-08T11:22:33.5Z id=11111111-2222-3333-4444-555555555555 'y'")
        self.assertEqual(a, b)
        self.assertIn("<uuid>", a)

    def test_hex_hash(self) -> None:
        self.assertEqual(g.normalize("sha deadbeefdeadbeef0"), "sha <hex>")

    def test_only_first_line(self) -> None:
        self.assertEqual(g.normalize("Error: x\n  at foo\n  at bar"), "Error: x")

    def test_truncated(self) -> None:
        self.assertEqual(len(g.normalize("z" * 1000)), g.MESSAGE_MAX)

    def test_blank(self) -> None:
        self.assertEqual(g.normalize("   "), "")


class IsSuccessTest(unittest.TestCase):
    def test_label_state_succeeded(self) -> None:
        self.assertTrue(g.is_success({"labels": {"state": "SUCCEEDED"}}))

    def test_json_payload_terminal_state(self) -> None:
        self.assertTrue(g.is_success({"jsonPayload": {"terminalState": "success"}}))

    def test_failed_state(self) -> None:
        self.assertFalse(g.is_success({"labels": {"state": "FAILED"}}))

    def test_no_state(self) -> None:
        self.assertFalse(g.is_success({}))


class ResourceNameTest(unittest.TestCase):
    def test_prefers_known_label(self) -> None:
        self.assertEqual(g.resource_name({"resource": {"labels": {"repository_id": "oura"}}}), "oura")

    def test_falls_back_to_log_name(self) -> None:
        self.assertEqual(g.resource_name({"logName": "projects/p/logs/foo"}), "foo")

    def test_unknown(self) -> None:
        self.assertEqual(g.resource_name({}), "unknown")
        self.assertEqual(g.resource_type({}), "unknown")


class GroupEntriesTest(unittest.TestCase):
    def test_same_cause_is_grouped(self) -> None:
        entries = [
            entry("Job 1 failed", ts="2026-12-09T01:00:00Z", insert_id="a"),
            entry("Job 2 failed", ts="2026-12-09T03:00:00Z", insert_id="b"),
            entry("Job 3 failed", ts="2026-12-09T02:00:00Z", insert_id="c"),
        ]
        groups = g.group_entries(entries, PROJECT)
        self.assertEqual(len(groups), 1)
        grp = groups[0]
        self.assertEqual(grp["count"], 3)
        self.assertEqual(grp["first_seen"], "2026-12-09T01:00:00Z")
        self.assertEqual(grp["last_seen"], "2026-12-09T03:00:00Z")
        # サンプルは最新のもの
        self.assertEqual(grp["sample_message"], "Job 2 failed")
        self.assertEqual(grp["sample_insert_id"], "b")
        self.assertIn("insertId%3D%22b%22", grp["console_url"])
        self.assertIn(f"project={PROJECT}", grp["console_url"])

    def test_different_resources_are_separate(self) -> None:
        entries = [
            entry("boom", labels={"service_name": "api"}),
            entry("boom", labels={"service_name": "web"}),
        ]
        self.assertEqual(len(g.group_entries(entries, PROJECT)), 2)

    def test_success_entries_are_dropped(self) -> None:
        entries = [
            entry("done", rtype="dataform.googleapis.com/Repository", labels={"repository_id": "oura"},
                  entry_labels={"state": "SUCCEEDED"}),
            entry("failed", rtype="dataform.googleapis.com/Repository", labels={"repository_id": "oura"},
                  entry_labels={"state": "FAILED"}),
        ]
        groups = g.group_entries(entries, PROJECT)
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["resource_name"], "oura")

    def test_highest_severity_wins(self) -> None:
        entries = [entry(severity="ERROR"), entry(severity="CRITICAL"), entry(severity="WARNING")]
        self.assertEqual(g.group_entries(entries, PROJECT)[0]["severity"], "CRITICAL")

    def test_sorted_by_count_desc(self) -> None:
        entries = [entry("a", labels={"service_name": "x"})] + [entry("b", labels={"service_name": "y"})] * 3
        groups = g.group_entries(entries, PROJECT)
        self.assertEqual([gr["count"] for gr in groups], [3, 1])

    def test_non_dict_and_empty(self) -> None:
        self.assertEqual(g.group_entries([], PROJECT), [])
        self.assertEqual(g.group_entries(["x"], PROJECT), [])

    def test_missing_insert_id_has_no_url(self) -> None:
        e = entry()
        del e["insertId"]
        self.assertEqual(g.group_entries([e], PROJECT)[0]["console_url"], "")

    def test_unknown_severity_rank(self) -> None:
        self.assertEqual(g.severity_rank("WEIRD"), 0)


class MainTest(unittest.TestCase):
    def _write(self, data: str) -> str:
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8")
        f.write(data)
        f.close()
        self.addCleanup(Path(f.name).unlink)
        return f.name

    def test_file_to_stdout(self) -> None:
        path = self._write(json.dumps([entry("x")]))
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(g.main([path, "--project", PROJECT]), 0)
        self.assertEqual(json.loads(out.getvalue())[0]["count"], 1)

    def test_output_file(self) -> None:
        path = self._write(json.dumps([entry("x")]))
        out_path = self._write("")
        self.assertEqual(g.main([path, "--project", PROJECT, "--output", out_path]), 0)
        self.assertEqual(len(json.loads(Path(out_path).read_text(encoding="utf-8"))), 1)

    def test_wrapped_entries(self) -> None:
        path = self._write(json.dumps({"entries": [entry("x")]}))
        out = io.StringIO()
        with redirect_stdout(out):
            g.main([path, "--project", PROJECT])
        self.assertEqual(len(json.loads(out.getvalue())), 1)

    def test_empty_input_yields_empty_array(self) -> None:
        path = self._write("")
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(g.main([path, "--project", PROJECT]), 0)
        self.assertEqual(json.loads(out.getvalue()), [])

    def test_stdin(self) -> None:
        out = io.StringIO()
        with mock.patch("sys.stdin", io.StringIO(json.dumps([entry("x")]))), redirect_stdout(out):
            self.assertEqual(g.main(["-", "--project", PROJECT]), 0)
        self.assertEqual(len(json.loads(out.getvalue())), 1)

    def test_invalid_json_returns_1(self) -> None:
        path = self._write("{not json")
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(g.main([path, "--project", PROJECT]), 1)
        self.assertIn("[error]", err.getvalue())

    def test_non_list_returns_1(self) -> None:
        path = self._write('"str"')
        with redirect_stderr(io.StringIO()):
            self.assertEqual(g.main([path, "--project", PROJECT]), 1)


if __name__ == "__main__":
    unittest.main()
