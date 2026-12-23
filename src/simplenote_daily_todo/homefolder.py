"""Homefolder (https://homefolder.ai/llms.txt): reads the template and the inbox over MCP,
marks inbox tasks delivered, and archives snapshots with HTTP PUT."""

from __future__ import annotations

import base64
import json
import logging
from typing import Any
from urllib.parse import quote, urlencode

from . import __version__
from .http import HttpError, Response, request

log = logging.getLogger(__name__)

DEFAULT_BASE_ORIGIN = "https://homefolder.ai"
DEFAULT_FOLDER = "life/todo"
TEMPLATE_FILENAME = "template.txt"
SOURCE_ID = "simplenote-daily-todo"
SETUP_REQUEST_NAME = "Simplenote daily todo"
# PUT requires modify, plus create when the file is missing.
GRANT_OPERATIONS = ["list", "read", "create", "modify"]
# Others write the tasks; this tool only reads them and marks them delivered.
INBOX_OPERATIONS = ["list", "read", "modify"]
MAX_SETUP_REQUEST_CHARS = 6000
# Homefolder serves only this version, and fails initialize for any other rather than negotiating down.
MCP_PROTOCOL_VERSION = "2025-11-25"


class HomefolderError(Exception):
    pass


class AccessError(HomefolderError):
    """The token is valid but lacks a permission."""


def archive_folder(folder: str) -> str:
    return f"{folder.strip('/')}/archive"


def inbox_folder(folder: str) -> str:
    return f"{folder.strip('/')}/inbox"


def setup_link(base_origin: str, folder: str) -> str:
    """Link where the owner approves this tool's token. Homefolder creates the folders
    on approval, so the tool never configures any."""
    folder = folder.strip("/")
    details = [{"type": "homefolder_folder", "folder": f, "actions": actions}
               for f, actions in ((folder, GRANT_OPERATIONS), (archive_folder(folder), GRANT_OPERATIONS),
                                  (inbox_folder(folder), INBOX_OPERATIONS))]
    query = urlencode({"name": SETUP_REQUEST_NAME,
                       "authorization_details": json.dumps(details, separators=(",", ":"))})
    if len(query) > MAX_SETUP_REQUEST_CHARS:
        raise ValueError(f"setup request is {len(query)} characters; Homefolder accepts {MAX_SETUP_REQUEST_CHARS}")
    return f"{base_origin.rstrip('/')}/dashboard/permissions/request?{query}"


