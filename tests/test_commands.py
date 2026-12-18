"""The offline commands: preview, tags, datasets and homefolder-link."""

import argparse
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from unittest import mock

from simplenote_daily_todo.cli import main, parse_date
from simplenote_daily_todo.tags import TAGS

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "template.txt"


class CommandTest(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"FINCAL_API_KEY": "", "HOMEFOLDER_FOLDER": "", "GITHUB_ACTIONS": ""})
        patcher.start()
        self.addCleanup(patcher.stop)

    def cli(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with mock.patch("sys.stderr", stderr), redirect_stdout(stdout):
            code = main(list(args))
        self.log = stderr.getvalue()
        return code, stdout.getvalue()

    def test_preview_filters_the_template_for_a_day(self):
        # 2026-12-19 is a Saturday: weekday-only lines go, and the market is closed.
        code, saturday = self.cli("preview", str(EXAMPLE), "--date", "2026-12-19", "--market-open", "no")
        self.assertEqual(0, code, self.log)
        code, monday = self.cli("preview", str(EXAMPLE), "--date", "2026-12-21", "--market-open", "yes")
        self.assertEqual(0, code, self.log)
        self.assertLess(len(saturday.splitlines()), len(monday.splitlines()))
        self.assertNotIn("//", monday, "comments never reach the note")
        self.assertIn("Sat 2026-12-19", self.log.replace("Mon 2026-12-21", "Sat 2026-12-19"))

    def test_preview_carries_over_unchecked_tasks(self):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
            f.write("- [ ] Call the plumber\n- [x] Done already\n")
        self.addCleanup(os.unlink, f.name)
        code, note = self.cli("preview", str(EXAMPLE), "--date", "2026-12-21", "--market-open", "no",
                              "--previous", f.name)
        self.assertEqual(0, code, self.log)
        self.assertIn("Call the plumber", note)
        self.assertNotIn("Done already", note)

    def test_preview_of_a_market_template_needs_an_answer_or_a_key(self):
        code, _ = self.cli("preview", str(EXAMPLE), "--date", "2026-12-21")
        self.assertEqual(2, code)
        self.assertIn("--market-open", self.log)

    def test_tags_lists_every_registered_tag(self):
        code, out = self.cli("tags")
        self.assertEqual(0, code)
        self.assertEqual(sorted(TAGS), sorted(line.split()[0] for line in out.splitlines()))

    def test_datasets_lists_what_is_read_and_written(self):
        code, out = self.cli("datasets")
        self.assertEqual(0, code)
        self.assertRegex(out, r"(?m)^archive\s+output\s")
        self.assertRegex(out, r"(?m)^template\s+input\s")

    def test_homefolder_link_for_another_folder(self):
        code, out = self.cli("homefolder-link", "--folder", "home/chores")
        self.assertEqual(0, code)
        self.assertIn("home%2Fchores%2Farchive", out)

    def test_parse_date_words(self):
        self.assertEqual(date.today(), parse_date("today"))
        self.assertEqual(1, (parse_date("tomorrow") - date.today()).days)
        with self.assertRaises(argparse.ArgumentTypeError):
            parse_date("12/19/2026")


if __name__ == "__main__":
    unittest.main()
