"""schemas/ matches the code, and what a run writes matches schemas/."""

import importlib.util
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from schema_check import check_docs, check_manifest, check_written, load
from test_end_to_end import EndToEndCase

from simplenote_daily_todo.homefolder import DEFAULT_FOLDER
from simplenote_daily_todo.manifest import manifest

ROOT = Path(__file__).resolve().parent.parent
# Whole environment kept: Windows needs SYSTEMROOT to start Python.
ENV = {**os.environ, "PYTHONPATH": str(ROOT / "src")}


def load_generator():
    spec = importlib.util.spec_from_file_location("generate_schemas", ROOT / "tools" / "generate_schemas.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ManifestTest(unittest.TestCase):
    def test_committed_manifest_matches_the_code(self):
        check_manifest(self, manifest())

    def test_committed_schemas_are_up_to_date(self):
        generator = load_generator()
        self.assertEqual([], generator.stale(generator.files()),
                         "stale files in schemas/; run: PYTHONPATH=src python3 tools/generate_schemas.py")

    def test_datasets_json_prints_the_manifest(self):
        result = subprocess.run([sys.executable, "-m", "simplenote_daily_todo", "datasets", "--json"],
                                capture_output=True, text=True, env=ENV, cwd=ROOT)
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual(manifest(), json.loads(result.stdout))


class WrittenFilesTest(EndToEndCase):
    def test_homefolder_output_matches_the_manifest(self):
        code, _ = self.run_cli()
        self.assertEqual(code, 0, self.log)
        written = {(folder, name): body.encode() for (folder, name), body in self.server.docs.items()
                   if (folder, name) != (DEFAULT_FOLDER, "template.txt")}
        self.assertEqual({"archive"}, check_written(self, written, prefix=DEFAULT_FOLDER))

    def test_the_template_it_reads_is_the_manifest_input(self):
        template = next(e for e in load("datasets.json")["datasets"] if e["id"] == "template")
        self.assertIn((DEFAULT_FOLDER + "/" + template["folder"]).rstrip("/"), {f for f, _ in self.server.docs})
        self.assertIn(template["example_filename"], {n for _, n in self.server.docs})

    def test_a_delivered_inbox_task_matches_its_schema(self):
        self.server.inbox = {"cashback.robinhood.0001.json": {"content": {"text": "Claim cashback"}, "final": False}}
        code, _ = self.run_cli()
        self.assertEqual(code, 0, self.log)
        validator = Draft202012Validator(load("inbox.schema.json"), format_checker=FormatChecker())
        for content in ({"text": "Claim cashback"}, self.server.inbox["cashback.robinhood.0001.json"]["content"]):
            self.assertEqual([], list(validator.iter_errors(content)))
        self.assertTrue(list(validator.iter_errors({"text": " "})))


class DocsTest(unittest.TestCase):
    def test_readme_and_llms_txt_follow_the_shared_layout(self):
        check_docs(self)


if __name__ == "__main__":
    unittest.main()
