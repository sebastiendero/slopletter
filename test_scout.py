import sqlite3
import unittest
from scout import canonical, free, save, shortlist, eligible, budget


class ScoutTest(unittest.TestCase):
    def test_identity(self):
        self.assertEqual(
            canonical("https://github.com/Foo/Test.git/?utm_source=a"),
            "https://github.com/foo/test",
        )
        self.assertNotEqual(
            canonical("https://github.com/foo/test/releases/tag/v2"),
            canonical("https://github.com/foo/test/releases/tag/v1"),
        )
        self.assertFalse(canonical("javascript:alert(1)"))

    def test_free_only(self):
        endpoint = "/free/x/search"
        row = dict(
            provider="sft",
            endpoint=endpoint,
            price={"type": "PER_CALL", "amount": {"value": 0, "currency": "USD"}},
        )
        self.assertTrue(free(row, endpoint))
        self.assertFalse(free(row, "/paid"))
        self.assertFalse(free({}, endpoint))
        row["price"]["amount"]["value"] = 0.01
        self.assertFalse(free(row, endpoint))

    def test_replay_and_confirmation(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        url = "https://github.com/foo/tool"
        for _ in range(2):
            save(db, "github", url, "foo/tool", "AI agent toolkit", 99000, 100000)
        save(
            db, "reddit", "https://reddit.com/r/abc", "New AI agent", url, 99500, 110000
        )
        save(db, "reddit", "https://reddit.com/r/old", "AI model", "", 1, 110000)
        picks = shortlist(db, 700000)
        self.assertEqual(len(picks), 1)
        self.assertEqual(picks[0]["first"], 100000)
        self.assertEqual(len(picks[0]["links"]), 2)
        self.assertFalse(shortlist(db, 810000))

    def test_filter(self):
        self.assertFalse(eligible("How to bake a cake"))
        self.assertTrue(eligible("New inference engine for LLMs"))

    def test_budget(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        for _ in range(20):
            self.assertTrue(budget(db, 100000))
        self.assertFalse(budget(db, 100000))
        self.assertTrue(budget(db, 104000))

    def test_text_only_show_hn(self):
        from unittest.mock import patch
        import scout

        with patch.object(
            scout,
            "get",
            return_value='{"hits":[{"title":"Show HN: new AI","objectID":"32","created_at_i":1}]}',
        ):
            self.assertEqual(
                list(scout.feed("hn", 0))[0][0],
                "https://news.ycombinator.com/item?id=32",
            )

    def test_safe_report(self):
        import scout

        self.assertNotIn("[", scout.clean("[test](https://bad) <script>"))
        self.assertNotIn("<", scout.clean("<script>"))

    def test_followup(self):
        from followup import topic_name

        self.assertEqual(
            topic_name("deepseek-ai/DeepSeek-V4.1-Flash-1214"),
            "DeepSeek V4.1 Flash 1214",
        )
        self.assertFalse(topic_name("evil/--help"))
        self.assertFalse(topic_name("evil/; rm"))
