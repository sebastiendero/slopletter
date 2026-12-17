import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from flask import Flask, g, request

import osint_sources
import scout
import signals_repo
from radar_ui import register_radar


class RadarTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "scout.db"
        app = Flask(__name__)
        app.testing = True

        @app.context_processor
        def common():
            g.lang = request.view_args["lang"]
            return dict(base="/" + g.lang, t=lambda fr, en: fr if g.lang == "fr" else en)

        register_radar(app, lambda: self.path)
        self.client = app.test_client()

    def get(self, url):
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.get_data(as_text=True)

    def seed(self):
        now = int(time.time())
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        signals_repo.setup(db)
        osint_sources.setup(db)
        for name in ("ollama", "vllm", "atlas"):
            repo = "https://github.com/acme/" + name
            scout.save(db, "github", repo, name, "SDK", now, now)
        db.execute("INSERT INTO repo_stats VALUES (?,?,?,?,?)",
                   (repo, now, 1400, now - 2 * scout.DAY, 37))
        scout.save(db, "hn", "https://news.ycombinator.com/item?id=23", "Discussion", repo, now, now)
        db.execute("CREATE TABLE community_notes(topic, quote, author, url)")
        db.execute("INSERT INTO community_notes VALUES (?,?,?,?)",
                   (repo, "<script>alert(1)</script>", "Dev", "javascript:alert(1)"))
        db.execute("""INSERT INTO startups(id,name,one_liner,url,source,tags,first_seen)
                      VALUES ('1','A & B','Desktop app','https://example.org','yc','[]',?)""", (now,))
        db.commit()

    def test_missing_and_empty(self):
        self.assertIn("Aucun signal", self.get("/fr/radar"))
        self.assertIn("unavailable", self.get("/en/compare?a=a&b=b"))
        self.assertFalse(self.path.exists())
        self.path.touch()
        self.assertIn("No signals", self.get("/en/radar"))
        self.assertIn("No match", self.get("/en/compare?a=a&b=b"))

    def test_levels_and_filters(self):
        self.seed()
        self.assertIn("Débutant", self.get("/fr/radar"))
        for level, name in (("beginner", "ollama"), ("practitioner", "atlas"), ("advanced", "vllm")):
            html = self.get("/en/radar?level=" + level)
            for project in ("ollama", "atlas", "vllm"):
                self.assertEqual(f"<h2>{project}</h2>" in html, project == name)
        for kind in ("compound", "breakout"):
            html = self.get("/en/radar?filter=" + kind)
            self.assertIn("<h2>atlas</h2>", html)
            self.assertNotIn("<h2>ollama</h2>", html)
            self.assertIn("No signals", self.get(f"/en/radar?filter={kind}&level=advanced"))
        html = self.get("/en/radar?filter=startups&level=beginner")
        self.assertIn("A &amp; B", html)
        self.assertNotIn("<h2>atlas</h2>", html)
        self.assertIn("No signals", self.get("/en/radar?filter=startups&level=advanced"))

    def test_compare(self):
        html = self.get("/en/compare")
        self.assertIn("/en/compare?a=ollama&amp;b=llama.cpp", html)
        self.assertNotIn("<table", html)
        self.seed()
        html = self.get("/en/compare?a=ollama&b=atlas")
        self.assertIn("1400", html)
        self.assertIn("Beginner", html)
        self.assertIn("Practitioner", html)
        self.assertIn("No match for", self.get("/en/compare?a=atlas&b=absent"))
        self.assertIn("Étoiles", self.get("/fr/compare?a=ollama&b=atlas"))

    def test_escaping(self):
        self.seed()
        radar = self.get("/en/radar")
        self.assertIn("&lt;script&gt;", radar)
        self.assertNotIn("javascript:", radar)
        compare = self.get("/en/compare?a=%22%3E%3Cscript%3E&b=atlas")
        self.assertIn("&#34;&gt;&lt;script&gt;", compare)
        self.assertNotIn("<script>", radar + compare)
