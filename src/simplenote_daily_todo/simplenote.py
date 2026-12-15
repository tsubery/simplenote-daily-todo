"""Simplenote through Simperium's REST API, the same API @automattic/simplenote-mcp uses."""

from __future__ import annotations

import json
import time
import uuid
from typing import Any
from urllib.parse import quote, urlencode

from .http import HttpError, request

# The production Simplenote app on Simperium.
DEFAULT_BASE_URL = "https://api.simperium.com/1/chalk-bump-f49"


class SimplenoteError(Exception):
    pass


class Simplenote:
    def __init__(self, token: str, base_url: str = DEFAULT_BASE_URL):
        self.base_url = base_url.rstrip("/")
        self._credentials = {"X-Simperium-Token": token}

    def tagged(self, tag: str) -> list[str]:
        """Ids of notes outside the trash that carry `tag` (case-insensitive, like Simplenote)."""
        wanted = tag.casefold()
        ids = []
        mark = None
        while True:
            params = {"data": "true", "limit": "100"}
            if mark:
                params["mark"] = mark
            body = self._call("GET", f"/note/index?{urlencode(params)}").json()
            if not isinstance(body, dict) or not isinstance(body.get("index"), list):
                raise SimplenoteError("Simplenote's note index has an unexpected shape")
            for entry in body["index"]:
                data = entry.get("d") or {}
                tags = [t.casefold() for t in data.get("tags") or [] if isinstance(t, str)]
                if wanted in tags and not _truthy(data.get("deleted")):
                    ids.append(entry["id"])
            next_mark = body.get("mark")
            if not next_mark or next_mark == mark:
                return ids
            mark = next_mark

    def get(self, note_id: str) -> dict[str, Any]:
        """The raw note record: content plus fields this tool doesn't model but must preserve."""
        data = self._call("GET", f"/note/i/{quote(note_id, safe='')}").json()
        if not isinstance(data, dict) or not isinstance(data.get("content", ""), str):
            raise SimplenoteError("Simplenote returned a note with an unexpected shape")
        return data

    def set_content(self, note_id: str, record: dict[str, Any], content: str) -> None:
        # Simperium replaces the whole record on POST, so the caller's full record goes back with it.
        updated = {**record, "content": content, "modificationDate": int(time.time())}
        # ccid makes a retried POST idempotent.
        path = f"/note/i/{quote(note_id, safe='')}?{urlencode({'ccid': str(uuid.uuid4())})}"
        self._call("POST", path, json.dumps(updated).encode(), {"Content-Type": "application/json"})

    def _call(self, method: str, path: str, data: bytes | None = None, headers: dict[str, str] | None = None):
        try:
            return request(method, self.base_url + path, headers=headers, credentials=self._credentials, data=data)
        except HttpError as e:
            if e.status == 401:
                raise SimplenoteError(
                    "Simplenote rejected the token. Run `npx -y @automattic/simplenote-mcp setup` "
                    "and set the new token as SIMPLENOTE_TOKEN."
                ) from None
            raise


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.lower() in ("1", "true")
    return bool(value)
