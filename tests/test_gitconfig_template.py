"""Check the deployed ~/.gitconfig template keeps TLS certificate verification on."""

import configparser
import unittest
from pathlib import Path


TEMPLATE = (
    Path(__file__).resolve().parent.parent / "ansible/roles/deploy/templates/config.j2"
)


def load_template() -> configparser.ConfigParser:
    # git config の section/key は大文字小文字を区別しないので小文字にそろえて読む
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    parser.optionxform = str.lower  # type: ignore[assignment,method-assign]
    text = "\n".join(line.strip() for line in TEMPLATE.read_text().splitlines())
    parser.read_string(text)
    return parser


class GitconfigTemplateTest(unittest.TestCase):
    def test_ssl_verify_is_not_disabled(self) -> None:
        parser = load_template()
        for section in parser.sections():
            if not section.lower().startswith("http"):
                continue
            with self.subTest(section=section):
                value = parser.get(section, "sslverify", fallback="true")
                self.assertNotIn(value.strip().lower(), {"false", "no", "off", "0"})

    def test_template_is_parsable(self) -> None:
        self.assertIn("core", [s.lower() for s in load_template().sections()])


if __name__ == "__main__":
    unittest.main()
