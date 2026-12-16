"""drilldown-report / timeseries-report のテンプレートの配色が style-terminal (shell) と揃っているかのテスト。

2 つのテンプレートは Claude がデータを埋めて単一 HTML として出すので、style-terminal の CSS を
共有せずに値を写している。写した値が正本 (style-terminal) とずれたら、このテストが落ちる。

正本の場所:
- ダーク: style-terminal/assets/base.css の `:root` と、document.html の `:root` (--strong / --title-fg / --good / --bad)
- ライト: style-terminal/assets/document.html の `body:has(.doc--light)`
テンプレート側:
- ダーク: 最初の `:root`
- ライト: `:root[data-theme="light"]` と `@media (prefers-color-scheme: light)` の中の `:root:not([data-theme="dark"])`

実行: python3 -m unittest discover -s tests -p 'test_*.py'
"""
import re
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parent.parent / "claude/skills"
BASE_CSS = SKILLS / "style-terminal/assets/base.css"
DOCUMENT_HTML = SKILLS / "style-terminal/assets/document.html"
TEMPLATES = {
    "drilldown-report": SKILLS / "drilldown-report/assets/template.html",
    "timeseries-report": SKILLS / "timeseries-report/assets/template.html",
}

# テンプレートに写す shell のトークン (名前は style-terminal と同じ)
COLOR_TOKENS = [
    "--win",
    "--code-bg",
    "--fg",
    "--muted",
    "--strong",
    "--title-fg",
    "--line",
    "--link",
    "--accent",
    "--num",
    "--good",
    "--bad",
    *[f"--series-{i}" for i in range(1, 7)],
]
FONT_TOKENS = ["--mono", "--sans"]

# テンプレートの役割名 → shell のトークン (値は var() で参照する)
ALIASES = {
    "--bg": "var(--win)",
    "--surface": "var(--win)",
    "--border": "var(--line)",
    "--header-bg": "var(--code-bg)",
    "--danger": "var(--bad)",
    "--warn": "var(--num)",
    "--ok": "var(--good)",
}

LIGHT_SELECTOR = ':root[data-theme="light"]'
LIGHT_MEDIA_SELECTOR = ':root:not([data-theme="dark"])'


def strip_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


def block(css: str, selector: str) -> str:
    """selector の直後の { ... } の中身を返す (入れ子のないルールだけを想定)。見つからなければ失敗させる。"""
    pattern = re.escape(selector) + r"\s*\{([^{}]*)\}"
    matches = re.findall(pattern, css)
    if len(matches) != 1:
        raise AssertionError(f"{selector!r} のブロックが 1 つではない ({len(matches)} 個)")
    return str(matches[0])


def declarations(body: str) -> dict[str, str]:
    props: dict[str, str] = {}
    for name, value in re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", body):
        props[name] = " ".join(value.split()).lower()
    return props


def style_of(html: str) -> str:
    m = re.search(r"<style>(.*?)</style>", html, flags=re.S)
    if not m:
        raise AssertionError("<style> が無い")
    return strip_comments(m.group(1))


def pick(props: dict[str, str], names: list[str], where: str) -> dict[str, str]:
    missing = [n for n in names if n not in props]
    if missing:
        raise AssertionError(f"{where} に {missing} が無い")
    return {n: props[n] for n in names}


class ShellSource:
    """style-terminal (正本) の値。"""

    def __init__(self) -> None:
        base = declarations(block(strip_comments(BASE_CSS.read_text(encoding="utf-8")), ":root"))
        doc_css = style_of(DOCUMENT_HTML.read_text(encoding="utf-8"))
        doc_root = declarations(block(doc_css, ":root"))
        self.dark = pick({**base, **doc_root}, COLOR_TOKENS + FONT_TOKENS, "style-terminal のダーク")
        light = declarations(block(doc_css, "body:has(.doc--light)"))
        self.light = pick(light, COLOR_TOKENS, "style-terminal のライト (body:has(.doc--light))")


SHELL = ShellSource()


class TemplateThemeTest(unittest.TestCase):
    def test_shell_source_is_readable(self) -> None:
        # 正本のセレクタや変数名が変わったら、ここで気づく (空同士の比較で通らないように)
        self.assertEqual(len(SHELL.dark), len(COLOR_TOKENS) + len(FONT_TOKENS))
        self.assertEqual(len(SHELL.light), len(COLOR_TOKENS))
        self.assertNotEqual(SHELL.dark["--win"], SHELL.light["--win"])

    def test_dark_tokens_match_shell(self) -> None:
        for name, path in TEMPLATES.items():
            with self.subTest(template=name):
                css = style_of(path.read_text(encoding="utf-8"))
                root = declarations(block(css, ":root"))
                self.assertEqual(pick(root, COLOR_TOKENS + FONT_TOKENS, f"{name} の :root"), SHELL.dark)

    def test_light_tokens_match_shell(self) -> None:
        for name, path in TEMPLATES.items():
            css = style_of(path.read_text(encoding="utf-8"))
            for selector in (LIGHT_SELECTOR, LIGHT_MEDIA_SELECTOR):
                with self.subTest(template=name, selector=selector):
                    light = declarations(block(css, selector))
                    self.assertEqual(pick(light, COLOR_TOKENS, f"{name} の {selector}"), SHELL.light)

    def test_light_media_block_is_inside_prefers_color_scheme(self) -> None:
        for name, path in TEMPLATES.items():
            with self.subTest(template=name):
                css = style_of(path.read_text(encoding="utf-8"))
                m = re.search(r"@media\s*\(prefers-color-scheme:\s*light\)\s*\{\s*" + re.escape(LIGHT_MEDIA_SELECTOR), css)
                self.assertIsNotNone(m, "PC がライトのときのブロックが @media (prefers-color-scheme: light) の中に無い")

    def test_aliases_refer_to_shell_tokens(self) -> None:
        for name, path in TEMPLATES.items():
            with self.subTest(template=name):
                root = declarations(block(style_of(path.read_text(encoding="utf-8")), ":root"))
                self.assertEqual(pick(root, list(ALIASES), f"{name} の :root"), ALIASES)

    def test_chart_colors_are_not_cycled_or_hardcoded(self) -> None:
        for name, path in TEMPLATES.items():
            with self.subTest(template=name):
                html = path.read_text(encoding="utf-8")
                script = html[html.index("</style>"):]
                self.assertNotIn("palette", script)
                self.assertNotRegex(script, r"#[0-9a-fA-F]{6}\b|rgba?\(", "グラフの色は CSS 変数から読む")
                self.assertIn("--series-${i}", script)

    def test_theme_storage_keys_are_per_skill(self) -> None:
        for name, path in TEMPLATES.items():
            with self.subTest(template=name):
                html = path.read_text(encoding="utf-8")
                key = f"{name}-theme"
                # <head> で描画前に当てる分と、ボタンで保存する分の両方が同じキーを使う
                self.assertIn(f"localStorage.getItem('{key}')", html)
                self.assertIn(f"const THEME_KEY = '{key}';", html)


if __name__ == "__main__":
    unittest.main()
