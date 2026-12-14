"""Check the iTerm2 theme intended for Rex has a nonblack background."""

import plistlib
import unittest
from pathlib import Path


THEME = Path(__file__).resolve().parent.parent / "config/rex/iterm-default.itermcolors"


class RexThemeTest(unittest.TestCase):
    def test_background_matches_iterm_default(self) -> None:
        colors = plistlib.loads(THEME.read_bytes())
        background = colors["Background Color"]
        self.assertAlmostEqual(background["Red Component"], 0.04154881462454796)
        self.assertAlmostEqual(background["Green Component"], 0.08175711333751678)
        self.assertAlmostEqual(background["Blue Component"], 0.17397993803024292)

    def test_ansi_palette_is_complete(self) -> None:
        colors = plistlib.loads(THEME.read_bytes())
        for index in range(16):
            with self.subTest(index=index):
                self.assertIn(f"Ansi {index} Color", colors)


if __name__ == "__main__":
    unittest.main()
