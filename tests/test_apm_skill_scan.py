"""bin/apm-skill-scan のテスト。

skill-scanner・git・ネットワーク・実際の ~/.claude/skills には触れない(subprocess.run とホームを差し替える)。
実行: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import importlib.machinery
import importlib.util
import io
import json
import os
import subprocess
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "bin/apm-skill-scan"
_loader = importlib.machinery.SourceFileLoader("apm_skill_scan", str(SCRIPT))
_spec = importlib.util.spec_from_loader("apm_skill_scan", _loader)
assert _spec is not None
apm_skill_scan = importlib.util.module_from_spec(_spec)
_loader.exec_module(apm_skill_scan)

SHA_A = "a" * 40
SHA_B = "b" * 40

MANIFEST = f"""name: sawafuji
targets:
  - claude
dependencies:
  apm:
    - owner/repo/skills/foo#{SHA_A} # v1.0.0
    # コメント行は飛ばす
    - other/single#{SHA_B}
  mcp: []
includes: auto
"""


def finding(rule_id="RULE", file="SKILL.md", snippet="x", severity="LOW"):
    return apm_skill_scan.Finding(rule_id, file, snippet, severity, "title")


class ParseDepsTest(unittest.TestCase):
    def test_reads_only_apm_dependencies(self):
        deps = apm_skill_scan.parse_deps(MANIFEST)
        self.assertEqual(
            deps,
            [
                apm_skill_scan.Dep("owner/repo", "skills/foo", SHA_A),
                apm_skill_scan.Dep("other/single", "", SHA_B),
            ],
        )

    def test_names(self):
        sub, single = apm_skill_scan.parse_deps(MANIFEST)
        self.assertEqual(sub.name, "owner/repo/skills/foo")
        self.assertEqual(sub.skill_name, "foo")
        self.assertEqual(single.name, "other/single")
        self.assertEqual(single.skill_name, "single")

    def test_rejects_unpinned_dependency(self):
        text = "dependencies:\n  apm:\n    - owner/repo/skills/foo#main\n"
        with self.assertRaisesRegex(apm_skill_scan.ScanError, "SHA"):
            apm_skill_scan.parse_deps(text)

    def test_ignores_trailing_comment_on_keys(self):
        text = f"dependencies:  # 第三者スキル\n  apm:  # apm\n    - owner/repo#{SHA_A} # v1.0.0\n"
        self.assertEqual(apm_skill_scan.parse_deps(text), [apm_skill_scan.Dep("owner/repo", "", SHA_A)])

    def test_rejects_empty_dependencies(self):
        for text in ("dependencies:\n  apm: []\n  mcp: []\n", "deps:\n  apm:\n    - owner/repo\n"):
            with self.subTest(text=text), self.assertRaisesRegex(apm_skill_scan.ScanError, "1 件も"):
                apm_skill_scan.parse_deps(text)

    def test_rejects_dependency_without_ref(self):
        text = "dependencies:\n  apm:\n    - owner/repo\n"
        with self.assertRaises(apm_skill_scan.ScanError):
            apm_skill_scan.parse_deps(text)


class ParseFindingsTest(unittest.TestCase):
    def test_normalizes_and_keeps_duplicates(self):
        report = {
            "findings": [
                {"rule_id": "R", "file_path": "a.js", "line_number": 3, "snippet": "  call()  ", "severity": "HIGH", "title": "t"},
                {"rule_id": "R", "file_path": "a.js", "line_number": 9, "snippet": "call()", "severity": "HIGH", "title": "t"},
                {"rule_id": "M", "file_path": "SKILL.md", "line_number": None, "snippet": None, "severity": "INFO", "title": "t"},
            ]
        }
        self.assertEqual(
            apm_skill_scan.parse_findings(report),
            [
                apm_skill_scan.Finding("M", "SKILL.md", "", "INFO", "t"),
                apm_skill_scan.Finding("R", "a.js", "call()", "HIGH", "t"),
                apm_skill_scan.Finding("R", "a.js", "call()", "HIGH", "t"),
            ],
        )

    def test_absolute_file_becomes_relative_to_skill_dir(self):
        # 一時ディレクトリの絶対パスで返る指摘も、ベースラインと照合できる相対パスにそろえる
        skill_dir = Path("/tmp/apm-skill-scan-abc/owner__repo__sha/skills/foo")
        report = {
            "findings": [
                {"rule_id": "D", "file_path": f"{skill_dir}/scripts/a.py", "snippet": None, "severity": "INFO", "title": "t"},
                {"rule_id": "R", "file_path": "scripts/b.py", "snippet": "x", "severity": "LOW", "title": "t"},
                {"rule_id": "S", "file_path": None, "snippet": None, "severity": "INFO", "title": "t"},
            ]
        }
        self.assertEqual(
            [f.file for f in apm_skill_scan.parse_findings(report, skill_dir)],
            ["scripts/a.py", "scripts/b.py", ""],
        )


class RelativeFileTest(unittest.TestCase):
    def test_keeps_relative_path(self):
        self.assertEqual(apm_skill_scan.relative_file("scripts/a.py", Path("/tmp/x")), "scripts/a.py")

    def test_keeps_absolute_path_outside_skill_dir(self):
        self.assertEqual(apm_skill_scan.relative_file("/etc/passwd", Path("/tmp/x")), "/etc/passwd")

    def test_resolves_symlinked_skill_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = Path(tmp) / "real"
            (real / "scripts").mkdir(parents=True)
            link = Path(tmp) / "link"
            os.symlink(real, link)
            # skill-scanner が解決後のパスで返しても、symlink 側のディレクトリから外せる
            file = str(real.resolve() / "scripts/a.py")
            self.assertEqual(apm_skill_scan.relative_file(file, link), "scripts/a.py")


class CompareTest(unittest.TestCase):
    def test_known_findings_pass(self):
        f = finding()
        new, stale = apm_skill_scan.compare({"dep": [f]}, {"dep": Counter([f.key])})
        self.assertEqual(new, {})
        self.assertEqual(stale, {})

    def test_line_shift_is_still_known(self):
        # 照合キーに行番号を含めないので、同じ snippet なら既知扱いになる
        f = finding(snippet="call()")
        new, _ = apm_skill_scan.compare({"dep": [f]}, {"dep": Counter([("RULE", "SKILL.md", "call()")])})
        self.assertEqual(new, {})

    def test_unknown_findings_are_reported(self):
        known, unknown = finding(snippet="old"), finding(snippet="new")
        new, _ = apm_skill_scan.compare({"dep": [known, unknown]}, {"dep": Counter([known.key])})
        self.assertEqual(new, {"dep": [unknown]})

    def test_new_dependency_has_no_baseline(self):
        f = finding()
        new, _ = apm_skill_scan.compare({"dep": [f]}, {})
        self.assertEqual(new, {"dep": [f]})

    def test_baseline_is_scoped_per_dependency(self):
        f = finding()
        new, _ = apm_skill_scan.compare({"dep": [f]}, {"other": Counter([f.key])})
        self.assertEqual(new, {"dep": [f]})

    def test_extra_finding_with_same_key_is_reported(self):
        # snippet を持たない指摘は同じキーに潰れるので、件数が増えた分を未確認にする
        f = finding(rule_id="MANIFEST", snippet="")
        new, _ = apm_skill_scan.compare({"dep": [f, f]}, {"dep": Counter([f.key])})
        self.assertEqual(new, {"dep": [f]})

    def test_stale_entries(self):
        gone = ("GONE", "a.js", "x")
        new, stale = apm_skill_scan.compare({"dep": []}, {"dep": Counter([gone])})
        self.assertEqual(new, {})
        self.assertEqual(stale, {"dep": {gone}})


class BlockingTest(unittest.TestCase):
    def test_critical_and_high_block(self):
        for severity in ("CRITICAL", "HIGH"):
            with self.subTest(severity=severity):
                f = finding(severity=severity)
                self.assertEqual(apm_skill_scan.blocking({"dep": [f]}), {"dep": [f]})

    def test_medium_and_below_do_not_block(self):
        for severity in ("MEDIUM", "LOW", "INFO"):
            with self.subTest(severity=severity):
                self.assertEqual(apm_skill_scan.blocking({"dep": [finding(severity=severity)]}), {})

    def test_unreadable_severity_blocks(self):
        # 書式が変わって重大度を読めなくなったときに、黙って通さない
        for severity in ("", "critical", "UNKNOWN"):
            with self.subTest(severity=severity):
                f = finding(severity=severity)
                self.assertEqual(apm_skill_scan.blocking({"dep": [f]}), {"dep": [f]})

    def test_keeps_only_blocking_findings(self):
        high, low = finding(snippet="high", severity="HIGH"), finding(snippet="low", severity="LOW")
        self.assertEqual(apm_skill_scan.blocking({"a": [low, high], "b": [low]}), {"a": [high]})

    def test_known_critical_does_not_block(self):
        # ベースラインに記録済みの指摘は重大度に関係なく通す
        f = finding(severity="CRITICAL")
        new, _ = apm_skill_scan.compare({"dep": [f]}, {"dep": Counter([f.key])})
        self.assertEqual(apm_skill_scan.blocking(new), {})


class BaselineRoundTripTest(unittest.TestCase):
    def test_dump_then_load(self):
        results = {"b": [finding(snippet="2")], "a": [finding(snippet="1")]}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "baseline.json"
            path.write_text(apm_skill_scan.dump_baseline(results))
            self.assertEqual(list(json.loads(path.read_text())), ["a", "b"])
            self.assertEqual(
                apm_skill_scan.load_baseline(path),
                {"a": Counter([("RULE", "SKILL.md", "1")]), "b": Counter([("RULE", "SKILL.md", "2")])},
            )

    def test_missing_baseline_is_empty(self):
        self.assertEqual(apm_skill_scan.load_baseline(Path("/nonexistent/baseline.json")), {})


def completed(returncode=0, stdout="", stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def report(*severities):
    return json.dumps(
        {"findings": [{"rule_id": "R", "file_path": "SKILL.md", "snippet": s, "severity": s, "title": "t"} for s in severities]}
    )


# 外部コマンドを差し替え、一時ディレクトリの中だけで動かすテストの土台
class IsolatedTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        patcher = mock.patch.object(apm_skill_scan.subprocess, "run", return_value=completed())
        self.run_mock = patcher.start()
        self.addCleanup(patcher.stop)

    def commands(self):
        return [call.args[0] for call in self.run_mock.call_args_list]


class RunScannerTest(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        (self.tmp / "SKILL.md").write_text("# skill")

    def test_returns_findings(self):
        self.run_mock.return_value = completed(stdout=report("HIGH"))
        self.assertEqual(
            apm_skill_scan.run_scanner(self.tmp),
            [apm_skill_scan.Finding("R", "SKILL.md", "HIGH", "HIGH", "t")],
        )
        (command,) = self.commands()
        self.assertEqual(command[:3], ["skill-scanner", "scan", str(self.tmp)])

    def test_missing_skill_md_does_not_run_scanner(self):
        (self.tmp / "SKILL.md").unlink()
        with self.assertRaisesRegex(apm_skill_scan.ScanError, "SKILL.md がありません"):
            apm_skill_scan.run_scanner(self.tmp)
        self.run_mock.assert_not_called()

    def test_scanner_not_installed(self):
        self.run_mock.side_effect = FileNotFoundError
        with self.assertRaisesRegex(apm_skill_scan.ScanError, "skill-scanner が見つかりません"):
            apm_skill_scan.run_scanner(self.tmp)

    def test_scanner_failure_includes_stderr(self):
        # 出力が正しい JSON でも、終了コードが 0 以外なら結果を信用しない
        self.run_mock.return_value = completed(returncode=1, stdout=report(), stderr="boom")
        with self.assertRaisesRegex(apm_skill_scan.ScanError, "(?s)失敗しました.*boom"):
            apm_skill_scan.run_scanner(self.tmp)

    def test_invalid_json(self):
        self.run_mock.return_value = completed(stdout="not json")
        with self.assertRaisesRegex(apm_skill_scan.ScanError, "(?s)JSON として読めません.*not json"):
            apm_skill_scan.run_scanner(self.tmp)


class FetchDepTest(IsolatedTestCase):
    dep = apm_skill_scan.Dep("owner/repo", "skills/foo", SHA_A)

    def test_fetches_pinned_sha(self):
        dest = self.tmp / f"owner__repo__{SHA_A}"
        self.assertEqual(apm_skill_scan.fetch_dep(self.dep, self.tmp), dest / "skills/foo")
        self.assertEqual(
            self.commands(),
            [
                ["git", "init", "-q", str(dest)],
                ["git", "-C", str(dest), "fetch", "-q", "--depth", "1", "https://github.com/owner/repo", SHA_A],
                ["git", "-C", str(dest), "checkout", "-q", "FETCH_HEAD"],
            ],
        )

    def test_reuses_fetched_directory(self):
        # 同じリポジトリ・SHA の別サブパスは取得し直さない
        dest = self.tmp / f"owner__repo__{SHA_A}"
        dest.mkdir()
        other = self.dep._replace(path="skills/bar")
        self.assertEqual(apm_skill_scan.fetch_dep(other, self.tmp), dest / "skills/bar")
        self.run_mock.assert_not_called()

    def test_git_failure_stops_remaining_commands(self):
        self.run_mock.side_effect = [completed(), completed(returncode=128, stderr="not found")]
        with self.assertRaisesRegex(apm_skill_scan.ScanError, "(?s)owner/repo/skills/foo の取得に失敗.*not found"):
            apm_skill_scan.fetch_dep(self.dep, self.tmp)
        self.assertEqual(len(self.commands()), 2)


class CopyDeployedTest(IsolatedTestCase):
    dep = apm_skill_scan.Dep("owner/repo", "skills/foo", SHA_A)

    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ, {"HOME": str(self.tmp / "home")})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.workdir = self.tmp / "work"
        self.workdir.mkdir()

    def test_copies_without_pycache(self):
        src = self.tmp / "home/.claude/skills/foo"
        (src / "scripts/__pycache__").mkdir(parents=True)
        (src / "SKILL.md").write_text("# skill")
        (src / "scripts/a.py").write_text("")
        (src / "scripts/__pycache__/a.pyc").write_text("")

        dest = apm_skill_scan.copy_deployed(self.dep, self.workdir)

        self.assertEqual(dest, self.workdir / "foo")
        files = sorted(path.relative_to(dest).as_posix() for path in dest.rglob("*"))
        self.assertEqual(files, ["SKILL.md", "scripts", "scripts/a.py"])

    def test_missing_skill(self):
        with self.assertRaisesRegex(apm_skill_scan.ScanError, "配置済みのスキルがありません"):
            apm_skill_scan.copy_deployed(self.dep, self.workdir)


class MainTest(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.manifest = self.tmp / "apm.yml"
        self.manifest.write_text(f"dependencies:\n  apm:\n    - owner/foo#{SHA_A}\n")
        self.baseline = self.tmp / "baseline.json"
        self.scan_output = report()
        self.run_mock.side_effect = self.fake_run
        for target in (
            mock.patch.multiple(apm_skill_scan, REPO_ROOT=self.tmp, MANIFEST=self.manifest, BASELINE=self.baseline),
            mock.patch.dict(os.environ, {"HOME": str(self.tmp / "home")}),
        ):
            target.start()
            self.addCleanup(target.stop)

    # git checkout で SKILL.md が取得され、skill-scanner が scan_output を返したことにする
    def fake_run(self, cmd, **_kwargs):
        if cmd[0] == "skill-scanner":
            return completed(stdout=self.scan_output)
        if "checkout" in cmd:
            dest = Path(cmd[2])
            dest.mkdir()
            (dest / "SKILL.md").write_text("# skill")
        return completed()

    def run_main(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch("sys.argv", ["apm-skill-scan", *args]), redirect_stdout(stdout), redirect_stderr(stderr):
            code = apm_skill_scan.main()
        return code, stdout.getvalue(), stderr.getvalue()

    def test_no_findings(self):
        code, stdout, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("[ok] owner/foo: 指摘 0 件 / 未確認 0 件", stdout)
        self.assertEqual([cmd[0] for cmd in self.commands()], ["git", "git", "git", "skill-scanner"])

    def test_unknown_high_fails(self):
        self.scan_output = report("HIGH")
        code, stdout, stderr = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("[block] owner/foo: 指摘 1 件 / 未確認 1 件", stdout)
        self.assertIn("--update-baseline", stderr)

    def test_unknown_medium_is_only_displayed(self):
        self.scan_output = report("MEDIUM")
        code, stdout, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("[new] owner/foo: 指摘 1 件 / 未確認 1 件", stdout)
        self.assertIn("MEDIUM R SKILL.md", stdout)

    def test_update_baseline_makes_findings_known(self):
        self.scan_output = report("HIGH")
        code, stdout, _ = self.run_main("--update-baseline")
        self.assertEqual(code, 0)
        self.assertIn("baseline.json", stdout)
        self.assertEqual([e["severity"] for e in json.loads(self.baseline.read_text())["owner/foo"]], ["HIGH"])

        # 記録した指摘は次の実行で既知になる
        code, stdout, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("[ok] owner/foo: 指摘 1 件 / 未確認 0 件", stdout)

    def test_stale_baseline_is_reported(self):
        self.baseline.write_text(json.dumps({"owner/foo": [{"rule_id": "GONE", "file": "a.js", "snippet": "x"}]}))
        code, stdout, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("ベースラインの GONE (a.js) はもう検出されません", stdout)

    def test_deployed_source_scans_home_without_git(self):
        skill = self.tmp / "home/.claude/skills/foo"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("# skill")
        code, _, _ = self.run_main("--source", "deployed")
        self.assertEqual(code, 0)
        self.assertEqual([cmd[0] for cmd in self.commands()], ["skill-scanner"])

    def test_scan_error_keeps_baseline(self):
        # 検査できなかったときに、空の結果でベースラインを上書きしない
        code, _, stderr = self.run_main("--source", "deployed", "--update-baseline")
        self.assertEqual(code, 2)
        self.assertIn("[error] 配置済みのスキルがありません", stderr)
        self.assertFalse(self.baseline.exists())


if __name__ == "__main__":
    unittest.main()
