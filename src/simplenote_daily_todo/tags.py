"""Tags that decide whether a template line belongs on a given day.

A tag is a word in a template comment. Adding one is an entry here plus a test.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date


@dataclass
class Context:
    """What tags may ask about the day the list is for.

    `market_open` is a callable so the market calendar is only queried when the
    template actually uses `market-open`.
    """

    day: date
    market_open: Callable[[date], bool] = field(default=lambda day: True)


@dataclass(frozen=True)
class Tag:
    description: str
    applies: Callable[[Context], bool]


TAGS: dict[str, Tag] = {
    "weekday-only": Tag("Monday to Friday", lambda ctx: ctx.day.weekday() < 5),
    "market-open": Tag("days with a regular NYSE session (fincalapi.com)", lambda ctx: ctx.market_open(ctx.day)),
}
