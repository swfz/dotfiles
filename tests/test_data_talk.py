"""claude/skills/data-talk/scripts/data_talk.py のテスト。

CI に duckdb は無いので、クエリの実行はスタブにする。ページの動作は tests/data_talk_page_check.cjs で確かめる。
実行: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import importlib.util
import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from typing import Any
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "claude/skills/data-talk/scripts/data_talk.py"
_spec = importlib.util.spec_from_file_location("data_talk", SCRIPT)
assert _spec is not None and _spec.loader is not None
data_talk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(data_talk)

FILTERS = [{"key": "company", "label": "会社", "values": ["A社", "B社"]}]


def build(chart: dict[str, Any], rows: list[dict[str, Any]]) -> Any:
    return data_talk.build_chart(chart, rows, FILTERS)


class RenderPageTest(unittest.TestCase):
    def test_values_are_escaped_and_filled(self) -> None:
        out = data_talk.render_page("<b>件数</b>", "A & B")
        self.assertIn("<title>&lt;b&gt;件数&lt;/b&gt;</title>", out)
        self.assertIn("<p>A &amp; B</p>", out)
        self.assertNotIn("{{", out)

    def test_placeholder_in_title_is_kept_as_text(self) -> None:
        out = data_talk.render_page("{{SOURCE}}", "出典")
        self.assertIn("<title>{{SOURCE}}</title>", out)


class BuildChartTest(unittest.TestCase):
    def test_columns_and_rows(self) -> None:
        chart = build({"type": "bar", "agg": "sum"}, [{"x": "1月", "company": "A社", "y": 3}])
        self.assertEqual(chart["columns"], ["x", "company", "y"])
        self.assertEqual(chart["rows"], [["1月", "A社", 3]])

    def test_numeric_strings_from_duckdb_become_numbers(self) -> None:
        rows = [{"x": "a", "y": "12"}, {"x": "b", "y": "-1.50"}, {"x": "c", "y": None}]
        self.assertEqual([r[1] for r in build({"type": "line", "agg": "sum"}, rows)["rows"]], [12, -1.5, None])

    def test_rejected(self) -> None:
        many = [{"x": "a", "series": str(i), "y": 1} for i in range(9)]
        cases: list[tuple[str, dict[str, Any], list[dict[str, Any]]]] = [
            ("種類", {"type": "pie", "agg": "sum"}, [{"x": "a", "y": 1}]),
            ("agg なし", {"type": "bar"}, [{"x": "a", "y": 1}]),
            ("0 行", {"type": "bar", "agg": "sum"}, []),
            ("y なし", {"type": "bar", "agg": "sum"}, [{"x": "a"}]),
            ("avg に weight なし", {"type": "bar", "agg": "avg"}, [{"x": "a", "y": 1}]),
            ("heatmap に series なし", {"type": "heatmap", "agg": "sum"}, [{"x": "a", "y": 1}]),
            ("文字の y", {"type": "bar", "agg": "sum"}, [{"x": "a", "y": "多い"}]),
            ("NaN", {"type": "bar", "agg": "sum"}, [{"x": "a", "y": "nan"}]),
            ("散布図の x が文字", {"type": "scatter", "agg": "none"}, [{"x": "a", "y": 1}]),
            ("知らない列", {"type": "bar", "agg": "sum"}, [{"x": "a", "y": 1, "email": "z"}]),
            ("選択肢にない値", {"type": "bar", "agg": "sum"}, [{"x": "a", "y": 1, "company": "Z社"}]),
            ("none に絞り込み", {"type": "bar", "agg": "none"}, [{"x": "a", "y": 1, "company": "A社"}]),
            ("none に重複", {"type": "bar", "agg": "none"}, [{"x": "a", "y": 1}, {"x": "a", "y": 2}]),
            ("絞り込みが真偽値", {"type": "bar", "agg": "sum"}, [{"x": "a", "y": 1, "company": True}]),
            ("絞り込みが NULL", {"type": "bar", "agg": "sum"}, [{"x": "a", "y": 1, "company": None}]),
            ("x が NULL", {"type": "bar", "agg": "sum"}, [{"x": None, "y": 1}]),
            ("series が NULL", {"type": "line", "agg": "sum"}, [{"x": "a", "series": None, "y": 1}]),
            ("x が NaN", {"type": "line", "agg": "sum"}, [{"x": float("nan"), "y": 1}]),
            ("name が NULL", {"type": "scatter", "agg": "none"}, [{"x": 1, "y": 1, "name": None}]),
            ("weight が NULL", {"type": "bar", "agg": "avg"}, [{"x": "a", "y": 1, "weight": None}]),
            ("分子が NULL の平均", {"type": "bar", "agg": "avg"}, [{"x": "a", "y": None, "weight": 5}]),
            ("scope が文字列", {"type": "bar", "agg": "none", "scope": "A社"}, [{"x": "a", "y": 1}]),
            ("scope と同じ列", {"type": "bar", "agg": "sum", "scope": {"company": "A社"}}, [{"x": "a", "y": 1, "company": "A社"}]),
            ("合計に weight", {"type": "bar", "agg": "sum"}, [{"x": "a", "y": 1, "weight": 1}]),
            ("系列が複数の hi", {"type": "line", "agg": "sum", "hi": ["a"]}, many[:2]),
            ("散布図の平均", {"type": "scatter", "agg": "avg"}, [{"x": 1, "y": 1, "weight": 1}]),
            ("hi が配列でない", {"type": "bar", "agg": "sum", "hi": 8}, [{"x": 8, "y": 1}]),
            ("hi が x に無い", {"type": "bar", "agg": "sum", "hi": ["9"]}, [{"x": 8, "y": 1}]),
            ("系列 9", {"type": "line", "agg": "sum"}, many),
            ("散布図の系列 4", {"type": "scatter", "agg": "none"}, [{**r, "x": 1} for r in many[:4]]),
            ("平均の積み上げ", {"type": "bar", "agg": "avg"}, [{**r, "weight": 1} for r in many[:2]]),
            ("負の積み上げ", {"type": "bar", "agg": "sum"}, [{**r, "y": -1} for r in many[:2]]),
        ]
        for name, chart, rows in cases:
            with self.subTest(name), self.assertRaises(data_talk.DataTalkError):
                build(chart, rows)

    def test_accepted(self) -> None:
        many = [{"x": "a", "series": str(i), "y": 1} for i in range(9)]
        self.assertEqual(len(build({"type": "heatmap", "agg": "sum"}, many)["rows"]), 9)
        self.assertEqual(len(build({"type": "line", "agg": "none"}, many[:2])["rows"]), 2)
        years = [{"key": "year", "label": "年", "values": ["2026"]}]
        chart = data_talk.build_chart({"type": "bar", "agg": "sum"}, [{"x": "a", "y": 1, "year": 2026}], years)
        self.assertEqual(chart["rows"], [["a", 1, "2026"]])


class MainTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def run_main(self, *argv: str, stdout: str = "", code: int = 0) -> tuple[int, str, Any]:
        done = subprocess.CompletedProcess([], code, stdout=stdout, stderr="壊れた SQL")
        err = io.StringIO()
        with mock.patch.object(data_talk.subprocess, "run", return_value=done) as run:
            with redirect_stdout(io.StringIO()), redirect_stderr(err):
                result = data_talk.main(list(argv))
        return result, err.getvalue(), run

    def spec(self, **extra: Any) -> str:
        path = self.dir / "spec.json"
        base = {"order": 1, "question": "規模は？", "title": "題", "finding": "所見", "query": "select 1", "chart": {"type": "bar", "agg": "sum"}}
        path.write_text(json.dumps({**base, **extra}), encoding="utf-8")
        return str(path)

    def test_card_runs_run_but_does_not_publish_it(self) -> None:
        out = self.dir / "cards" / "c01.json"
        code, _, run = self.run_main("card", self.spec(run="select * from '/secret/a.csv'"), "-o", str(out), stdout='[{"x":"a","y":1}]')
        self.assertEqual(code, 0)
        self.assertIn("/secret/a.csv", run.call_args.args[0][-1])
        self.assertNotIn("secret", out.read_text(encoding="utf-8"))
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["chart"]["rows"], [["a", 1]])

    def test_failures_write_nothing(self) -> None:
        out = self.dir / "c01.json"
        big = json.dumps([{"x": "あ" * 100 + str(i), "y": 1} for i in range(1000)])
        for name, stdout, code, message in [("SQL", "", 1, "壊れた SQL"), ("0 行", "[{]", 0, "0 行"), ("大きすぎ", big, 0, "大きすぎる")]:
            with self.subTest(name):
                result, err, _ = self.run_main("card", self.spec(), "-o", str(out), stdout=stdout, code=code)
                self.assertEqual(result, 1)
                self.assertIn(message, err)
                self.assertFalse(out.exists())

    def test_filters_are_checked(self) -> None:
        path = self.dir / "filters.json"
        ok = [{"key": "kind", "label": "種別", "values": ["a"]}]
        cases: list[tuple[list[dict[str, Any]], str]] = [
            (ok, ""),
            ([{"values": ["a"]}], "形"),
            ([{"key": k, "values": ["a"]} for k in "abcd"], "3 つまで"),
            ([{"key": "x", "values": ["a"]}], "使えない名前"),
            ([{"key": "k", "values": ["a", ""]}], "空でない文字列"),
            ([{"key": "k", "values": [2026]}], "空でない文字列"),
        ]
        for filters, message in cases:
            with self.subTest(message):
                path.write_text(json.dumps({"filters": filters}), encoding="utf-8")
                result, err, _ = self.run_main("card", self.spec(), "--filters", str(path), "-o", str(self.dir / "o.json"), stdout='[{"x":"a","y":1}]')
                self.assertEqual(result, 1 if message else 0)
                self.assertIn(message, err)

    def test_parent(self) -> None:
        for parent, expected in (("c01", 0), ("cards/c01", 1), (1, 1), ("", 1)):
            with self.subTest(parent=parent):
                result, err, _ = self.run_main("card", self.spec(parent=parent), "-o", str(self.dir / "o.json"), stdout='[{"x":"a","y":1}]')
                self.assertEqual(result, expected, err)
                self.assertEqual("parent" in err, bool(expected))

    def test_filters_without_wrapper(self) -> None:
        path = self.dir / "filters.json"
        path.write_text("[]", encoding="utf-8")
        result, err, _ = self.run_main("card", self.spec(), "--filters", str(path), "-o", str(self.dir / "o.json"))
        self.assertEqual(result, 1)
        self.assertIn("形", err)

    def test_required_fields(self) -> None:
        for key in ("order", "question", "title", "finding", "query", "chart"):
            with self.subTest(key):
                result, err, _ = self.run_main("card", self.spec(**{key: ""}), "-o", str(self.dir / "o.json"), stdout='[{"x":"a","y":1}]')
                self.assertEqual(result, 1)
                self.assertIn(key, err)

    def test_summary_shows_the_numbers_on_the_page(self) -> None:
        rows = [["1月", "A社", 3, 2], ["1月", "B社", 5, 2], ["2月", "A社", None, 0]]
        chart: dict[str, Any] = {"type": "line", "agg": "sum", "columns": ["x", "company", "y", "weight"], "rows": rows}
        self.assertEqual(data_talk.summarize(chart), [["1月", 8], ["2月", None]])
        self.assertEqual(data_talk.summarize({**chart, "agg": "avg"}), [["1月", 2], ["2月", None]])

    def test_page(self) -> None:
        out = self.dir / "page.html"
        self.assertEqual(self.run_main("page", "--title", "件数", "--source", "架空", "-o", str(out))[0], 0)
        self.assertIn("<h1>件数</h1>", out.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
