"""Market days from FinCal API (https://fincalapi.com/llms.txt)."""

from __future__ import annotations

from datetime import date
from urllib.parse import urlencode

from .http import request

DEFAULT_BASE_URL = "https://fincalapi.com"


class MarketCalendar:
    def __init__(self, api_key: str, base_url: str = DEFAULT_BASE_URL, calendar: str = "NYSE"):
        self.base_url = base_url.rstrip("/")
        self.calendar = calendar
        self._credentials = {"Authorization": f"Bearer {api_key}"}

    def is_open(self, day: date) -> bool:
        """Whether `day` has a regular session; early closes count as open.

        The date is always passed: without it the API answers for today in the
        exchange's timezone, and a 3am run asks about the coming day.
        """
        if day.weekday() >= 5:
            return False
        query = urlencode({"calendar": self.calendar, "date": day.isoformat(), "format": "bool"})
        body = request("GET", f"{self.base_url}/v1/is_open?{query}", credentials=self._credentials).body
        answer = body.decode().strip().strip('"').lower()
        if answer not in ("true", "false"):
            raise ValueError(f"FinCal answered {answer[:40]!r}, expected true or false")
        return answer == "true"
