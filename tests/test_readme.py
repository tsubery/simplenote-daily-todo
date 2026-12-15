import unittest
from pathlib import Path

from simplenote_daily_todo.homefolder import DEFAULT_BASE_ORIGIN, DEFAULT_FOLDER, setup_link
from simplenote_daily_todo.tags import TAGS

README = (Path(__file__).parent.parent / "README.md").read_text(encoding="utf-8")


class ReadmeTest(unittest.TestCase):
    def test_setup_link_matches_the_code(self):
        self.assertIn(setup_link(DEFAULT_BASE_ORIGIN, DEFAULT_FOLDER), README)

    def test_every_tag_is_documented(self):
        for name in TAGS:
            self.assertIn(f"`{name}`", README)


if __name__ == "__main__":
    unittest.main()
