import json
import re
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from flask import Flask, g, request

import scout
import signals_repo
from start_guide import register_start_guide


class StartGuideTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "scout.db"
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE stories(slug, level, fr, en)")
        for level in ("beginner", "practitioner", "advanced"):
            db.execute("INSERT INTO stories VALUES (?,?,?,?)",
                       (level, level, "Lire " + level, "Read " + level))

        def stories(conn, lang):
            return {slug: dict(slug=slug, level=level, title=fr if lang == "fr" else en)
                    for slug, level, fr, en in conn.execute("SELECT * FROM stories")}

        app = Flask(__name__)
        app.testing = True

        @app.before_request
        def prepare():
            g.db = db
            g.lang = request.view_args["lang"]

        @app.context_processor
        def common():
            return dict(base="/" + g.lang, t=lambda fr, en: fr if g.lang == "fr" else en)

        register_start_guide(app, stories, lambda: self.path)
        self.client = app.test_client()

    def guide(self, lang):
        response = self.client.get(f"/{lang}/start")
        self.assertEqual(response.status_code, 200)
        return response.get_data(as_text=True)

    def test_localized_tracks_and_schema(self):
        for lang, labels in (("fr", ("Débutant", "Builder", "Expert")),
                             ("en", ("Beginner", "Practitioner", "Advanced"))):
            with self.subTest(lang=lang):
                html = self.guide(lang)
                for level, label in zip(("beginner", "practitioner", "advanced"), labels):
                    section = html.split(f'<section id="{level}">')[1].split("</section>")[0]
                    self.assertIn(f"<h2>{label}</h2>", section)
                    self.assertIn(f'/{lang}/stories/{level}', section)
                    self.assertIn(f'/{lang}/articles?level={level}', section)
                    self.assertIn(("Lire " if lang == "fr" else "Read ") + level, section)
                self.assertEqual(html.count('id="newsletter"'), 1)
                self.assertIn(f'action="/{lang}/subscribe"', html)
                schema = json.loads(re.search(
                    r'<script type="application/ld\+json">(.*?)</script>', html, re.S
                ).group(1))
                self.assertEqual(schema["@type"], "CollectionPage")
                self.assertEqual(schema["inLanguage"], lang)
                self.assertEqual(len(schema["hasPart"]), 3)

    def test_missing_or_empty_scout(self):
        self.assertNotIn("Projects to watch", self.guide("en"))
        self.assertFalse(self.path.exists())
        self.path.touch()
        self.assertNotIn("Projets à suivre", self.guide("fr"))

    def test_only_three_corroborated_picks(self):
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        signals_repo.setup(db)
        now = int(time.time())
        for i in range(5):
            repo = f"https://github.com/acme/project{i}"
            scout.save(db, "github", repo, f"project{i}", "SDK", now, now)
            db.execute("INSERT INTO repo_stats VALUES (?,?,?,?,?)",
                       (repo, now, 1400, now - 2 * scout.DAY, 37))
            db.execute("INSERT INTO repo_events VALUES (?,?,?,?,?,?,?)",
                       (repo, 0, "v2", repo + "/releases/tag/v2", 6, 48, now))
            if i:
                scout.save(db, "hn", f"https://news.ycombinator.com/item?id={i}",
                           "Discussion", repo, now, now)
        db.commit()
        html = self.guide("en")
        self.assertEqual(html.count('/en/compare?a='), 3)
        self.assertNotIn("project0", html)
