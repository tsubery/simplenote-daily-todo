"""Runs the CLI against one local HTTP server that fakes Simplenote (Simperium),
Homefolder (MCP and HTTP) and FinCal."""

import base64
import io
import json
import os
import threading
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock
from urllib.parse import parse_qs, urlparse

from simplenote_daily_todo.cli import main

SIMPLENOTE_TOKEN = "test-simplenote-token"
HF_TOKEN = "test-hf-token"
FINCAL_KEY = "test-fincal-key"
APP = "/1/chalk-bump-f49"
SESSION = "session-1"
MCP_VERSION = "2025-11-25"
NOTE_ID = "note-1"

TEMPLATE = """Today
- [ ] Exercise
// weekday-only
Work
  - [ ] Plan the day
// market-open
- [ ] Check positions
"""
YESTERDAY = "Today\n- [x] Exercise\n- [ ] Buy milk\n- [x] Called mom\n"


class FakeServer(BaseHTTPRequestHandler):
    log_message = lambda *a: None  # noqa: E731

    def do_GET(self):
        srv = self.server
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        srv.requests.append(("GET", url.path))
        if url.path == "/v1/is_open":
            if self.headers.get("Authorization") != f"Bearer {FINCAL_KEY}":
                return self.reply(401, b"")
            if srv.fincal_down:
                return self.reply(503, b"")
            srv.fincal_dates.append(q["date"])
            assert q["calendar"] == "NYSE" and q["format"] == "bool"
            return self.reply(200, b"false" if q["date"] in srv.holidays else b"true", "text/plain")
        if not self.simperium_authorized():
            return self.reply(401, b"")
        if url.path == f"{APP}/note/index":
            # Two pages, to exercise `mark`.
            notes = list(srv.notes.items())
            page = notes[1:] if q.get("mark") == "page-2" else notes[:1]
            body = {"index": [{"id": i, "v": 1, "d": d} for i, d in page]}
            if q.get("mark") != "page-2" and len(notes) > 1:
                body["mark"] = "page-2"
            return self.json(body)
        if url.path.startswith(f"{APP}/note/i/"):
            note = srv.notes.get(url.path.rsplit("/", 1)[1])
            return self.json(note) if note else self.reply(404, b"")
        self.reply(404, b"")

    def do_POST(self):
        srv = self.server
        url = urlparse(self.path)
        body = self.rfile.read(int(self.headers["Content-Length"]))
        srv.requests.append(("POST", url.path))
        if url.path == "/mcp":
            return self.mcp(json.loads(body))
        if url.path.startswith(f"{APP}/note/i/") and self.simperium_authorized():
            assert "ccid" in parse_qs(url.query)
            srv.notes[url.path.rsplit("/", 1)[1]] = json.loads(body)
            srv.posts += 1
            self.send_response(200)
            self.send_header("X-Simperium-Version", "2")
            self.send_header("Content-Length", "0")
            return self.end_headers()
        self.reply(401, b"")

    def do_PUT(self):
        srv = self.server
        srv.requests.append(("PUT", self.path))
        if self.headers.get("Authorization") != f"Bearer {HF_TOKEN}":
            return self.reply(401, b"")
        body = self.rfile.read(int(self.headers["Content-Length"]))
        folder, filename = self.path[len("/v1/documents/"):].rsplit("/", 1)
        assert self.headers["If-None-Match"] == "*" and self.headers["Final"] == "true"
        assert self.headers["Content-Type"] == "text/plain; charset=utf-8"
        if (folder, filename) in srv.docs:
            return self.reply(412, b'{"type":"about:blank","title":"Precondition Failed","status":412}')
        srv.docs[(folder, filename)] = body.decode()
        self.json({"status": "created", "folder": folder, "path": filename}, 201)

    def mcp(self, message):
        srv = self.server
        if self.headers.get("Authorization") != f"Bearer {HF_TOKEN}":
            return self.reply(401, b"")
        assert "text/event-stream" in self.headers["Accept"]
        # Like Homefolder's MCP transport: one supported version, enforced on the header and on initialize.
        version = self.headers.get("MCP-Protocol-Version")
        if version is not None and version != MCP_VERSION:
            return self.reply(400, f"Unsupported MCP-Protocol-Version: {version}".encode())
        if message["method"] == "initialize":
            assert version is None, "the version header comes after initialize"
            if message["params"]["protocolVersion"] != MCP_VERSION:
                error = {"code": -32602, "message": "Unsupported protocol version"}
                return self.json({"jsonrpc": "2.0", "id": message["id"], "error": error})
            self.send_response(200)
            self.send_header("mcp-session-id", SESSION)
            body = json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": {"protocolVersion": MCP_VERSION}})
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            return self.wfile.write(body.encode())
        assert self.headers["mcp-session-id"] == SESSION and version == MCP_VERSION
        if message["method"] == "notifications/initialized":
            return self.reply(202, b"")
        name, args = message["params"]["name"], message["params"]["arguments"]
        if name in ("read_documents", "finalize_document"):
            assert args["folder"] == "life/todo/inbox"
            result = self.inbox_tool(name, args)
            event = "data: " + json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result})
            return self.reply(200, (event + "\n\n").encode(), "text/event-stream")
        assert name == "read_document"
        doc = srv.docs.get((args["folder"], args["filename"]))
        if doc is None:
            result = {"isError": True, "structuredContent": {"error": "not_found"}, "content": []}
        else:
            result = {"structuredContent": {"revision": "r1", "encoding": "base64",
                                            "content": base64.b64encode(doc.encode()).decode()}}
        # Answered as an event stream, the other form Streamable HTTP allows.
        event = "event: message\ndata: " + json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result})
        self.reply(200, (event + "\n\n").encode(), "text/event-stream")

    def inbox_tool(self, name, args):
        """srv.inbox maps a filename to {"content", "final"}; None means the folder doesn't exist."""
        srv = self.server

        def failed(code):
            return {"isError": True, "structuredContent": {"error": code}, "content": []}

        if srv.inbox_forbidden == name:
            return failed("forbidden")
        if srv.inbox is None:
            return failed("not_found")
        if name == "read_documents":
            assert args["include_metadata"] is True
            # One document per page, to exercise the exclusive filename cursor.
            names = [n for n in sorted(srv.inbox) if n > args.get("cursor", "")]
            page = [{"filename": n, "revision": f"rev-{n}", **srv.inbox[n]} for n in names[:1]]
            return {"structuredContent": {"documents": page, "next_cursor": names[0] if len(names) > 1 else None}}
        doc = srv.inbox[args["filename"]]
        assert srv.posts, "a task is marked delivered only after the note is written"
        if doc["final"]:
            return failed("final")
        if args["expected_revision"] != f"rev-{args['filename']}":
            return failed("revision_conflict")
        doc["final"] = True
        return {"structuredContent": {"status": "finalized"}}

    def simperium_authorized(self):
        return self.headers.get("X-Simperium-Token") == SIMPLENOTE_TOKEN

    def json(self, obj, status=200):
        self.reply(status, json.dumps(obj).encode(), "application/json")

    def reply(self, status, body, content_type="application/problem+json"):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class EndToEndCase(unittest.TestCase):
    """The fake servers and CLI runner, without tests, so other modules can reuse them."""

    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeServer)
        srv = self.server
        srv.requests, srv.fincal_dates, srv.posts = [], [], 0
        srv.fincal_down = False
        srv.inbox, srv.inbox_forbidden = None, None
        srv.holidays = {"2026-12-25"}
        srv.docs = {("life/todo", "template.txt"): TEMPLATE}
        srv.notes = {
            "other": {"content": "Groceries", "tags": ["shopping"], "deleted": False},
            NOTE_ID: {"content": YESTERDAY, "tags": ["Daily-Todo"], "deleted": False,
                      "systemTags": ["markdown", "pinned"], "publishURL": "", "creationDate": 1},
        }
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        origin = f"http://127.0.0.1:{srv.server_address[1]}"
        env = {
            "SIMPLENOTE_TOKEN": SIMPLENOTE_TOKEN, "HOMEFOLDER_TOKEN": HF_TOKEN, "FINCAL_API_KEY": FINCAL_KEY,
            "HOMEFOLDER_ORIGIN": origin, "SIMPLENOTE_API_BASE": origin + APP, "FINCAL_BASE_URL": origin,
            "GITHUB_ACTIONS": "",
        }
        for name in ("SIMPLENOTE_TAG", "HOMEFOLDER_FOLDER", "TZ"):
            env[name] = ""
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        sleep = mock.patch("time.sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def run_cli(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        # main() attaches its handler to the sys.stderr of the moment, so patching it captures the log.
        with mock.patch("sys.stderr", stderr), redirect_stdout(stdout):
            code = main(["run", *args])
        self.log = stderr.getvalue()
        return code, stdout.getvalue()

    @property
    def note(self):
        return self.server.notes[NOTE_ID]


class EndToEndTest(EndToEndCase):
    def test_archives_then_rebuilds_for_the_next_day(self):
        code, stdout = self.run_cli("--day", "2026-12-20")
        self.assertEqual(code, 0, self.log)
        self.assertEqual(stdout, "")
        self.assertEqual(self.server.docs[("life/todo/archive", "simplenote.2026-12-20.txt")], YESTERDAY)
        self.assertEqual(self.note["content"],
                         "Today\n- [ ] Exercise\nWork\n  - [ ] Plan the day\n- [ ] Check positions\n\n"
                         "## One-off\n- [ ] Buy milk\n")
        self.assertEqual(self.server.fincal_dates, ["2026-12-21"])
        # Fields the tool doesn't model survive the rewrite.
        self.assertEqual(self.note["systemTags"], ["markdown", "pinned"])
        self.assertEqual(self.note["creationDate"], 1)
        self.assertIn("List for Mon 2026-12-21: 5 line(s) from the template, 0 left out, 1 unchecked", self.log)

    def test_weekend_and_holiday_filtering(self):
        self.run_cli("--day", "2026-12-18")
        self.assertEqual(self.note["content"], "Today\n- [ ] Exercise\n\n## One-off\n- [ ] Buy milk\n")
        self.assertEqual(self.server.fincal_dates, [])
        self.run_cli("--day", "2026-12-24")
        self.assertEqual(self.note["content"],
                         "Today\n- [ ] Exercise\nWork\n  - [ ] Plan the day\n\n## One-off\n- [ ] Buy milk\n")
        self.assertEqual(self.server.fincal_dates, ["2026-12-25"])

    def test_rerun_keeps_the_first_snapshot_and_leaves_the_note_alone(self):
        self.run_cli("--day", "2026-12-20")
        rebuilt = self.note["content"]
        code, _ = self.run_cli("--day", "2026-12-20")
        self.assertEqual(code, 0)
        self.assertEqual(self.server.docs[("life/todo/archive", "simplenote.2026-12-20.txt")], YESTERDAY)
        self.assertEqual(self.note["content"], rebuilt)
        self.assertEqual(self.server.posts, 1)
        self.assertIn("already archived, kept", self.log)
        self.assertIn("Note unchanged", self.log)

    def test_dry_run_writes_nothing(self):
        code, stdout = self.run_cli("--day", "2026-12-20", "--dry-run", "--print")
        self.assertEqual(code, 0)
        self.assertTrue(stdout.startswith("Today\n- [ ] Exercise\n"))
        self.assertEqual(self.note["content"], YESTERDAY)
        self.assertFalse(any(method == "PUT" for method, _ in self.server.requests))
        self.assertEqual(self.server.posts, 0)

    def test_market_calendar_down_keeps_items_and_fails_after_writing(self):
        self.server.fincal_down = True
        code, _ = self.run_cli("--day", "2026-12-20")
        self.assertEqual(code, 1)
        self.assertIn("- [ ] Check positions", self.note["content"])
        self.assertIn("keeping market-open items", self.log)

    def test_missing_template_changes_nothing(self):
        del self.server.docs[("life/todo", "template.txt")]
        code, _ = self.run_cli("--day", "2026-12-20")
        self.assertEqual(code, 2)
        self.assertIn("No template at life/todo/template.txt", self.log)
        self.assertEqual(self.note["content"], YESTERDAY)
        self.assertNotIn(("life/todo/archive", "simplenote.2026-12-20.txt"), self.server.docs)

    def test_needs_exactly_one_tagged_note(self):
        self.server.notes["other"]["tags"] = ["daily-todo"]
        code, _ = self.run_cli("--day", "2026-12-20")
        self.assertEqual(code, 2)
        self.assertIn("found 2; nothing changed", self.log)
        self.server.notes["other"]["tags"] = []
        self.server.notes[NOTE_ID]["deleted"] = True
        code, _ = self.run_cli("--day", "2026-12-20")
        self.assertIn("found 0; nothing changed", self.log)
        self.assertEqual(self.server.docs.keys(), {("life/todo", "template.txt")})

    def test_market_open_without_key_stops_before_writing(self):
        with mock.patch.dict(os.environ, {"FINCAL_API_KEY": ""}):
            code, _ = self.run_cli("--day", "2026-12-20")
        self.assertEqual(code, 2)
        self.assertIn("set FINCAL_API_KEY", self.log)
        self.assertEqual(self.server.posts, 0)

    def test_rejected_homefolder_token_points_to_the_setup_link(self):
        with mock.patch.dict(os.environ, {"HOMEFOLDER_TOKEN": "wrong"}):
            code, _ = self.run_cli("--day", "2026-12-20")
        self.assertEqual(code, 2)
        self.assertIn("dashboard/permissions/request?name=", self.log)

    def test_rejected_simplenote_token(self):
        with mock.patch.dict(os.environ, {"SIMPLENOTE_TOKEN": "wrong"}):
            code, _ = self.run_cli("--day", "2026-12-20")
        self.assertEqual(code, 2)
        self.assertIn("Simplenote rejected the token", self.log)

    def test_logs_hold_no_secrets_or_task_text(self):
        self.run_cli("--day", "2026-12-20", "--debug")
        for secret in (SIMPLENOTE_TOKEN, HF_TOKEN, FINCAL_KEY, "Buy milk", "Exercise", "Plan the day"):
            self.assertNotIn(secret, self.log)

    def test_actions_annotations(self):
        self.server.fincal_down = True
        stderr = io.StringIO()
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}), mock.patch("sys.stderr", stderr):
            main(["run", "--day", "2026-12-20"])
        self.assertIn("::warning::Could not ask FinCal", stderr.getvalue())
        self.assertIn("::error::market-open items were kept", stderr.getvalue())


