"""style-terminal の図の部品 (データフロー図・タイムライン) とサイド目次の写しが揃っているかのテスト。

proposal.html は base.css を使わないので、図の CSS を写して持つ。
矢印を描くスクリプトは document.html / slide.html / proposal.html が、
サイド目次を作るスクリプトは document.html / report.html が同じものを持つ。
片方だけ直すとずれるので、一致しなければ落とす。
実行: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import textwrap
import unittest
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "claude/skills/style-terminal/assets"
CSS_START = "/* ===== 図の部品 (データフロー図・タイムライン)"
CSS_END = "/* ===== 図の部品 ここまで ===== */"
JS_START = "// ===== データフロー図 (document / slide / proposal で同じ写し) ====="
JS_END = "// ===== データフロー図 ここまで ====="
SIDE_START = "// ===== サイド目次 (document / report で同じ写し) ====="
SIDE_END = "// ===== サイド目次 ここまで ====="


def block(name: str, start: str, end: str) -> str:
    """start の行から end の行までを、字下げを外して返す。"""
    lines = (ASSETS / name).read_text(encoding="utf-8").splitlines()
    starts = [i for i, line in enumerate(lines) if line.strip().startswith(start)]
    ends = [i for i, line in enumerate(lines) if line.strip() == end]
    if len(starts) != 1 or len(ends) != 1 or ends[0] <= starts[0]:
        raise AssertionError(f"{name}: 「{start}」から「{end}」までの組がちょうど 1 つない")
    return textwrap.dedent("\n".join(lines[starts[0]:ends[0] + 1]))


class FigureCopiesTest(unittest.TestCase):
    def test_css_is_same_in_base_and_proposal(self):
        self.assertEqual(block("base.css", CSS_START, CSS_END), block("proposal.html", CSS_START, CSS_END))

    def test_script_is_same_in_all_templates(self):
        expected = block("document.html", JS_START, JS_END)
        for name in ("slide.html", "proposal.html"):
            with self.subTest(name=name):
                self.assertEqual(expected, block(name, JS_START, JS_END))

    def test_side_toc_script_is_same_in_document_and_report(self):
        self.assertEqual(block("document.html", SIDE_START, SIDE_END), block("report.html", SIDE_START, SIDE_END))


if __name__ == "__main__":
    unittest.main()
