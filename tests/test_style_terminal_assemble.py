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
        for name in ("slide.html", "document.html"):
            with self.subTest(name=name):
                self.assertEqual(assemble.resolve_template(name), assemble.ASSETS_DIR / name)
                out = self.dir / name
                self.assertEqual(self.main(name, str(out))[0], 0)
                self.assertIn("--accent:  #e23f7a;", out.read_text(encoding="utf-8"))

    def test_path_does_not_fall_back_to_assets(self):
        with self.assertRaises(assemble.AssembleError):
            assemble.resolve_template(str(self.dir / "slide.html"))


if __name__ == "__main__":
    unittest.main()
