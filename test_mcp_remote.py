import io
import json
import os
from pathlib import Path
import tomllib
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

import mcp_remote as remote

SITE = "https://slopletter.example"
API = SITE + "/api/v1/"


class RemoteTests(unittest.TestCase):
    def setUp(self):
        self.fetch = Mock()
        self.server = remote.RemoteMCPServer(SITE + "/", self.fetch)

    def request(self, method, **params):
        return self.server.handle_request(dict(jsonrpc="2.0", id=7, method=method, params=params))

    def call(self, name, **arguments):
        result = self.request("tools/call", name=name, arguments=arguments)["result"]
        self.assertFalse(result.get("isError"), result)
        return json.loads(result["content"][0]["text"])

    def test_protocol(self):
        init = self.request("initialize")["result"]
        self.assertEqual(init["protocolVersion"], "2024-11-05")
        self.assertEqual(init["capabilities"], {"tools": {}, "resources": {}})
        self.assertIsNone(self.server.handle_request(
            dict(jsonrpc="2.0", method="notifications/initialized")))
        self.assertEqual(self.request("ping"), dict(jsonrpc="2.0", id=7, result={}))
        tools = self.request("tools/list")["result"]["tools"]
        self.assertEqual([t["name"] for t in tools], [
            "get_latest_briefing", "search_slopletter", "get_osint_signals",
            "get_yc_startups", "compare_projects"])
        for args in ({"limit": True}, {"limit": 101}, {"extra": "x"}):
            error = self.request("tools/call", name="get_osint_signals", arguments=args)
            self.assertEqual(error["error"]["code"], -32602)
        self.fetch.assert_not_called()

    def test_briefing(self):
        latest = dict(lang="fr", issue={"id": 4}, stories=[])
        self.fetch.side_effect = [dict(briefing={"signals": []}), json.dumps(latest)]
        self.assertEqual(self.call("get_latest_briefing", lang="fr", level="advanced"),
                         dict(latest, briefing={"signals": []}))
        self.assertEqual([c.args[0] for c in self.fetch.call_args_list],
                         [API + name + "?lang=fr&level=advanced" for name in ("briefing", "latest")])

    def test_search(self):
        self.fetch.return_value = b'{"stories":[{"slug":"a"},{"slug":"b"}]}'
        self.assertEqual(self.call("search_slopletter", query="café & AI", limit=1),
                         {"stories": [{"slug": "a"}]})
        self.fetch.assert_called_once_with(API + "stories?lang=en&q=caf%C3%A9+%26+AI")

    def test_signals(self):
        self.fetch.return_value = {"signals": [{"topic": "x"}]}
        self.assertEqual(self.call("get_osint_signals", bucket="compound", limit=3),
                         self.fetch.return_value)
        self.fetch.assert_called_once_with(API + "signals?limit=3&bucket=compound")

    def test_startups(self):
        self.fetch.return_value = {"startups": [], "note": "No matches"}
        self.assertEqual(self.call("get_yc_startups", batch="W26"), self.fetch.return_value)
        self.fetch.assert_called_once_with(API + "startups?limit=20&batch=W26")

    def test_compare(self):
        self.fetch.side_effect = [
            {"signals": [{"topic": "AlphaBeta"}, {"topic": "Alpha"},
                         {"links": {"github": "https://example.org/b"}}]},
            {"stories": [{"project": "Alpha"}, {"project": "unrelated"}]}]
        data = self.call("compare_projects", project_a="alpha", project_b="https://example.org/b/")
        self.assertEqual(data["project_a"]["signals"][0]["topic"], "Alpha")
        self.assertEqual(data["project_a"]["stories"], [{"project": "Alpha"}])
        self.assertEqual(len(data["project_b"]["signals"]), 1)
        self.assertEqual(data["project_b"]["stories"], [])
        self.assertEqual([c.args[0] for c in self.fetch.call_args_list],
                         [API + "signals?limit=100", API + "stories"])

    def test_resources(self):
        resources = self.request("resources/list")["result"]["resources"]
        cases = {
            "latest/en": (API + "latest?lang=en", {"lang": "en", "issue": None, "stories": []}),
            "latest/fr": (API + "latest?lang=fr", {"lang": "fr", "issue": None, "stories": []}),
            "signals/today": (API + "signals?limit=15", {"signals": []}),
            "llms.txt": (SITE + "/llms.txt", "# Slop Letter"),
        }
        self.assertEqual({r["uri"] for r in resources}, {"slopletter://" + k for k in cases})
        for path, (url, payload) in cases.items():
            self.fetch.return_value = payload
            uri = "slopletter://" + path
            item = self.request("resources/read", uri=uri)["result"]["contents"][0]
            self.fetch.assert_called_with(url)
            self.assertEqual(item["uri"], uri)
            if path == "llms.txt":
                self.assertEqual(item["text"], payload)
                self.assertEqual(item["mimeType"], "text/plain")
            else:
                self.assertEqual(json.loads(item["text"]), payload)
                self.assertEqual(item["mimeType"], "application/json")
        self.assertEqual(self.request("resources/read", uri=SITE)["error"]["code"], -32002)

    def test_remote_errors(self):
        self.fetch.side_effect = [HTTPError(SITE, 503, "down", {}, None),
                                  URLError("offline"), "not JSON", TimeoutError()]
        for _ in range(3):
            result = self.request("tools/call", name="get_osint_signals")["result"]
            self.assertTrue(result["isError"])
            self.assertEqual(result["content"][0]["type"], "text")
        error = self.request("resources/read", uri="slopletter://latest/fr")
        self.assertEqual(error["error"]["code"], -32603)
        self.assertEqual(self.request("ping")["result"], {})

    @patch("urllib.request.urlopen")
    def test_stdio_recovers_from_non_200(self, urlopen):
        urlopen.return_value.__enter__.return_value.status = 204
        lines = ["bad", json.dumps(dict(jsonrpc="2.0", method="tools/call", id=1,
                                        params={"name": "get_osint_signals"})),
                 json.dumps(dict(jsonrpc="2.0", method="ping", id=2))]
        with patch("sys.stdin", io.StringIO("\n".join(lines))), patch("sys.stdout", io.StringIO()) as out:
            remote.serve_stdio(remote.RemoteMCPServer(SITE))
        responses = list(map(json.loads, out.getvalue().splitlines()))
        self.assertEqual(responses[0]["error"]["code"], -32700)
        self.assertTrue(responses[1]["result"]["isError"])
        self.assertEqual(responses[2]["result"], {})

    def test_cli(self):
        for env, args, expected in [({}, [], "http://127.0.0.1:8765"),
                                    ({"SLOPLETTER_URL": SITE}, [], SITE),
                                    ({"SLOPLETTER_URL": SITE}, ["--url", API], API.rstrip("/"))]:
            with patch.dict(os.environ, env, clear=True), patch("sys.argv", ["cmd", *args]), \
                    patch.object(remote, "serve_stdio") as serve:
                remote.main()
                self.assertEqual(serve.call_args.args[0].base_url, expected)

    def test_metadata(self):
        config = tomllib.loads(Path(__file__).with_name("pyproject.toml").read_text())
        project = config["project"]
        self.assertEqual(project["name"], "slopletter-mcp")
        self.assertEqual(project["requires-python"], ">=3.11")
        self.assertEqual(project["dependencies"], [])
        self.assertEqual(project["scripts"]["slopletter-mcp"], "mcp_remote:main")
        self.assertEqual(config["tool"]["setuptools"]["py-modules"], ["mcp_remote"])


if __name__ == "__main__":
    unittest.main()
