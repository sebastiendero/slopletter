import sqlite3, unittest
from signals_repo import assess, snapshot, enrich, DAY
from scout import save, shortlist


class Signals(unittest.TestCase):
    def test_events(self):
        self.assertEqual(assess(99, 1, 80, True), "Watch")
        self.assertEqual(assess(100, 7, None, False), "Breakout")
        self.assertEqual(assess(500, 80, 50, False), "Trending")
        self.assertEqual(assess(12000, 500, None, False), "Watch")
        self.assertEqual(assess(5000, 90, None, True), "Release")
        self.assertEqual(assess(1000, 25, -20, False), "Watch")

    def test_social(self):
        now = 20 * DAY
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        topic = "https://github.com/acme/demo"
        save(db, "reddit", "https://reddit.com/x", "post", topic, now - 300, now)
        save(
            db,
            "hn",
            "https://news.ycombinator.com/item?id=9",
            "post",
            topic,
            now - 100,
            now,
        )
        data = dict(
            stargazers_count=700, created_at="1970-01-01T00:00:00Z", forks_count=8
        )
        snapshot(db, topic, data, now - DAY)
        first = enrich(db, shortlist(db, now), now - DAY)[0]
        self.assertIsNone(first["delta"])
        data.update(stargazers_count=764)
        snapshot(db, topic, data, now)
        item = enrich(db, shortlist(db, now), now)[0]
        self.assertEqual(
            (item["delta"], item["signal"], item["mentions"]), (64, "Trending", 2)
        )
        self.assertEqual(
            enrich(db, shortlist(db, now), now + 2 * DAY)[0]["signal"], "Stale"
        )
