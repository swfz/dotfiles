"""claude/skills/style-terminal/assets/assemble.py のテスト。

テンプレートと出力は一時ディレクトリに作る。assets/ の実物は読むだけで書き換えない。
実行: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import importlib.util
import io
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "claude/skills/style-terminal/assets/assemble.py"
_spec = importlib.util.spec_from_file_location("style_terminal_assemble", SCRIPT)
assert _spec is not None and _spec.loader is not None
assemble = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(assemble)

BASE = ":root {\n  --fg: #fff;\n}\n\n.kw { color: red; }\n"


class AssembleTextTest(unittest.TestCase):
    def test_indent_follows_marker(self):
        template = "<style>\n    /* @base.css */\n  body { margin: 0; }\n</style>\n"
        out = assemble.assemble(template, BASE)
        self.assertEqual(
            out,
            "<style>\n    :root {\n      --fg: #fff;\n    }\n\n    .kw { color: red; }\n  body { margin: 0; }\n</style>\n",
        )

    def test_no_marker_is_error_with_hint(self):
        with self.assertRaises(assemble.AssembleError) as ctx:
            assemble.assemble("<style>\n  body {}\n</style>\n", BASE)
        self.assertIn("組み立て済み", str(ctx.exception))

    def test_two_markers_is_error(self):
        template = "<style>\n  /* @base.css */\n  /* @base.css */\n</style>\n"
        with self.assertRaises(assemble.AssembleError):
            assemble.assemble(template, BASE)

    def test_document_marker_is_replaced(self):
        template = "<style>\n  /* @base.css */\n  /* @document.css */\n  .x {}\n</style>\n"
        out = assemble.assemble(template, BASE, ".doc {\n  margin: 0;\n}\n")
        self.assertEqual(
            out,
            "<style>\n  :root {\n    --fg: #fff;\n  }\n\n  .kw { color: red; }\n"
            "  .doc {\n    margin: 0;\n  }\n  .x {}\n</style>\n",
        )

    def test_document_marker_without_css_is_error(self):
        template = "<style>\n  /* @base.css */\n  /* @document.css */\n</style>\n"
        with self.assertRaises(assemble.AssembleError):
            assemble.assemble(template, BASE)

    def test_document_marker_before_base_marker_is_error(self):
        template = "<style>\n  /* @document.css */\n  /* @base.css */\n</style>\n"
        with self.assertRaises(assemble.AssembleError) as ctx:
            assemble.assemble(template, BASE, ".doc {}\n")
        self.assertIn("より前", str(ctx.exception))

    def test_two_document_markers_is_error(self):
        template = "<style>\n  /* @base.css */\n  /* @document.css */\n  /* @document.css */\n</style>\n"
        with self.assertRaises(assemble.AssembleError):
            assemble.assemble(template, BASE, ".doc {}\n")


class ExtractDocumentCssTest(unittest.TestCase):
    """report.html に差し込む document.html の CSS の切り出し。"""

    def test_takes_lines_after_marker_and_dedents(self):
        html = "<style>\n  /* head */\n  /* @base.css */\n  .a {\n    b: c;\n  }\n\n  .d {}\n</style>\n<div></div>\n"
        self.assertEqual(assemble.extract_document_css(html), ".a {\n  b: c;\n}\n\n.d {}\n")

    def test_without_marker_is_error(self):
        with self.assertRaises(assemble.AssembleError):
            assemble.extract_document_css("<style>\n  .a {}\n</style>\n")

    def test_without_style_end_is_error(self):
        with self.assertRaises(assemble.AssembleError):
            assemble.extract_document_css("<style>\n  /* @base.css */\n  .a {}\n")

    def test_document_marker_in_source_is_error(self):
        with self.assertRaises(assemble.AssembleError):
            assemble.extract_document_css("<style>\n  /* @base.css */\n  /* @document.css */\n</style>\n")

    def test_two_style_tags_is_error(self):
        html = "<style>\n  /* @base.css */\n  .a {}\n</style>\n<style>\n  .b {}\n</style>\n"
        with self.assertRaises(assemble.AssembleError) as ctx:
            assemble.extract_document_css(html)
        self.assertIn("<style>", str(ctx.exception))

    def test_rule_before_marker_is_error(self):
        # <style> と目印の間に規則があると、差し込みから漏れる
        html = "<style>\n  /* head */\n  .lost { color: red; }\n  /* @base.css */\n  .a {}\n</style>\n"
        with self.assertRaises(assemble.AssembleError) as ctx:
            assemble.extract_document_css(html)
        self.assertIn("コメントと空行以外", str(ctx.exception))

    def test_multiline_comment_before_marker_is_ok(self):
        html = '<style media="all">\n  /* a\n     b */\n\n  /* @base.css */\n  .a {}\n</style>\n'
        self.assertEqual(assemble.extract_document_css(html), ".a {}\n")

    def test_real_document_html_has_css_to_share(self):
        css = assemble.extract_document_css(assemble.DOCUMENT_HTML.read_text(encoding="utf-8"))
        self.assertIn("body:has(.doc--light)", css)
        self.assertIn(".doc--plain", css)
        self.assertNotIn("</style>", css)


class RunTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.template = self.dir / "tpl.html"
        self.template.write_text("<style>\n  /* @base.css */\n</style>\n<p>本文</p>\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def main(self, *args):
        err = io.StringIO()
        with redirect_stderr(err):
            code = assemble.main(list(args))
        return code, err.getvalue()

    def test_writes_output(self):
        out = self.dir / "out.html"
        code, _ = self.main(str(self.template), str(out))
        self.assertEqual(code, 0)
        text = out.read_text(encoding="utf-8")
        self.assertNotIn(assemble.MARKER, text)
        self.assertIn("<p>本文</p>", text)
        self.assertEqual(list(self.dir.glob(".*.tmp")), [])

    def test_reassembling_output_is_error(self):
        out = self.dir / "out.html"
        self.assertEqual(self.main(str(self.template), str(out))[0], 0)
        again = self.dir / "again.html"
        code, err = self.main(str(out), str(again))
        self.assertEqual(code, 1)
        self.assertIn("組み立て済み", err)
        self.assertFalse(again.exists())

    def test_existing_output_is_error_unless_force(self):
        out = self.dir / "out.html"
        out.write_text("old", encoding="utf-8")
        code, err = self.main(str(self.template), str(out))
        self.assertEqual(code, 1)
        self.assertIn("--force", err)
        self.assertEqual(out.read_text(encoding="utf-8"), "old")

        code, _ = self.main(str(self.template), str(out), "--force")
        self.assertEqual(code, 0)
        self.assertIn("<p>本文</p>", out.read_text(encoding="utf-8"))

    def test_output_same_as_input_is_error(self):
        before = self.template.read_text(encoding="utf-8")
        code, err = self.main(str(self.template), str(self.template), "--force")
        self.assertEqual(code, 1)
        self.assertIn("入力と同じ", err)
        self.assertEqual(self.template.read_text(encoding="utf-8"), before)

    def test_failed_assembly_leaves_no_output(self):
        broken = self.dir / "broken.html"
        broken.write_text("<style></style>\n", encoding="utf-8")
        out = self.dir / "out.html"
        self.assertEqual(self.main(str(broken), str(out))[0], 1)
        self.assertFalse(out.exists())

    def test_bare_name_uses_assets(self):
        for name in ("slide.html", "document.html", "report.html"):
            with self.subTest(name=name):
                self.assertEqual(assemble.resolve_template(name), assemble.ASSETS_DIR / name)
                out = self.dir / name
                self.assertEqual(self.main(name, str(out))[0], 0)
                self.assertIn("--accent:  #e23f7a;", out.read_text(encoding="utf-8"))

    def test_report_includes_document_css(self):
        out = self.dir / "weekly.html"
        self.assertEqual(self.main("report.html", str(out))[0], 0)
        text = out.read_text(encoding="utf-8")
        self.assertNotIn(assemble.MARKER, text)
        self.assertNotIn(assemble.DOCUMENT_MARKER, text)
        # document.html の CSS (ライトテーマ・枠なし) がそのまま入っている
        document_css = assemble.extract_document_css(assemble.DOCUMENT_HTML.read_text(encoding="utf-8"))
        self.assertIn("".join("  " + line if line.strip() else line for line in document_css.splitlines(keepends=True)), text)
        self.assertIn('<div class="doc doc--plain">', text)

    def test_report_css_order_is_base_document_report(self):
        out = self.dir / "weekly.html"
        self.assertEqual(self.main("report.html", str(out))[0], 0)
        text = out.read_text(encoding="utf-8")
        base_pos = text.index("--accent:  #e23f7a;")          # base.css の :root
        document_pos = text.index("body:has(.doc--light) {")  # document.html の CSS
        report_pos = text.index("table.tbl {")                # report.html だけの CSS
        self.assertLess(base_pos, document_pos)
        self.assertLess(document_pos, report_pos)

    def test_reassembling_report_output_is_error(self):
        out = self.dir / "weekly.html"
        self.assertEqual(self.main("report.html", str(out))[0], 0)
        code, err = self.main(str(out), str(self.dir / "again.html"))
        self.assertEqual(code, 1)
        self.assertIn("組み立て済み", err)

    def test_path_does_not_fall_back_to_assets(self):
        with self.assertRaises(assemble.AssembleError):
            assemble.resolve_template(str(self.dir / "slide.html"))


class StandaloneTemplateTest(unittest.TestCase):
    """proposal.html は base.css を差し込まず、そのまま書き出す。"""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.proposal = assemble.ASSETS_DIR / "proposal.html"

    def tearDown(self):
        self._tmp.cleanup()

    def main(self, *args):
        err = io.StringIO()
        with redirect_stderr(err):
            code = assemble.main(list(args))
        return code, err.getvalue()

    def test_bare_name_copies_bytes(self):
        out = self.dir / "plan.html"
        code, _ = self.main("proposal.html", str(out))
        self.assertEqual(code, 0)
        self.assertEqual(out.read_bytes(), self.proposal.read_bytes())
        self.assertEqual(list(self.dir.glob(".*.tmp")), [])

    def test_full_path_to_assets_also_copies(self):
        out = self.dir / "plan.html"
        self.assertEqual(self.main(str(self.proposal), str(out))[0], 0)
        self.assertEqual(out.read_bytes(), self.proposal.read_bytes())

    def test_existing_output_is_error_unless_force(self):
        out = self.dir / "plan.html"
        out.write_text("old", encoding="utf-8")
        code, err = self.main("proposal.html", str(out))
        self.assertEqual(code, 1)
        self.assertIn("--force", err)
        self.assertEqual(out.read_text(encoding="utf-8"), "old")

        self.assertEqual(self.main("proposal.html", str(out), "--force")[0], 0)
        self.assertEqual(out.read_bytes(), self.proposal.read_bytes())

    def test_output_same_as_input_is_error(self):
        before = self.proposal.read_bytes()
        code, err = self.main("proposal.html", str(self.proposal), "--force")
        self.assertEqual(code, 1)
        self.assertIn("入力と同じ", err)
        self.assertEqual(self.proposal.read_bytes(), before)

    def test_copied_proposal_outside_assets_is_error(self):
        # 作業ディレクトリのコピーを渡したら、組み立て済みとして従来どおり止める
        out = self.dir / "plan.html"
        self.assertEqual(self.main("proposal.html", str(out))[0], 0)
        work = self.dir / "proposal.html"
        work.write_bytes(out.read_bytes())
        again = self.dir / "again.html"
        code, err = self.main(str(work), str(again))
        self.assertEqual(code, 1)
        self.assertIn("組み立て済み", err)
        self.assertFalse(again.exists())

    def test_standalone_template_with_marker_is_error(self):
        broken = self.dir / "proposal.html"
        broken.write_text("<style>\n  /* @base.css */\n</style>\n", encoding="utf-8")
        with mock.patch.object(assemble, "ASSETS_DIR", self.dir.resolve()):
            with self.assertRaises(assemble.AssembleError) as ctx:
                assemble.build(broken)
        self.assertIn("STANDALONE_TEMPLATES", str(ctx.exception))

    def test_proposal_does_not_use_base_css(self):
        self.assertNotIn(assemble.MARKER, self.proposal.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
