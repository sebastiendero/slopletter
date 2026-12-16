import io
import json
import sqlite3
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import osint_sources as sources

NOW = 1735689600  # 2025-01-01 UTC
ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom">
<entry><id>http://arxiv.org/abs/123</id><title>New
model</title><published>2024-12-31T00:00:00Z</published>
<summary>Code (https://github.com/org/model). See https://huggingface.co/org/m.</summary>
</entry><entry><id>https://arxiv.org/abs/124</id><title>Theory</title>
<published>2024-12-01T00:00:00Z</published><summary>No links</summary></entry></feed>"""


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.yc = [
            {"name": "Older", "batch": "Summer 2024", "launched_at": NOW - 1},
            {
                "id": 8,
                "name": "New",
                "batch": "W25",
                "tags": ["AI"],
                "website": "https://new.example",
                "launched_at": NOW - 2,
            },
            {"name": "Incomplete", "tags": None},
            {},
        ]
        self.launch = {
            "objectID": "42",
            "title": "Launch HN: Bot (YC W25) – AI help",
            "url": "https://bot.example",
            "created_at_i": NOW,
            "story_text": 'Code <a href="https://github.com/a/b">here</a>',
        }
        self.show = {
            "objectID": "43",
            "title": "Show HN: Indie AI",
            "created_at_i": NOW - 10,
            "url": "https://github.com/org/indie",
        }
        self.repo = {
            "full_name": "org/agent",
            "html_url": "https://github.com/org/agent",
            "stargazers_count": 25,
            "created_at": "2024-12-18T00:00:00Z",
        }
        self.http = self.enterContext(
            patch("osint_sources.urlopen", side_effect=self.respond)
        )
        self.enterContext(patch("time.time", return_value=NOW))

    def respond(self, request, timeout):
        self.assertEqual(timeout, 10)
        self.assertTrue(request.get_header("User-agent"))
        parts = urlsplit(request.full_url)
        query = parse_qs(parts.query)
        if parts.hostname == "yc-oss.github.io":
            data = self.yc
        elif parts.hostname == "hn.algolia.com":
            hit = {"Launch HN AI": self.launch, "Show HN AI": self.show}[
                query["query"][0]
            ]
            data = {"hits": [hit, {"title": "Ask HN: AI", "objectID": "5"}]}
        elif parts.hostname == "export.arxiv.org":
            self.assertEqual(query["search_query"], ["cat:cs.AI OR cat:cs.LG"])
            return io.BytesIO(ATOM)
        elif parts.hostname == "api.github.com":
            self.assertIn("stars:>=25", query["q"][0])
            self.assertIn("created:>=2024-12-18", query["q"][0])
            data = {
                "items": [
                    self.repo,
                    dict(self.repo, stargazers_count=24),
                    dict(self.repo, created_at="2024-12-17T23:59:59Z"),
                ]
            }
        else:
            self.fail(parts.hostname)
        return io.BytesIO(json.dumps(data).encode())

    def test_setup_is_additive(self):
        self.db.execute("create table items(id integer)")
        sources.setup(self.db)
        sources.setup(self.db)
        for table in ("items", "startups", "osint_items"):
            self.assertEqual(self.db.execute(f"select * from {table}").fetchall(), [])

    def test_yc_orders_batches_before_limiting_and_handles_missing_fields(self):
        rows, error = sources.fetch_yc_ai_startups(NOW, limit=3)
        self.assertIsNone(error)
        self.assertEqual([x["name"] for x in rows], ["New", "Older", "Incomplete"])
        self.assertEqual(rows[0]["url"], "https://new.example")
        self.assertEqual(rows[-1]["tags"], [])

    def test_hn_extracts_site_repo_and_batch_and_includes_show(self):
        rows, error = sources.fetch_launch_hn_ai(NOW)
        self.assertIsNone(error)
        self.assertEqual([x["name"] for x in rows], ["Bot", "Indie AI"])
        self.assertEqual(rows[0]["batch"], "W25")
        self.assertEqual(rows[0]["url"], "https://bot.example")
        self.assertEqual(rows[0]["repo_url"], "https://github.com/a/b")
        self.assertEqual(rows[1]["repo_url"], "https://github.com/org/indie")

    def test_arxiv_links_and_no_code(self):
        rows, error = sources.fetch_arxiv_ai(NOW)
        self.assertIsNone(error)
        self.assertEqual(rows[0]["title"], "New model")
        self.assertEqual(
            rows[0]["meta"]["code_urls"],
            ["https://github.com/org/model", "https://huggingface.co/org/m"],
        )
        self.assertTrue(rows[0]["meta"]["paper_has_code"])
        self.assertFalse(rows[1]["meta"]["paper_has_code"])

    def test_github_age_and_stars_are_inclusive(self):
        rows, error = sources.fetch_github_emerging(NOW)
        self.assertIsNone(error)
        self.assertEqual([x["title"] for x in rows], ["org/agent"])
        self.assertEqual(rows[0]["meta"]["stars"], 25)

    def test_network_failures(self):
        self.http.side_effect = TimeoutError("offline")
        for fetch in (
            sources.fetch_yc_ai_startups,
            sources.fetch_launch_hn_ai,
            sources.fetch_arxiv_ai,
            sources.fetch_github_emerging,
        ):
            with self.subTest(fetch=fetch.__name__):
                rows, error = fetch(NOW)
                self.assertEqual(rows, [])
                self.assertIn("offline", error)

    def test_one_failed_feed_does_not_block_others(self):
        self.yc = None
        health = sources.collect_all(self.db, NOW)
        self.assertTrue(health["yc"]["error"])
        self.assertEqual(health["github_emerging"], {"count": 1, "error": None})
        self.assertEqual(len(sources.list_startups(self.db)), 2)

    def test_refresh_preserves_earliest_observation_and_updates_metadata(self):
        self.repo["created_at"] = "2024-12-19T00:00:00Z"
        for at in (NOW + 10, NOW, NOW + 20):
            self.repo["stargazers_count"] += 1
            sources.collect_all(self.db, at)
        for table in ("startups", "osint_items"):
            seen = self.db.execute(
                f"select distinct first_seen from {table}"
            ).fetchall()
            self.assertEqual(seen, [(NOW,)])
        self.assertEqual(len(sources.list_startups(self.db)), 5)
        self.assertEqual(
            [x["name"] for x in sources.list_startups(self.db, batch="W25")],
            ["Bot", "New"],
        )
        self.assertEqual(len(sources.list_startups(self.db, limit=1)), 1)
        recent = sources.list_osint_items(self.db, source="arxiv")
        self.assertEqual([x["title"] for x in recent], ["New model"])
        self.assertEqual(
            len(sources.list_osint_items(self.db, days=40, source="arxiv")), 2
        )
        repos = sources.list_osint_items(self.db, days=15, source="github_emerging")
        self.assertEqual([x["meta"]["stars"] for x in repos], [28])
        self.assertEqual(len(sources.list_osint_items(self.db, limit=1)), 1)
