"""claude/skills/alert-triage/scripts/check_delegated.py のテスト。

gh の呼び出しは check_delegated.run を差し替えて偽の JSON を返すので、gh もネットワークも使わない。
実行: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "claude/skills/alert-triage/scripts/check_delegated.py"
_spec = importlib.util.spec_from_file_location("check_delegated", SCRIPT)
assert _spec is not None and _spec.loader is not None
check_delegated = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_delegated)

REPO = "swfz/foo"
PR_PATH = f"repos/{REPO}/pulls/12"
CHECKS_PATH = f"repos/{REPO}/commits/abc/check-runs?per_page=100"
COMMITS_PATH = f"repos/{REPO}/pulls/12/commits?per_page=100"


def pr(state="open", merged_at=None):
    return {"state": state, "merged_at": merged_at, "head": {"sha": "abc"}}


def checks(*runs):
    return {"check_runs": [{"status": s, "conclusion": c} for s, c in runs]}


def commits(*logins):
    return [{"author": {"login": login} if login else None} for login in logins]


class FakeGh:
    """gh api のパスと完全一致したら JSON を返す。登録されていないパスは失敗(None)。"""

    def __init__(self, responses):
        self.responses = {k: json.dumps(v) for k, v in responses.items()}
        self.calls = []

    def __call__(self, cmd):
        self.calls.append(cmd[-1])
        return self.responses.get(cmd[-1])


class CheckTest(unittest.TestCase):
    def check(self, responses, untouched_days=0):
        fake = FakeGh(responses)
        with mock.patch.object(check_delegated, "run", fake), redirect_stderr(io.StringIO()):
            return check_delegated.check(REPO, 12, untouched_days)

    def test_マージ済みは_merged(self):
        r = self.check({PR_PATH: pr(state="closed", merged_at="2026-12-10T03:00:00Z")}, untouched_days=1)
        self.assertEqual(r["result"], "merged")
        self.assertEqual(r["note"], "2026-12-10 にマージ済み")
        self.assertEqual(r["untouched_days"], 0)
        self.assertFalse(r["escalate"])
        self.assertEqual(r["url"], "https://github.com/swfz/foo/pull/12")

    def test_マージされずにクローズは_closed(self):
        r = self.check({PR_PATH: pr(state="closed")})
        self.assertEqual(r["result"], "closed")

    def test_CIが全部通っていれば_ci_green(self):
        r = self.check({PR_PATH: pr(), CHECKS_PATH: checks(("completed", "success"), ("completed", "skipped"))})
        self.assertEqual(r["result"], "ci_green")

    def test_実行中のチェックがあれば_running(self):
        r = self.check({PR_PATH: pr(), CHECKS_PATH: checks(("completed", "success"), ("in_progress", None))})
        self.assertEqual(r["result"], "running")

    def test_失敗が1つでもあれば実行中より失敗を優先する(self):
        r = self.check({
            PR_PATH: pr(),
            CHECKS_PATH: checks(("in_progress", None), ("completed", "failure")),
            COMMITS_PATH: commits("renovate[bot]"),
        })
        self.assertEqual(r["result"], "untouched")

    def test_失敗中でもbot以外のコミットがあれば_in_progress(self):
        r = self.check({
            PR_PATH: pr(),
            CHECKS_PATH: checks(("completed", "failure")),
            COMMITS_PATH: commits("renovate[bot]", "swfz"),
        }, untouched_days=1)
        self.assertEqual(r["result"], "in_progress")
        self.assertEqual(r["untouched_days"], 0)

    def test_botのコミットだけなら_untouched_で日数を加算する(self):
        for login in ["renovate[bot]", "dependabot[bot]", "renovate", "github-actions", None]:
            with self.subTest(login=login):
                r = self.check({
                    PR_PATH: pr(),
                    CHECKS_PATH: checks(("completed", "timed_out")),
                    COMMITS_PATH: commits(login),
                })
                self.assertEqual(r["result"], "untouched")
                self.assertEqual(r["untouched_days"], 1)
                self.assertFalse(r["escalate"])

    def test_未着手が2日続いたら_escalate(self):
        r = self.check({
            PR_PATH: pr(),
            CHECKS_PATH: checks(("completed", "failure")),
            COMMITS_PATH: commits("renovate[bot]"),
        }, untouched_days=1)
        self.assertEqual(r["untouched_days"], 2)
        self.assertTrue(r["escalate"])
        self.assertIn("2 日目", r["note"])

    def test_PRが読めなければ_unknown_で日数は据え置き(self):
        r = self.check({}, untouched_days=2)
        self.assertEqual(r["result"], "unknown")
        self.assertEqual(r["untouched_days"], 2)
        self.assertTrue(r["escalate"])

    def test_checkrunsが読めなければ_unknown(self):
        r = self.check({PR_PATH: pr()}, untouched_days=1)
        self.assertEqual(r["result"], "unknown")
        self.assertEqual(r["untouched_days"], 1)

    def test_head_shaが無ければ_unknown(self):
        r = self.check({PR_PATH: {"state": "open", "merged_at": None, "head": None}})
        self.assertEqual(r["result"], "unknown")

    def test_コミット履歴が読めなければ_unknown(self):
        r = self.check({PR_PATH: pr(), CHECKS_PATH: checks(("completed", "failure"))}, untouched_days=1)
        self.assertEqual(r["result"], "unknown")
        self.assertEqual(r["untouched_days"], 1)

    def test_JSONでない出力は読めない扱い(self):
        fake = FakeGh({})
        fake.responses[PR_PATH] = "not json"
        with mock.patch.object(check_delegated, "run", fake), redirect_stderr(io.StringIO()):
            r = check_delegated.check(REPO, 12, 0)
        self.assertEqual(r["result"], "unknown")


class MainTest(unittest.TestCase):
    def test_入力順に結果を出力する(self):
        fake = FakeGh({
            PR_PATH: pr(state="closed", merged_at="2026-12-10T03:00:00Z"),
            "repos/swfz/bar/pulls/3": pr(state="closed"),
        })
        with tempfile.TemporaryDirectory() as d:
            inp = Path(d) / "in.json"
            out = Path(d) / "out.json"
            inp.write_text(json.dumps([
                {"repo": REPO, "number": 12},
                {"repo": "swfz/bar", "number": 3, "untouched_days": 1},
            ]))
            with mock.patch.object(check_delegated, "run", fake), redirect_stdout(io.StringIO()):
                self.assertEqual(check_delegated.main(["--input", str(inp), "--output", str(out)]), 0)
            results = json.loads(out.read_text())
        self.assertEqual([r["result"] for r in results], ["merged", "closed"])
        self.assertEqual([r["repo"] for r in results], [REPO, "swfz/bar"])

    def test_output省略時は標準出力(self):
        fake = FakeGh({PR_PATH: pr(state="closed")})
        with tempfile.TemporaryDirectory() as d:
            inp = Path(d) / "in.json"
            inp.write_text(json.dumps([{"repo": REPO, "number": 12}]))
            buf = io.StringIO()
            with mock.patch.object(check_delegated, "run", fake), redirect_stdout(buf):
                check_delegated.main(["--input", str(inp)])
        self.assertEqual(json.loads(buf.getvalue())[0]["result"], "closed")


if __name__ == "__main__":
    unittest.main()