class InboxTest(EndToEndCase):
    BASE = "Today\n- [ ] Exercise\nWork\n  - [ ] Plan the day\n- [ ] Check positions\n\n## One-off\n"

    def put(self, name, text, **more):
        if self.server.inbox is None:
            self.server.inbox = {}
        self.server.inbox[name] = {"content": {"text": text, **more}, "final": False}

    def test_a_task_carries_over_until_it_is_checked(self):
        self.put("cashback.1.json", "Claim  cashback\n(100)", source="cashback")
        self.put("phone.1.json", "Renew passport")
        code, _ = self.run_cli("--day", "2026-12-20")
        self.assertEqual(code, 0, self.log)
        listed = self.BASE + "- [ ] Buy milk\n- [ ] Claim cashback (100)\n- [ ] Renew passport\n"
        self.assertEqual(self.note["content"], listed)
        self.assertEqual(self.server.inbox["cashback.1.json"], {
            "final": True, "content": {"text": "Claim  cashback\n(100)", "source": "cashback"}})
        self.assertIn("1 unchecked task(s) carried over, 2 added from the inbox", self.log)
        self.assertIn("2 of 2 task(s) marked delivered", self.log)

        checked = listed.replace("[ ] Claim", "[x] Claim")
        self.note["content"] = checked
        code, _ = self.run_cli("--day", "2026-12-21")
        self.assertEqual(code, 0, self.log)
        self.assertEqual(self.server.docs[("life/todo/archive", "simplenote.2026-12-21.txt")], checked)
        self.assertEqual(self.note["content"], self.BASE + "- [ ] Buy milk\n- [ ] Renew passport\n")
        self.assertIn("2 unchecked task(s) carried over, 0 added", self.log)

    def test_no_heading_without_one_off_tasks(self):
        self.note["content"] = self.BASE + "- [x] Buy milk\n"
        self.run_cli("--day", "2026-12-20")
        self.assertNotIn("One-off", self.note["content"])

    def test_rerun_leaves_the_note_alone(self):
        self.put("a.json", "Renew passport")
        self.run_cli("--day", "2026-12-20")
        rebuilt = self.note["content"]
        code, _ = self.run_cli("--day", "2026-12-20")
        self.assertEqual((code, self.note["content"], self.server.posts), (0, rebuilt, 1))

    def test_same_text_is_listed_once_and_every_copy_is_delivered(self):
        for name, text in (("a.json", "buy MILK"), ("b.json", "Exercise"), ("c.json", "Pay"), ("d.json", "pay")):
            self.put(name, text)
        self.run_cli("--day", "2026-12-20")
        self.assertEqual(self.note["content"], self.BASE + "- [ ] Buy milk\n- [ ] Pay\n")
        self.assertTrue(all(doc["final"] for doc in self.server.inbox.values()))

    def test_the_same_text_can_come_back_in_a_later_task(self):
        self.put("a.json", "Claim cashback")
        self.run_cli("--day", "2026-12-20")
        self.put("b.json", "Claim cashback")
        self.run_cli("--day", "2026-12-21")
        self.assertEqual(self.note["content"].count("Claim cashback"), 1)

    def test_invalid_documents_are_skipped_and_fail_the_run_after_writing(self):
        self.put("secret-name.json", "  ")
        self.server.inbox["list.json"] = {"content": ["x"], "final": False}
        self.server.inbox["opaque.json"] = {"final": False}
        self.server.inbox["delivered.json"] = {"content": {"text": "Old task"}, "final": True}
        self.put("good.json", "Renew passport")
        code, _ = self.run_cli("--day", "2026-12-20", "--debug")
        self.assertEqual(code, 1)
        self.assertIn("- [ ] Renew passport", self.note["content"])
        self.assertIn("3 inbox document(s) aren't valid tasks", self.log)
        self.assertNotIn("Old task", self.note["content"])
        for secret in ("secret-name", "Old task", "Renew passport"):
            self.assertNotIn(secret, self.log)

    def test_a_token_without_inbox_access_still_gets_the_list(self):
        self.put("a.json", "Renew passport")
        self.server.inbox_forbidden = "read_documents"
        code, _ = self.run_cli("--day", "2026-12-20")
        self.assertEqual(code, 1)
        self.assertEqual(self.note["content"], self.BASE + "- [ ] Buy milk\n")
        self.assertIn("may not read 'life/todo/inbox'", self.log)

    def test_failed_delivery_is_retried_without_listing_the_task_twice(self):
        self.put("a.json", "Renew passport")
        self.server.inbox_forbidden = "finalize_document"
        code, _ = self.run_cli("--day", "2026-12-20")
        self.assertEqual(code, 1)
        self.assertIn("couldn't be marked delivered", self.log)
        self.server.inbox_forbidden = None
        code, _ = self.run_cli("--day", "2026-12-21")
        self.assertEqual(code, 0)
        self.assertEqual(self.note["content"].count("Renew passport"), 1)
        self.assertTrue(self.server.inbox["a.json"]["final"])

    def test_dry_run_delivers_nothing(self):
        self.put("a.json", "Renew passport")
        code, stdout = self.run_cli("--day", "2026-12-20", "--dry-run", "--print")
        self.assertEqual(code, 0)
        self.assertIn("- [ ] Renew passport", stdout)
        self.assertFalse(self.server.inbox["a.json"]["final"])


if __name__ == "__main__":
    unittest.main()
