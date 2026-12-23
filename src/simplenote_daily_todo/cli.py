"""simplenote-daily-todo: archive yesterday's Simplenote to-do list in Homefolder and
rebuild the note from a template for the coming day.

  run              snapshot the note, then rebuild it (the nightly job)
  preview FILE     show what a local template gives for a date, without touching anything
  homefolder-link  the link that creates the Homefolder folders and token run needs
  tags             list the tags a template may use
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import urllib.error
import zoneinfo
from datetime import date, datetime, timedelta
from pathlib import Path

from . import __version__, inbox
from .fincal import DEFAULT_BASE_URL as FINCAL_BASE_URL
from .fincal import MarketCalendar
from .homefolder import (
    DEFAULT_BASE_ORIGIN,
    DEFAULT_FOLDER,
    TEMPLATE_FILENAME,
    AccessError,
    Homefolder,
    HomefolderError,
    archive_folder,
    inbox_folder,
    setup_link,
)
from .http import HttpError
from .manifest import manifest, snapshot_filename
from .simplenote import DEFAULT_BASE_URL as SIMPLENOTE_BASE_URL
from .simplenote import Simplenote, SimplenoteError
from .tags import TAGS, Context
from .template import build_note, parse

log = logging.getLogger("simplenote_daily_todo")

DEFAULT_TAG = "daily-todo"


class Stop(Exception):
    """Ends the run with exit code 2 and this message."""


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    configure_logging(args.debug)
    log.debug("simplenote-daily-todo %s on Python %s", __version__, sys.version.split()[0])
    commands = {"run": run, "preview": preview, "homefolder-link": print_link, "tags": print_tags,
                "datasets": print_datasets}
    try:
        return commands[args.command](args)
    except (Stop, HomefolderError, SimplenoteError) as e:
        log.error("%s", e)
    except (HttpError, urllib.error.URLError, OSError) as e:
        log.error("Stopped: %s", e)
    return 2


def run(args: argparse.Namespace) -> int:
    check_timezone()
    day = args.day or day_ended(datetime.now())
    target = day + timedelta(days=1)
    link = setup_link(args.homefolder_base_origin, args.folder)
    simplenote_token = _env("SIMPLENOTE_TOKEN")
    homefolder_token = _env("HOMEFOLDER_TOKEN")
    if not simplenote_token:
        raise Stop("Set SIMPLENOTE_TOKEN; `npx -y @automattic/simplenote-mcp setup` creates one.")
    if not args.homefolder_origin or not homefolder_token:
        raise Stop(f"Set HOMEFOLDER_ORIGIN (e.g. https://you.homefolder.ai) and HOMEFOLDER_TOKEN. "
                   f"Approve a token at\n  {link}")

    homefolder = Homefolder(args.homefolder_origin, homefolder_token, link)
    text = homefolder.read_text(args.folder, TEMPLATE_FILENAME)
    if text is None or not text.strip():
        raise Stop(f"No template at {args.folder}/{TEMPLATE_FILENAME} in Homefolder; nothing changed.")
    template = parse(text)
    market = MarketOpen(_calendar(args))
    if template.uses("market-open") and market.calendar is None:
        raise Stop("The template uses market-open: set FINCAL_API_KEY (https://fincalapi.com); nothing changed.")

    # A problem with the inbox never costs the day's list: it is reported and fails the run at the end.
    problems: list[str] = []
    try:
        tasks = inbox.parse(homefolder.read_all(inbox_folder(args.folder)))
        if tasks.invalid:
            problems.append(f"{tasks.invalid} inbox document(s) aren't valid tasks and were skipped")
    except AccessError as e:
        tasks = inbox.Inbox()
        problems.append(f"The inbox was skipped. {e}")

    simplenote = Simplenote(simplenote_token, args.simplenote_base_url)
    ids = simplenote.tagged(args.tag)
    if len(ids) != 1:
        raise Stop(f"Expected exactly one note tagged '{args.tag}' outside the trash, found {len(ids)}; "
                   f"nothing changed.")
    record = simplenote.get(ids[0])
    previous = record.get("content", "")
    note = build_note(template, previous, Context(target, market), tasks.new_tasks)
    if not note.content.strip():
        raise Stop(f"The template leaves nothing for {target}; refusing to empty the note.")
    # Counts only: CI logs are public in a public repository, so task text never goes to the log.
    log.info("List for %s %s: %d line(s) from the template, %d left out, %d unchecked task(s) carried over, "
             "%d added from the inbox",
             target.strftime("%a"), target, note.kept, note.dropped, note.carried, note.added)
    if args.print:
        sys.stdout.write(note.content)
    if args.dry_run:
        log.info("Dry run: nothing written")
        return finish(market, problems)

    snapshot = snapshot_filename(day.isoformat())
    if previous.strip():
        status = homefolder.create_final(archive_folder(args.folder), snapshot, previous)
        log.info("Snapshot %s: %s", snapshot, "already archived, kept" if status == "exists" else status)
    else:
        log.info("The note is empty; no snapshot")
    if note.content == previous:
        log.info("Note unchanged")
    else:
        simplenote.set_content(ids[0], record, note.content)
        log.info("Note updated")
    # After the note: a crash in between adds a task again rather than losing it.
    failed = 0
    for item in tasks.pending:
        try:
            homefolder.finalize(inbox_folder(args.folder), item.filename, item.revision)
        except (HomefolderError, HttpError, urllib.error.URLError, OSError) as e:
            # The type only: an error's text can hold the file name, which may describe the task.
            log.debug("Marking an inbox task delivered failed: %s", type(e).__name__)
            failed += 1
    if tasks.pending:
        log.info("Inbox: %d of %d task(s) marked delivered", len(tasks.pending) - failed, len(tasks.pending))
    if failed:
        problems.append(f"{failed} inbox task(s) are on the list but couldn't be marked delivered, "
                        f"so the next run adds them again unless they are still unchecked")
    return finish(market, problems)


def finish(market: MarketOpen, problems: list[str]) -> int:
    if market.failed:
        problems = [*problems, "market-open items were kept because the market calendar couldn't be reached"]
    for problem in problems:
        log.error("%s", problem)
    return 1 if problems else 0


def preview(args: argparse.Namespace) -> int:
    template = parse(args.template.read_text(encoding="utf-8"))
    previous = args.previous.read_text(encoding="utf-8") if args.previous else ""
    if args.market_open is not None:
        market = MarketOpen(None, fixed=args.market_open == "yes")
    else:
        market = MarketOpen(_calendar(args))
        if template.uses("market-open") and market.calendar is None:
            raise Stop("The template uses market-open: pass --market-open yes|no or set FINCAL_API_KEY.")
    note = build_note(template, previous, Context(args.date, market))
    sys.stdout.write(note.content)
    log.info("%s %s: %d line(s) from the template, %d left out, %d unchecked task(s) carried over",
             args.date.strftime("%a"), args.date, note.kept, note.dropped, note.carried)
    return 1 if market.failed else 0


def print_datasets(args: argparse.Namespace) -> int:
    m = manifest()
    if args.json:
        print(json.dumps(m, indent=2, ensure_ascii=False))
        return 0
    width = max(len(e["id"]) for e in m["datasets"])
    for e in m["datasets"]:
        print(f"{e['id']:<{width}}  {e['direction']:<6}  {e['description']}")
    return 0


def print_link(args: argparse.Namespace) -> int:
    print(setup_link(args.homefolder_base_origin, args.folder))
    return 0


def print_tags(args: argparse.Namespace) -> int:
    width = max(map(len, TAGS))
    for name, tag in TAGS.items():
        print(f"{name:<{width}}  {tag.description}")
    return 0


class MarketOpen:
    """Context.market_open that keeps market-open items when the calendar can't answer:
    an extra item on a holiday is better than a note left un-reset."""

    def __init__(self, calendar: MarketCalendar | None, fixed: bool | None = None):
        self.calendar = calendar
        self.fixed = fixed
        self.failed = False

    def __call__(self, day: date) -> bool:
        if self.fixed is not None:
            return self.fixed
        if self.calendar is None:
            raise Stop("market-open needs FINCAL_API_KEY")
        try:
            return self.calendar.is_open(day)
        except (HttpError, urllib.error.URLError, OSError, ValueError) as e:
            reason = f"HTTP {e.status}" if isinstance(e, HttpError) else str(e)
            log.warning("Could not ask FinCal whether NYSE is open on %s (%s); keeping market-open items",
                        day, reason)
            self.failed = True
            return True


def day_ended(now: datetime) -> date:
    """The day a run at `now` archives: at 3am that is yesterday, in the evening today."""
    return (now - timedelta(hours=12)).date()


def check_timezone() -> None:
    """Warns about a TZ the C library would silently treat as UTC, shifting the day boundary."""
    tz = os.environ.get("TZ", "").lstrip(":")
    # Without a timezone database (Windows without tzdata) there is nothing to check against.
    if not tz or not zoneinfo.available_timezones():
        return
    try:
        zoneinfo.ZoneInfo(tz)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError):
        log.warning("TZ=%r is not an IANA time zone name such as America/Chicago; dates may be in UTC", tz)


def configure_logging(debug: bool) -> None:
    handler = logging.StreamHandler(sys.stderr)
    handler.setLevel(logging.DEBUG if debug else logging.INFO)
    handler.setFormatter(ActionsFormatter() if os.environ.get("GITHUB_ACTIONS") == "true"
                         else logging.Formatter("%(levelname)s %(message)s"))
    # Replaced on every call, so calling main() repeatedly (as the tests do) doesn't stack handlers.
    for old in log.handlers[:]:
        log.removeHandler(old)
        old.close()
    log.addHandler(handler)
    log.setLevel(handler.level)
    log.propagate = False


class ActionsFormatter(logging.Formatter):
    """Warnings and errors as GitHub Actions annotations, so they show on the run's summary page."""

    def format(self, record: logging.LogRecord) -> str:
        message = super().format(record)
        if record.levelno >= logging.ERROR:
            return "::error::" + message.replace("\n", "%0A")
        if record.levelno >= logging.WARNING:
            return "::warning::" + message.replace("\n", "%0A")
        return message


