"""One-off tasks that other tools drop into `<folder>/inbox`, one JSON document per task.

A provisional document is waiting for a list; it is made final once its task is on one. From then
on the task lives in the note, and carries over until it is checked like any other one-off task.
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any

from .template import text_key

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Item:
    filename: str
    revision: str
    text: str


@dataclass
class Inbox:
    pending: list[Item] = field(default_factory=list)
    invalid: int = 0

    def new_tasks(self, listed: Collection[str]) -> list[str]:
        """Waiting texts, without repeats and without those whose key is in `listed`."""
        seen = set(listed)
        out: list[str] = []
        for item in self.pending:
            key = text_key(item.text)
            assert key, "parse() lets no blank text through"
            if key not in seen:
                seen.add(key)
                out.append(item.text)
        return out


def parse(documents: list[dict[str, Any]]) -> Inbox:
    """The waiting tasks among Homefolder's read_documents entries. A document that isn't a task is
    counted and skipped: one bad writer must not stop the daily list. File names and text are never logged."""
    inbox = Inbox()
    delivered = 0
    for number, doc in enumerate(documents, 1):
        assert isinstance(doc.get("filename"), str), "read_documents returns a filename per document"
        if doc.get("final"):
            delivered += 1
            continue
        try:
            inbox.pending.append(_item(doc))
        except ValueError as e:
            log.warning("Inbox document %d of %d skipped: %s", number, len(documents), e)
            inbox.invalid += 1
    log.debug("Inbox: %d document(s), %d waiting, %d delivered earlier, %d invalid",
              len(documents), len(inbox.pending), delivered, inbox.invalid)
    assert len(inbox.pending) + delivered + inbox.invalid == len(documents), "every inbox document is accounted for"
    return inbox


def _item(doc: dict[str, Any]) -> Item:
    content = doc.get("content")
    if not isinstance(content, dict):
        raise ValueError("not a JSON object")
    raw = content.get("text")
    # One line, because a line break would end the task in the note.
    text = " ".join(raw.split()) if isinstance(raw, str) else ""
    if not text:
        raise ValueError('"text" must be a non-empty string')
    revision = doc.get("revision")
    assert isinstance(revision, str) and revision, "read_documents returns a revision with include_metadata"
    return Item(doc["filename"], revision, text)
