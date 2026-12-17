import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

from flask import Flask

from mcp_http import register_mcp_http
from mcp_server import TOOLS
from ops import RateLimiter, register_ops, send_alert


def rpc(method, identifier=1, **params):
    return dict(jsonrpc="2.0", method=method, id=identifier, params=params)


class EndpointTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        letter = root / "letter.db"
        self.scout = root / "scout.db"
        self.db = self.enterContext(closing(sqlite3.connect(letter)))
        self.db.executescript(Path(__file__).with_name("schema.sql").read_text())
        self.db.executescript("""
            INSERT INTO stories(slug) VALUES ('atlas'), ('beta');
            INSERT INTO issues(id) VALUES (1);
            INSERT INTO readers(email, active) VALUES ('a@example.org', 1), ('b@example.org', 0);
        """)
        with closing(sqlite3.connect(self.scout)) as source:
            source.executescript("""
                CREATE TABLE startups(name, batch);
                INSERT INTO startups VALUES ('Atlas', 'W25');
            """)
        self.app = Flask(__name__)
        self.app.testing = True
        register_mcp_http(self.app, letter, self.scout)
        register_ops(self.app, lambda: self.db, self.scout)
        self.client = self.app.test_client()

    def post(self, body, status=200):
        response = self.client.post("/mcp", json=body)
        self.assertEqual(response.status_code, status)
        self.assertEqual(response.headers["Access-Control-Allow-Origin"], "*")
        return response

    @patch.dict(os.environ, SITE_URL="https://slopletter.com/")
    def test_metadata_and_initialize(self):
        response = self.client.get("/mcp")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Access-Control-Allow-Origin"], "*")
        init = self.post(rpc("initialize")).json["result"]
        self.assertEqual(init["protocolVersion"], "2024-11-05")
        self.assertEqual(response.json, dict(**init["serverInfo"], transport="http",
                         protocolVersion=init["protocolVersion"], endpoint="https://slopletter.com/mcp",
                         tools=[tool["name"] for tool in TOOLS]))

    def test_options(self):
        response = self.client.options("/mcp")
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.headers["Access-Control-Allow-Origin"], "*")
        self.assertEqual(response.headers["Access-Control-Allow-Methods"], "GET, POST, OPTIONS")
        self.assertEqual(response.headers["Access-Control-Allow-Headers"],
                         "Content-Type, Accept, Mcp-Session-Id")

    def test_list_and_call(self):
        self.assertEqual(self.post(rpc("tools/list")).json["result"]["tools"], TOOLS)
        result = self.post(rpc("tools/call", name="get_yc_startups",
                               arguments={"batch": "W25"})).json["result"]
        self.assertEqual(json.loads(result["content"][0]["text"])["startups"],
                         [{"name": "Atlas", "batch": "W25"}])

    def test_notifications_and_batches(self):
        notice = dict(jsonrpc="2.0", method="notifications/initialized")
        for body in (notice, [notice, notice]):
            self.assertEqual(self.post(body, 202).data, b"")
        replies = self.post([rpc("ping", 0), notice, rpc("unknown", "x")]).json
        self.assertEqual([r["id"] for r in replies], [0, "x"])
        self.assertEqual(replies[1]["error"]["code"], -32601)
        self.assertEqual(self.post([]).json["error"]["code"], -32600)

    def test_parse_error(self):
        response = self.client.post("/mcp", data="{", content_type="application/json")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json, dict(jsonrpc="2.0", id=None,
                                             error=dict(code=-32700, message="Parse error")))

    def test_health(self):
        response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 200)
        data = response.json
        self.assertTrue(data.pop("timestamp"))
        self.assertEqual(data, dict(status="ok", stories=2, issues=1, active_readers=1,
                                    scout_db_ok=True))
        self.scout.unlink()
        self.assertFalse(self.client.get("/healthz").json["scout_db_ok"])
        self.assertFalse(self.scout.exists())

    def test_letter_failure(self):
        self.db.execute("DROP TABLE issues")
        with self.assertLogs(self.app.logger, level="ERROR"):
            response = self.client.get("/healthz")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json["status"], "error")
        self.assertTrue(response.json["error"])


class OpsTests(unittest.TestCase):
    def test_sliding_window(self):
        limiter = RateLimiter(2, 10)
        self.assertTrue(limiter.allow("a", 0))
        self.assertTrue(limiter.allow("a", 5))
        self.assertFalse(limiter.allow("a", 9))
        self.assertTrue(limiter.allow("b", 9))
        self.assertTrue(limiter.allow("a", 10))
        self.assertFalse(limiter.allow("a", 11))
        self.assertTrue(limiter.allow("a", 15))

    @patch.dict(os.environ, ALERT_WEBHOOK_URL="")
    def test_no_webhook(self):
        poster = Mock()
        self.assertFalse(send_alert("Title", "Details", poster=poster))
        poster.assert_not_called()

    @patch.dict(os.environ, ALERT_WEBHOOK_URL="https://example.org/hook")
    @patch("urllib.request.urlopen")
    def test_webhook(self, urlopen):
        urlopen.return_value.__enter__.return_value.status = 204
        self.assertTrue(send_alert("Title", "Details"))
        req = urlopen.call_args.args[0]
        self.assertEqual(req.full_url, "https://example.org/hook")
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 5)
        self.assertEqual(json.loads(req.data), {"text": "Title\nDetails", "content": "Title\nDetails"})

    def test_poster_failure(self):
        poster = Mock(side_effect=TimeoutError())
        self.assertFalse(send_alert("Title", "Details", "https://example.org/hook", poster))
        poster.assert_called_once()


if __name__ == "__main__":
    unittest.main()
