import sqlite3
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from editorial_cards import extract_story_card_meta, render_editorial_art, render_story_svg


URL = "https://github.com/Team/Example/"
STORY = dict(project="Example", url=URL, title="Try it", category="Agents",
             level_label="Builder", body="", summary="", test="")


class CardTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "scout #1.db"

    def test_missing_and_partial_database(self):
        meta = extract_story_card_meta(STORY, self.path)
        self.assertFalse(self.path.exists())
        self.assertEqual(meta, dict(read_minutes=1, stars=None, forks=None,
                                    batch="", release_tag="", license="À vérifier",
                                    verdict_code="watch", verdict_label="À surveiller",
                                    sources=[("Example", URL)]))
        self.path.touch()
        en = extract_story_card_meta(STORY, self.path, "en")
        self.assertEqual((en["license"], en["verdict_label"]), ("Unverified", "Watchlist"))

    def test_reading_time_and_license_scope(self):
        story = dict(STORY, title="MIT " * 120, test="GPL-3.0 " * 120,
                     summary="word " * 120, body="word " * 120)
        meta = extract_story_card_meta(story)
        self.assertEqual(meta["read_minutes"], 3)
        self.assertEqual(meta["license"], "À vérifier")

    def test_license(self):
        for text, expected, code in [
            ("MIT-licensed", "MIT", "test_now"),
            ("Apache 2.0", "Apache-2.0", "test_now"),
            ("BSD-3-Clause", "BSD-3-Clause", "test_now"),
            ("AGPLv3", "AGPL-3.0", "watch"),
            ("GPL-3.0", "GPL-3.0", "watch"),
            ("COMMIT", "Unverified", "watch"),
            ("MIT and GPL-3.0", "Unverified", "watch"),
        ]:
            with self.subTest(text=text):
                meta = extract_story_card_meta(dict(STORY, summary=text), lang="en")
                self.assertEqual((meta["license"], meta["verdict_code"]), (expected, code))
                if code == "test_now":
                    self.assertEqual(meta["verdict_label"], "Worth testing")

    def test_sources_and_latest_snapshot(self):
        key = URL.lower().rstrip("/")
        release = key + "/releases/tag/v2"
        hn = "https://news.ycombinator.com/item?id=123"
        reddit = "https://www.reddit.com/r/demo/comments/123"
        paper = "https://arxiv.org/abs/1234.56789"
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE repo_stats(topic, at, stars, forks);
            CREATE TABLE repo_events(topic, tag, link);
            CREATE TABLE startups(repo_url, url, batch);
            CREATE TABLE items(topic, url);
            CREATE TABLE osint_items(topic, url);
        """)
        db.executemany("INSERT INTO repo_stats VALUES (?,?,?,?)",
                       [(key, 2, 5000, 0), (URL, 1, 21, 12), ("other", 3, 10, 4)])
        db.execute("INSERT INTO repo_events VALUES (?, 'v2', ?)", (key, release))
        db.execute("INSERT INTO startups VALUES (?, NULL, 'W25')", (key,))
        db.executemany("INSERT INTO items VALUES (?,?)",
                       [(key, hn), (key, reddit), ("other", hn + "4"), (key, "javascript:alert(1)")])
        db.executemany("INSERT INTO osint_items VALUES (?,?)", [(URL, hn + "/"), (key, paper)])
        db.commit()
        meta = extract_story_card_meta(STORY, self.path, "en")
        self.assertEqual((meta["stars"], meta["forks"], meta["release_tag"], meta["batch"]),
                         (5000, 0, "v2", "W25"))
        self.assertEqual(meta["verdict_label"], "Established")
        self.assertEqual(meta["sources"], [("Example", URL), ("Release notes", release),
                                           ("Hacker News", hn), ("Reddit", reddit), ("arXiv", paper)])
        for term in ("immaturité", "très précoce", "unproven", "early"):
            meta = extract_story_card_meta(dict(STORY, body=term), self.path)
            self.assertEqual(meta["verdict_label"], "Très précoce")

    def test_thresholds(self):
        db = sqlite3.connect(self.path)
        self.addCleanup(db.close)
        db.execute("CREATE TABLE repo_stats(topic, at, stars, forks)")
        for n, label in [(0, "Très précoce"), (199, "Très précoce"), (200, "À tester"),
                         (4999, "À tester"), (5000, "Valeur sûre")]:
            db.execute("INSERT INTO repo_stats VALUES (?,?,?,NULL)", (URL, n, n))
            db.commit()
            meta = extract_story_card_meta(dict(STORY, body="sous MIT"), self.path)
            self.assertEqual(meta["verdict_label"], label)
            self.assertIsNone(meta["forks"])

    def test_svg(self):
        story = dict(STORY, project='A & B "<script/>"', summary="\x00<evil/>",
                     title="W" * 200, category="</text><script/>")
        svg = render_story_svg(story, extract_story_card_meta(story))
        root = ET.fromstring(svg)
        self.assertEqual(root.get("viewBox"), "0 0 1200 630")
        self.assertIn(story["project"], "".join(root.itertext()))
        self.assertIn("À surveiller", svg)
        self.assertIn("&quot;&lt;script/&gt;&quot;", svg)
        self.assertNotIn("<script", svg)
        self.assertNotRegex(svg.lower(), "stars|étoiles|à vérifier")
        self.assertIn("…", svg)

    def test_english_artwork(self):
        story = dict(STORY, body="MIT-licensed")
        meta = extract_story_card_meta(story, lang="en")
        meta["stars"] = 0
        svg = render_story_svg(story, meta, "en")
        ET.fromstring(svg)
        for field in ("License MIT", "0 stars", "1 min read", "Agents · Builder"):
            self.assertIn(field, svg)

    def test_text_free_editorial_art(self):
        for section in ("voice", "agents", "models", "apps"):
            story = dict(STORY, slug=f"demo-{section}", section=section, title="Never Repeat This")
            svg = render_editorial_art(story)
            root = ET.fromstring(svg)
            self.assertEqual(root.get("viewBox"), "0 0 1200 675")
            self.assertNotIn("<text", svg)
            self.assertNotIn("Never Repeat This", svg)


if __name__ == "__main__":
    unittest.main()
