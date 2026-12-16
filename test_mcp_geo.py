import io
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

from flask import Flask

import scout
import signals_repo
from geo import build_jsonld, register_geo
from mcp_server import MCPServer, serve_stdio


class PublicTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.letter, self.scout = root / "letter.db", root / "scout.db"
        db = sqlite3.connect(self.letter)
        self.addCleanup(db.close)
        db.executescript(Path(__file__).with_name("schema.sql").read_text())
        self.repo = "https://github.com/acme/atlas"
        fr = json.dumps(["Démo", "Résumé", "Corps", "Vérifier"])
        en = json.dumps(["Demo", "Summary", "Body", "Try it"])
        with db:
            db.execute("INSERT INTO readers(email,token) VALUES ('private@example.org','SECRET_TOKEN')")
            for slug, date in (("atlas", "2020-01-01"), ("unpublished", None), ("scheduled", "2999-01-01")):
                db.execute("""INSERT INTO stories(slug,project,section,url,fr,en,published)
                              VALUES (?, 'Atlas', 'agents', ?, ?, ?, ?)""",
                           (slug, self.repo, fr, en, date))
            db.execute("INSERT INTO issues VALUES (1,'Un','One','atlas,unpublished,scheduled','2020-01-01')")
            db.execute("INSERT INTO issues VALUES (2,'scheduled','scheduled','scheduled','2999-01-01')")
        now = int(time.time())
        source = sqlite3.connect(self.scout)
        with source:
            scout.initialize(source)
            signals_repo.setup(source)
            scout.save(source, "github", self.repo, "Atlas SDK", "AI", now, now)
            scout.save(source, "hn", "https://news.ycombinator.com/item?id=9",
                       "Atlas", self.repo, now, now)
            source.execute("INSERT INTO repo_stats VALUES (?,?,?,?,?)",
                           (self.repo, now, 700, now-86400, 50))
            source.execute("CREATE TABLE startups(name, batch, source, url, token)")
            source.execute("INSERT INTO startups VALUES ('Atlas','W25','yc','https://atlas.test','SECRET_TOKEN')")
        source.close()
        self.server = MCPServer(self.letter, self.scout)
        app = Flask(__name__)
        app.testing = True
        register_geo(app, lambda: db, self.scout)
        self.client = app.test_client()

    def check_public(self, text):
        for private in ("private@example.org", "SECRET_TOKEN", "unpublished", "scheduled"):
            self.assertNotIn(private, text)

    def rpc(self, method, **params):
        reply = self.server.handle_request(dict(jsonrpc="2.0", id=0, method=method, params=params))
        self.assertEqual(reply["id"], 0)
        self.check_public(json.dumps(reply))
        return reply

    def call(self, name, **args):
        reply = self.rpc("tools/call", name=name, arguments=args)
        self.assertIn("result", reply)
        return json.loads(reply["result"]["content"][0]["text"])

    def test_protocol(self):
        init = self.rpc("initialize")["result"]
        self.assertEqual(init["serverInfo"], dict(name="slopletter", version="1.0.0"))
        self.assertEqual(init["protocolVersion"], "2024-11-05")
        self.assertEqual(init["capabilities"], dict(tools={}, resources={}))
        self.assertEqual(self.rpc("ping")["result"], {})
        self.assertEqual(len(self.rpc("tools/list")["result"]["tools"]), 5)
        self.assertEqual(self.rpc("tools/call", name="unknown")["error"]["code"], -32602)
        self.assertEqual(self.rpc("unknown")["error"]["code"], -32601)
        self.assertIn("error", self.rpc("tools/call", name="search_slopletter"))
        self.assertIn("error", self.rpc("tools/call", name="get_osint_signals", arguments={"limit": True}))

    def test_stdio(self):
        lines = ['{', '{"jsonrpc":"2.0","method":"notifications/initialized"}',
                 '{"jsonrpc":"2.0","method":"ping","id":"p"}']
        with patch("sys.stdin", io.StringIO("\n".join(lines))), patch("sys.stdout", io.StringIO()) as out:
            serve_stdio(self.server)
        error, ping = map(json.loads, out.getvalue().splitlines())
        self.assertEqual(error["error"]["code"], -32700)
        self.assertEqual(ping["id"], "p")

    def test_tools(self):
        latest = self.call("get_latest_briefing", lang="fr", level="practitioner")
        self.assertEqual(latest["stories"][0]["title"], "Démo")
        self.assertIn("briefing", latest)
        search = self.call("search_slopletter", query="atlas")
        for key in ("stories", "signals", "startups"):
            self.assertTrue(search[key], key)
        self.assertEqual(self.call("get_osint_signals", bucket="breakout")["signals"][0]["stars"], 700)
        self.assertEqual(self.call("get_yc_startups", batch="W25")["startups"][0]["name"], "Atlas")
        self.assertFalse(self.call("get_yc_startups", batch="S23")["startups"])
        comparison = self.call("compare_projects", project_a="Atlas", project_b="Missing")
        self.assertIn("Atlas", json.dumps(comparison))

    def test_optional_modules(self):
        try:
            import confrontation
            import osint_sources
        except ImportError:
            self.skipTest("Optional scout extensions absent")
        self.assertTrue(self.call("get_osint_signals", bucket="compound")["signals"])
        self.assertTrue(self.call("get_osint_signals", bucket="confrontation")["signals"])
        daily = self.call("get_latest_briefing", level="advanced")["briefing"]
        self.assertEqual(list(daily["by_level"]), ["advanced"])
        self.assertFalse(daily["osint_confrontation"])
        self.server.scout_path = self.scout.with_name("collector.db")
        db = sqlite3.connect(self.server.scout_path)
        self.addCleanup(db.close)
        with db:
            osint_sources.setup(db)
            db.execute("""INSERT INTO startups(id,name,batch,source,tags,one_liner)
                          VALUES ('1','Demo','W25','launch_hn','["AI"]','Sample')""")
        startup, = self.call("get_yc_startups", batch="W25")["startups"]
        self.assertEqual(startup["tags"], ["AI"])
        self.assertEqual(self.call("search_slopletter", query="sample")["startups"], [startup])

    def test_fallbacks(self):
        with patch.dict("sys.modules", {"confrontation": None, "osint_sources": None}):
            self.assertTrue(self.call("get_osint_signals")["signals"])
            self.assertTrue(self.call("compare_projects", project_a="Atlas", project_b="Other"))
            self.server.scout_path = self.scout.with_name("absent.db")
            result = self.call("get_yc_startups")
            self.assertEqual(result["startups"], [])
            self.assertTrue(result["note"])
            self.assertFalse(self.call("get_osint_signals")["signals"])
            self.assertFalse(self.server.scout_path.exists())

    def test_resources(self):
        resources = self.rpc("resources/list")["result"]["resources"]
        self.assertEqual(len(resources), 4)
        for resource in resources:
            uri = resource["uri"]
            item, = self.rpc("resources/read", uri=uri)["result"]["contents"]
            self.assertEqual(item["uri"], uri)
            self.assertIn("Atlas", item["text"])
        self.assertIn("error", self.rpc("resources/read", uri="file:///etc/passwd"))

    def test_discovery(self):
        for path, required in {
            "/llms.txt": ("python3 mcp_server.py", "/fr/feed.xml", "/en/stories/atlas"),
            "/llms-full.txt": ("Résumé", "Summary", "Vérifier", "Try it", "Breakout"),
            "/robots.txt": ("Allow: /", "Disallow: /desk", "/fr/confirm/", "/en/confirm/",
                            "/fr/unsubscribe/", "/en/unsubscribe/"),
            "/sitemap.xml": ("/fr/agents", "/en/sponsor", "/en/issues/1", "/fr/stories/atlas"),
        }.items():
            response = self.client.get(path)
            self.assertEqual(response.status_code, 200)
            text = response.get_data(as_text=True)
            self.check_public(text)
            for value in required:
                self.assertIn(value, text)
            if path.endswith(".xml"):
                ElementTree.fromstring(text)
                self.assertEqual(response.content_type, "application/xml; charset=utf-8")
            else:
                self.assertEqual(response.content_type, "text/plain; charset=utf-8")

    def test_api(self):
        for path, key in (("latest?lang=fr", "issue"), ("stories?q=demo&lang=fr&category=agents", "stories"),
                          ("signals?limit=1", "signals"), ("startups", "startups"), ("briefing", "briefing")):
            response = self.client.get("/api/v1/" + path)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["Access-Control-Allow-Origin"], "*")
            self.check_public(response.get_data(as_text=True))
            self.assertTrue(response.json[key])
        for arg in ("level=advanced", "category=models", "q=missing"):
            self.assertEqual(self.client.get("/api/v1/stories?" + arg).json["stories"], [])
        for arg in ("lang=es", "level=expert", "limit=-1", "limit=x"):
            self.assertEqual(self.client.get("/api/v1/stories?" + arg).status_code, 400)
        self.assertEqual(self.client.post("/api/v1/stories").status_code, 405)

    def test_jsonld(self):
        site = "https://example.org"
        self.assertIn("Periodical", build_jsonld("home", "en", site)["@type"])
        latest = self.client.get("/api/v1/latest").json
        story = build_jsonld("story", "en", site, story=latest["stories"][0])
        self.assertEqual(story["@type"], "NewsArticle")
        self.assertEqual(story["about"]["@type"], "SoftwareApplication")
        self.assertEqual(story["url"], site + "/en/stories/atlas")
        issue = build_jsonld("issue", "en", site, issue=latest["issue"])
        self.assertEqual(issue["@type"], "PublicationIssue")
        self.assertEqual(issue["name"], "One")
