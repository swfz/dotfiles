"""style-terminal のライトの配色が、複数ある写しの間で揃っているかと、埋め込むフォントの選び方のテスト。

実行: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import importlib.util
import re
import unittest
from pathlib import Path

ASSETS = Path(__file__).resolve().parent.parent / "claude/skills/style-terminal/assets"


def load_embed_fonts():
    spec = importlib.util.spec_from_file_location("embed_fonts", ASSETS / "embed_fonts.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def declarations(css: str, selector: str) -> dict[str, str]:
    m = re.search(re.escape(selector) + r"\s*\{([^{}]*)\}", css)
    if m is None:
        raise AssertionError(f"{selector!r} のブロックが無い")
    return {k: " ".join(v.split()) for k, v in re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", m.group(1))}


def css_of(name: str) -> str:
    return re.sub(r"/\*.*?\*/", "", (ASSETS / name).read_text(encoding="utf-8"), flags=re.S)


class ThemeBlocksTest(unittest.TestCase):
    def test_document_light_blocks_match(self) -> None:
        css = css_of("document.html")
        fixed = declarations(css, "body:has(.doc--light)")
        self.assertIn("--card", fixed)
        self.assertEqual(fixed, declarations(css, "body:has(.doc:not(.doc--dark))"))

    def test_document_print_block_matches_light_except_surfaces(self) -> None:
        css = css_of("document.html")
        surfaces = {"--win", "--card", "--code-bg", "--term-bg"}   # 紙では白い地にする
        light = declarations(css, "body:has(.doc--light)")
        printed = declarations(css, "body:has(.doc.doc)")
        self.assertEqual(set(light), set(printed))
        self.assertEqual({k: v for k, v in light.items() if k not in surfaces}, {k: v for k, v in printed.items() if k not in surfaces})

    def test_proposal_dark_blocks_match(self) -> None:
        css = css_of("proposal.html")
        fixed = declarations(css, ':root[data-theme="dark"]')
        self.assertIn("--rule", fixed)
        self.assertEqual(fixed, declarations(css, ':root:not([data-theme="light"])'))

    def test_proposal_print_block_matches_light_except_surfaces(self) -> None:
        css = css_of("proposal.html")
        light = declarations(css, ":root")
        dark = declarations(css, ':root[data-theme="dark"]')
        printed = declarations(css, ':root, :root:not([data-theme="light"]), :root[data-theme="dark"]')
        surfaces = {"--sheet", "--card", "--code-bg"}   # 紙では白い地にする
        self.assertEqual(set(printed), set(dark))
        self.assertEqual({k: light[k].lower() for k in printed if k not in surfaces}, {k: v.lower() for k, v in printed.items() if k not in surfaces})

    def test_proposal_uses_only_defined_colors(self) -> None:
        css = css_of("proposal.html")
        used = set(re.findall(r"var\((--[\w-]+)\)", css))   # 既定値つきの var() は対象外
        # CSS での定義に加えて、JS の setProperty('--x', …) で入れる変数も定義済みとみなす
        defined = set(re.findall(r"(--[\w-]+)\s*:", css)) | set(re.findall(r"setProperty\('(--[\w-]+)'", css))
        self.assertEqual(used - defined, set())


class FontsUsedTest(unittest.TestCase):
    def test_picks_fonts_referenced_by_each_template(self) -> None:
        embed = load_embed_fonts()
        doc = {f[0] for f in embed.fonts_used((ASSETS / "document.html").read_text(encoding="utf-8"))}
        self.assertEqual(doc, {"JetBrains Mono Embedded"})
        proposal = embed.fonts_used((ASSETS / "proposal.html").read_text(encoding="utf-8"))
        self.assertEqual(proposal, embed.FONTS)


if __name__ == "__main__":
    unittest.main()
