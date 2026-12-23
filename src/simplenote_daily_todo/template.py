"""The to-do template: `//` comments carry tags, lines are kept or dropped for a day,
yesterday's unchecked tasks from the phone are carried over, and inbox tasks are added.
"""

from __future__ import annotations

import difflib
import logging
import re
from collections.abc import Callable, Collection
from dataclasses import dataclass

from .tags import TAGS, Context

log = logging.getLogger(__name__)

TASK = re.compile(r"^\s*(?:[-+*]|\d+[.)])\s+\[([ xX])\](.*)$")
WORD = re.compile(r"[\w-]+")
HEADING = re.compile(r"^(#{1,6})(?:\s|$)")
# Not `#`, which starts a Markdown heading in the note.
COMMENT = "//"
# Above the tasks that don't come from the template.
ONE_OFF_HEADING = "## One-off"


@dataclass(frozen=True)
class Line:
    text: str
    # Nesting: headings -6 (#) to -1 (######) so they enclose everything up to the next
    # heading of the same or higher level, other lines their indentation, blank lines None.
    depth: int | None
    tags: frozenset[str]


@dataclass
class Template:
    lines: list[Line]

    def uses(self, tag: str) -> bool:
        return any(tag in line.tags for line in self.lines)

    def task_keys(self) -> set[str]:
        return {key for line in self.lines if (key := task_key(line.text))}


@dataclass
class Note:
    content: str
    kept: int
    dropped: int
    carried: int
    added: int = 0


def parse(text: str) -> Template:
    lines: list[Line] = []
    pending: set[str] = set()
    pending_line = 0
    for number, raw in enumerate(text.splitlines(), 1):
        stripped = raw.lstrip()
        if stripped.startswith(COMMENT):
            found = _tags_in(stripped, number)
            if found and not pending:
                pending_line = number
            pending |= found
            continue
        if not stripped:
            _warn_dangling(pending, pending_line, "a blank line follows")
            pending = set()
            lines.append(Line("", None, frozenset()))
            continue
        heading = HEADING.match(raw)
        depth = len(heading.group(1)) - 7 if heading else _indent(raw)
        lines.append(Line(raw, depth, frozenset(pending)))
        pending = set()
    _warn_dangling(pending, pending_line, "the template ends")
    return Template(lines)


def render(template: Template, ctx: Context) -> tuple[list[str], int]:
    """The template's lines for ctx.day, and how many were dropped.

    A dropped heading takes its section along, and any other dropped line takes
    the more-indented lines below it. Blank lines never end either, and are kept
    only when the line after them is, so a dropped group leaves no gap.
    """
    decided: dict[str, bool] = {}

    def applies(tag: str) -> bool:
        if tag not in decided:
            decided[tag] = TAGS[tag].applies(ctx)
        return decided[tag]

    out: list[str] = []
    dropped = 0
    parents: list[tuple[int, bool]] = []
    blanks = 0
    for line in template.lines:
        if line.depth is None:
            blanks += 1
            continue
        while parents and parents[-1][0] >= line.depth:
            parents.pop()
        # Registry order, so cheap tags short-circuit before market-open calls the API.
        keep = (not parents or parents[-1][1]) and all(applies(tag) for tag in TAGS if tag in line.tags)
        parents.append((line.depth, keep))
        if keep:
            out.extend([""] * blanks)
            out.append(line.text)
        else:
            dropped += 1
        blanks = 0
    return out, dropped


def carry_over(previous: str, template: Template) -> list[list[str]]:
    """Unchecked tasks in the previous note that the template doesn't have, each
    with its more-indented lines, dedented to the top level."""
    known = template.task_keys()
    lines = previous.splitlines()
    blocks: list[list[str]] = []
    i = 0
    while i < len(lines):
        match = TASK.match(lines[i])
        key = task_key(lines[i])
        if not match or match.group(1) != " " or not key or key in known:
            i += 1
            continue
        indent = len(lines[i]) - len(lines[i].lstrip())
        end = i + 1
        while end < len(lines) and lines[end].strip() and _indent(lines[end]) > _indent(lines[i]):
            end += 1
        blocks.append([line[indent:] for line in lines[i:end]])
        i = end
    return blocks


def build_note(template: Template, previous: str, ctx: Context,
               new_tasks: Callable[[Collection[str]], list[str]] = lambda listed: []) -> Note:
    """`new_tasks` gets the keys already on the list and returns the texts to add to it."""
    lines, dropped = render(template, ctx)
    kept = sum(1 for line in lines if line)
    blocks = carry_over(previous, template)
    carried = [line for block in blocks for line in block]
    listed = {key for key in map(task_key, lines + carried) if key}
    added = [f"- [ ] {text}" for text in new_tasks(listed)]
    assert all(TASK.match(line) for line in added), "every added line is a task"
    if carried or added:
        lines += ["", ONE_OFF_HEADING, *carried, *added]
    lines = _tidy(lines)
    content = "\n".join(lines) + "\n" if lines else ""
    return Note(content, kept=kept, dropped=dropped, carried=len(blocks), added=len(added))


def task_key(line: str) -> str | None:
    match = TASK.match(line)
    return text_key(match.group(2)) if match else None


def text_key(text: str) -> str | None:
    return " ".join(text.split()).casefold() or None


def _indent(line: str) -> int:
    expanded = line.expandtabs(4)
    return len(expanded) - len(expanded.lstrip())


def _tidy(lines: list[str]) -> list[str]:
    """No leading, trailing or repeated blank lines, which dropped groups would otherwise leave."""
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    while out and not out[-1]:
        out.pop()
    return out


def _tags_in(comment: str, number: int) -> set[str]:
    words = {word.lower() for word in WORD.findall(comment)}
    for word in sorted(words - TAGS.keys()):
        # Comments are free text, so unknown words are fine; a near miss is most likely a typo
        # that would otherwise silently put the line on every day's list.
        close = difflib.get_close_matches(word, TAGS, n=1, cutoff=0.8)
        if close:
            log.warning("Template line %d: '%s' is not a tag; did you mean %s?", number, word, close[0])
    return words & TAGS.keys()


def _warn_dangling(tags: set[str], line: int, why: str) -> None:
    if tags:
        log.warning("Template line %d: %s apply to no line, because %s", line, ", ".join(sorted(tags)), why)
