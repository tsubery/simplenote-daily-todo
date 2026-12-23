"""The manifest: every file simplenote-daily-todo reads or writes in Homefolder, for readers that don't run code.

`schemas/datasets.json` is this manifest as committed JSON, written by tools/generate_schemas.py;
tests fail when they differ. `simplenote-daily-todo datasets --json` prints it. The manifest format
is described by schemas/manifest.schema.json, which is the same in every exporter.

The note and template are plain text (Markdown), so they have no JSON Schema; their format is the
template rules in the README and llms.txt.
"""

from __future__ import annotations

import re
from typing import Any

from .homefolder import DEFAULT_FOLDER, TEMPLATE_FILENAME, archive_folder, inbox_folder

MANIFEST_VERSION = 1
SOURCE = "simplenote"
SNAPSHOT_PREFIX = f"{SOURCE}."
ARCHIVE_FOLDER = archive_folder(DEFAULT_FOLDER)[len(DEFAULT_FOLDER) + 1:]
assert ARCHIVE_FOLDER == "archive", ARCHIVE_FOLDER
INBOX_FOLDER = inbox_folder(DEFAULT_FOLDER)[len(DEFAULT_FOLDER) + 1:]
assert INBOX_FOLDER == "inbox", INBOX_FOLDER
INBOX_SCHEMA = "inbox.schema.json"
SNAPSHOT_REGEX = rf"^{re.escape(SOURCE)}\.\d{{4}}-\d{{2}}-\d{{2}}\.txt$"

FINAL_ON_WRITE = "on_write"
FINAL_ON_DELIVERY = "on_delivery"
FINAL_NEVER = "never"


def snapshot_filename(day: str) -> str:
    name = f"{SNAPSHOT_PREFIX}{day}.txt"
    assert re.fullmatch(SNAPSHOT_REGEX, name), f"bad snapshot name {name!r}"
    return name


def manifest() -> dict[str, Any]:
    entries = [
        {
            "id": "archive", "selection": "archive", "folder": ARCHIVE_FOLDER, "direction": "output",
            "kind": "daily",
            "description": "The to-do note as it stood at the end of a day, exactly as Simplenote holds it "
                           "(Markdown, `- [x]` for checked tasks). Created once per day and never replaced.",
            "media_type": "text/plain", "filename_pattern": "{source}.{date:YYYY-MM-DD}.txt",
            "filename_regex": SNAPSHOT_REGEX, "example_filename": snapshot_filename("2026-12-15"),
            "final": FINAL_ON_WRITE, "schema": None,
        },
        {
            "id": "template", "selection": "template", "folder": "", "direction": "input", "kind": "config",
            "description": "The Markdown template the note is rebuilt from every day. `//` comment lines carry "
                           "tags that decide which lines apply to a day; see the README's template rules.",
            "media_type": "text/plain", "filename_pattern": TEMPLATE_FILENAME,
            "filename_regex": rf"^{re.escape(TEMPLATE_FILENAME)}$", "example_filename": TEMPLATE_FILENAME,
            "final": FINAL_NEVER, "schema": None,
        },
        {
            "id": "inbox", "selection": "inbox", "folder": INBOX_FOLDER, "direction": "input", "kind": "entity",
            "description": "One-off tasks written by other tools, one per file. Each is put on the next list "
                           "and then made final. Any .json name works; a stable "
                           "<source>.<id>.json makes a writer's retries harmless.",
            "media_type": "application/json", "filename_pattern": "{source}.{id}.json",
            "filename_regex": r"^[^/]+\.json$", "example_filename": "cashback.robinhood.0001.json",
            "final": FINAL_ON_DELIVERY, "schema": INBOX_SCHEMA,
        },
    ]
    for e in entries:
        assert re.fullmatch(e["filename_regex"], e["example_filename"]), e["id"]
    return {
        "manifest_version": MANIFEST_VERSION,
        "exporter": "simplenote-daily-todo",
        "source": SOURCE,
        "description": "Archives a Simplenote to-do note in Homefolder once a day and rebuilds it from a template "
                       "kept next to the archive. Writes only to Homefolder.",
        "homefolder": {"default_prefix": DEFAULT_FOLDER, "folder_template": "{prefix}/{folder}"},
        "local": None,
        "final_values": {
            FINAL_NEVER: "provisional; the owner edits it",
            FINAL_ON_DELIVERY: "provisional until the task is on a list, then final (immutable)",
            FINAL_ON_WRITE: "created final (immutable); a rerun keeps the first version",
        },
        "datasets": entries,
    }


def inbox_schema() -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": "Inbox task",
        "description": "A one-off task for the next to-do list.",
        "type": "object",
        "required": ["text"],
        "properties": {
            "text": {"type": "string", "pattern": r"\S",
                     "description": "The task, without a checkbox. Shown on one line."},
        },
    }


def schema_files() -> dict[str, Any]:
    """Every generated file under schemas/, by name (manifest.schema.json is shared and hand-written)."""
    return {"datasets.json": manifest(), INBOX_SCHEMA: inbox_schema()}
