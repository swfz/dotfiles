"""drilldown-report / timeseries-report が外部からスクリプトを読み込まないことを検査する

Chart.js は CDN から読まず、各スキルの assets/vendor/chart.umd.js を出力時に
テンプレートの {{CHARTJS}} へ埋め込む。CDN の配信元が改ざんされたときにその
コードがレポート内で動くのを避けるため
"""

import re
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parent.parent / "claude/skills"
NAMES = ["drilldown-report", "timeseries-report"]


def template(name: str) -> str:
    return (SKILLS / name / "assets/template.html").read_text(encoding="utf-8")


def vendor(name: str) -> bytes:
    return (SKILLS / name / "assets/vendor/chart.umd.js").read_bytes()


class TestReportSkillVendor(unittest.TestCase):
    def test_template_loads_nothing_external(self):
        for name in NAMES:
            with self.subTest(name=name):
                html = template(name)
                self.assertIsNone(re.search(r"<script[^>]*\bsrc\s*=", html, re.I))
                self.assertIsNone(re.search(r"<link[^>]*\bhref\s*=\s*[\"']?(https?:)?//", html, re.I))

    def test_template_has_one_chartjs_placeholder(self):
        for name in NAMES:
            with self.subTest(name=name):
                self.assertEqual(template(name).count("{{CHARTJS}}"), 1)

    def test_vendor_files_are_identical(self):
        # 片方だけ Chart.js を上げる事故を防ぐ
        self.assertEqual(vendor(NAMES[0]), vendor(NAMES[1]))

    def test_vendor_is_safe_to_embed(self):
        for name in NAMES:
            with self.subTest(name=name):
                js = vendor(name).decode("utf-8")
                # </script があると埋め込んだ <script> がそこで閉じる
                self.assertNotIn("</script", js.lower())
                # {{ があると後続のプレースホルダ置換に巻き込まれる
                self.assertNotIn("{{", js)


if __name__ == "__main__":
    unittest.main()