def _calendar(args: argparse.Namespace) -> MarketCalendar | None:
    key = _env("FINCAL_API_KEY")
    return MarketCalendar(key, args.fincal_base_url) if key else None


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--debug", action="store_true", help="log every request (no secrets, no note text)")

    homefolder = argparse.ArgumentParser(add_help=False)
    hf = homefolder.add_argument_group("homefolder")
    hf.add_argument("--folder", default=os.environ.get("HOMEFOLDER_FOLDER") or DEFAULT_FOLDER,
                    help=f"folder holding {TEMPLATE_FILENAME}; snapshots go to its archive subfolder "
                         f"(default: {DEFAULT_FOLDER}, env HOMEFOLDER_FOLDER)")
    hf.add_argument("--homefolder-base-origin",
                    default=os.environ.get("HOMEFOLDER_BASE_ORIGIN") or DEFAULT_BASE_ORIGIN,
                    help=f"deployment that hosts the setup link (default: {DEFAULT_BASE_ORIGIN})")

    fincal = argparse.ArgumentParser(add_help=False)
    fincal.add_argument("--fincal-base-url", default=os.environ.get("FINCAL_BASE_URL") or FINCAL_BASE_URL,
                        help=argparse.SUPPRESS)

    p = argparse.ArgumentParser(
        prog="simplenote-daily-todo",
        description="Archive yesterday's Simplenote to-do list in Homefolder and rebuild it from a template.",
        epilog="Dates are local: set TZ to an IANA time zone name such as America/Chicago.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    commands = p.add_subparsers(dest="command", required=True)

    run_p = commands.add_parser(
        "run", parents=[common, homefolder, fincal],
        help="snapshot the note to Homefolder, then rebuild it from the template",
        description="Saves the tagged note as <folder>/archive/simplenote.<day>.txt, then replaces it with the "
                    "template filtered for the next day, unchecked tasks the template doesn't have, and new tasks "
                    "from <folder>/inbox. "
                    "Needs SIMPLENOTE_TOKEN, HOMEFOLDER_ORIGIN, HOMEFOLDER_TOKEN, and FINCAL_API_KEY when the "
                    "template uses market-open.",
    )
    run_p.add_argument("--day", type=parse_date,
                       help="the day that ended, which names the snapshot; the list is built for the day after "
                            "(default: the date 12 hours ago, so yesterday when run at night)")
    run_p.add_argument("--tag", default=os.environ.get("SIMPLENOTE_TAG") or DEFAULT_TAG,
                       help=f"tag of the one note to rebuild (default: {DEFAULT_TAG}, env SIMPLENOTE_TAG)")
    run_p.add_argument("--dry-run", action="store_true", help="read everything, write nothing")
    run_p.add_argument("--print", action="store_true",
                       help="print the new note to stdout (keep it out of public CI logs)")
    run_p.add_argument("--homefolder-origin", default=os.environ.get("HOMEFOLDER_ORIGIN"),
                       help="tenant origin, e.g. https://you.homefolder.ai (env HOMEFOLDER_ORIGIN)")
    run_p.add_argument("--simplenote-base-url", default=os.environ.get("SIMPLENOTE_API_BASE") or SIMPLENOTE_BASE_URL,
                       help=argparse.SUPPRESS)

    preview_p = commands.add_parser(
        "preview", parents=[common, fincal],
        help="print what a local template gives for a date",
        description="Print the note a template file gives for a date. Reads and writes nothing remote, "
                    "except FinCal when the template uses market-open and --market-open isn't given.",
    )
    preview_p.add_argument("template", type=Path, help="template file")
    preview_p.add_argument("--date", type=parse_date, default=date.today(),
                           help="the day the list is for: YYYY-MM-DD, today or tomorrow (default: today)")
    preview_p.add_argument("--previous", type=Path, help="a previous note, to see which tasks carry over")
    preview_p.add_argument("--market-open", choices=["yes", "no"], help="answer market-open without asking FinCal")

    commands.add_parser("homefolder-link", parents=[common, homefolder],
                        help="print the link that creates the Homefolder folders and token for run")
    commands.add_parser("tags", parents=[common], help="list the tags a template may use")
    listing = commands.add_parser("datasets", parents=[common], help="list the files read and written in Homefolder",
                                  description="List the files this tool reads and writes, or print their manifest "
                                              "(committed as schemas/datasets.json) with --json.")
    listing.add_argument("--json", action="store_true",
                         help="print the manifest: folders, file name patterns and finality")
    return p.parse_args(argv)


def parse_date(value: str) -> date:
    if value == "today":
        return date.today()
    if value == "tomorrow":
        return date.today() + timedelta(days=1)
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected YYYY-MM-DD, got '{value}'") from None


if __name__ == "__main__":
    sys.exit(main())
