import sqlite3
import unittest

import traffic


class TrafficTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        traffic.setup(self.db)

    def tearDown(self):
        self.db.close()

    def test_classification_and_token_redaction(self):
        self.assertEqual(
            traffic.classify_request("/mcp", "Cursor/1.0")["kind"],
            "mcp_agent",
        )
        self.assertEqual(
            traffic.classify_request("/llms.txt", "Mozilla/5.0")["kind"],
            "geo_api",
        )
        ai = traffic.classify_request("/en/stories/freefall", "Mozilla/5.0 (compatible; ClaudeBot/1.0)")
        self.assertEqual(ai["kind"], "ai_crawler")
        self.assertEqual(ai["agent"], "ClaudeBot")
        web = traffic.classify_request(
            "/fr/confirm/super-secret-token-123",
            "Mozilla/5.0",
            referrer="https://www.linkedin.com/feed/",
            utm_source="LinkedIn_Post",
        )
        self.assertEqual(web["path"], "/fr/confirm/:token")
        self.assertEqual(web["source"], "linkedin_post")

    def test_record_hit_and_summary(self):
        with self.db:
            self.assertIsNone(traffic.record_hit(self.db, "/static/site.css"))
            self.assertIsNone(traffic.record_hit(self.db, "/healthz"))
            traffic.record_hit(self.db, "/fr/", "Mozilla/5.0", referrer="https://news.ycombinator.com/")
            traffic.record_hit(self.db, "/fr/", "Mozilla/5.0", referrer="https://news.ycombinator.com/")
            traffic.record_hit(self.db, "/mcp", "ClaudeDesktop/1.0")
            traffic.record_hit(self.db, "/en/stories/freefall", "PerplexityBot/1.0")
        rep = traffic.summary(self.db, days=7)
        self.assertEqual(rep["total_hits"], 4)
        self.assertEqual(rep["by_kind"]["web"], 2)
        self.assertEqual(rep["by_kind"]["mcp_agent"], 1)
        self.assertEqual(rep["by_kind"]["ai_crawler"], 1)
        self.assertEqual(rep["top_sources"][0]["source"], "news.ycombinator.com")
        self.assertIn("PerplexityBot", {a["agent"] for a in rep["ai_agents"]})


if __name__ == "__main__":
    unittest.main()