class Homefolder:
    def __init__(self, origin: str, token: str, setup_url: str):
        self.origin = origin.rstrip("/")
        self.setup_url = setup_url
        self._credentials = {"Authorization": f"Bearer {token}"}
        self._session: str | None = None
        self._protocol: str | None = None
        self._next_id = 1

    def read_text(self, folder: str, filename: str) -> str | None:
        """The document's text, or None if it doesn't exist."""
        result = self._tool("read_document", {"folder": folder, "filename": filename})
        if result is None:
            return None
        content = result.get("content")
        if result.get("encoding") == "base64":
            return base64.b64decode(content).decode("utf-8")
        if isinstance(content, str):
            return content
        raise HomefolderError(f"{folder}/{filename} is JSON, not a text file")

    def read_all(self, folder: str) -> list[dict[str, Any]]:
        """Every document in the folder with its content, revision and final flag; none if it doesn't exist."""
        documents: list[dict[str, Any]] = []
        cursor = None
        while True:
            arguments = {"folder": folder, "include_metadata": True, **({"cursor": cursor} if cursor else {})}
            page = self._tool("read_documents", arguments)
            if page is None:
                return documents
            documents += page["documents"]
            following = page.get("next_cursor")
            assert following is None or following != cursor, "the cursor advances"
            if not following:
                return documents
            cursor = following

    def finalize(self, folder: str, filename: str, revision: str) -> None:
        """Makes a provisional document immutable."""
        result = self._tool("finalize_document", {"folder": folder, "filename": filename,
                                                  "expected_revision": revision})
        if result is None:
            raise HomefolderError("The document is gone")

    def create_final(self, folder: str, filename: str, text: str) -> str:
        """Creates an immutable text document. Returns "created", or "exists" when one is already
        there, which is never overwritten: a rerun must not replace a snapshot with a newer note."""
        url = f"{self.origin}/v1/documents/{_quote_path(folder)}/{quote(filename, safe='')}"
        headers = {
            "Content-Type": "text/plain; charset=utf-8",
            "If-None-Match": "*",
            "Final": "true",
            "Source-Id": SOURCE_ID,
        }
        try:
            resp = request("PUT", url, headers=headers, credentials=self._credentials, data=text.encode("utf-8"))
        except HttpError as e:
            if e.status == 412:
                return "exists"
            self._raise_access(e, folder)
            raise
        return (resp.json() or {}).get("status", "created")

    def _tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any] | None:
        if self._session is None:
            self._initialize()
        result = self._rpc("tools/call", {"name": name, "arguments": arguments})
        structured = result.get("structuredContent")
        if structured is None:
            text = next((c.get("text") for c in result.get("content", []) if c.get("type") == "text"), None)
            structured = json.loads(text) if text else {}
        if result.get("isError"):
            code = structured.get("error") if isinstance(structured, dict) else None
            if code == "not_found":
                return None
            if code == "forbidden":
                access = "change" if name == "finalize_document" else "read"
                problem = f"The Homefolder token may not {access} '{arguments['folder']}'"
                raise AccessError(self._access_message(problem))
            raise HomefolderError(f"Homefolder {name} failed: {code or structured}")
        return structured

    def _initialize(self) -> None:
        resp = self._post({
            "jsonrpc": "2.0", "id": self._take_id(), "method": "initialize",
            "params": {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": SOURCE_ID, "version": __version__},
            },
        })
        self._session = resp.headers.get("mcp-session-id")
        self._protocol = self._result(resp).get("protocolVersion") or MCP_PROTOCOL_VERSION
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def _rpc(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        return self._result(self._post({"jsonrpc": "2.0", "id": self._take_id(), "method": method, "params": params}))

    def _post(self, message: dict[str, Any]) -> Response:
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
        # The spec sends the negotiated version only after initialize.
        if self._protocol:
            headers["MCP-Protocol-Version"] = self._protocol
        if self._session:
            headers["mcp-session-id"] = self._session
        try:
            return request("POST", f"{self.origin}/mcp", headers=headers, credentials=self._credentials,
                           data=json.dumps(message).encode())
        except HttpError as e:
            if e.status == 401:
                raise HomefolderError(self._access_message("The Homefolder token was rejected (HTTP 401)")) from None
            if e.status == 404 and self._session is None:
                raise HomefolderError(f"No Homefolder tenant at {self.origin}; check HOMEFOLDER_ORIGIN") from None
            raise

    def _result(self, resp: Response) -> dict[str, Any]:
        message = _parse_rpc_reply(resp)
        if "error" in message:
            raise HomefolderError(f"Homefolder MCP error: {message['error'].get('message', message['error'])}")
        return message.get("result") or {}

    def _take_id(self) -> int:
        self._next_id += 1
        return self._next_id - 1

    def _raise_access(self, e: HttpError, folder: str) -> None:
        problem = {
            401: "The Homefolder token was rejected",
            403: f"The Homefolder token may not write '{folder}'",
            404: f"Homefolder has no folder '{folder}'",
        }.get(e.status)
        if problem:
            raise HomefolderError(self._access_message(f"{problem} (HTTP {e.status})")) from None

    def _access_message(self, problem: str) -> str:
        return (f"{problem}. Approve a token for simplenote-daily-todo at\n  {self.setup_url}\n"
                "and set it as HOMEFOLDER_TOKEN.")


def _parse_rpc_reply(resp: Response) -> dict[str, Any]:
    """Streamable HTTP answers a request with JSON or with an event stream that carries it."""
    if resp.headers.get_content_type() != "text/event-stream":
        return resp.json() or {}
    for event in resp.body.decode("utf-8").replace("\r\n", "\n").split("\n\n"):
        data = "\n".join(line[5:].lstrip() for line in event.split("\n") if line.startswith("data:"))
        if not data:
            continue
        message = json.loads(data)
        if "result" in message or "error" in message:
            return message
    raise HomefolderError("Homefolder's MCP reply carried no result")


def _quote_path(path: str) -> str:
    # Each segment separately: nested folders keep their literal slashes.
    return "/".join(quote(segment, safe="") for segment in path.strip("/").split("/"))
