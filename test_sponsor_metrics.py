import sqlite3
import unittest
from tempfile import TemporaryDirectory
from pathlib import Path

import sponsor_metrics as metrics
import sponsors


class SponsorMetricsTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.db = sqlite3.connect(Path(directory) / "letter.db")
        self.addCleanup(self.db.close)
        sponsors.setup(self.db)
        metrics.setup(self.db)
        self.url = "https://example.org/ad"
        self.sid = sponsors.create_sponsor(self.db, "Example", *(["copy"] * 6), self.url)
        self.db.commit()

    def test_setup_only_stores_aggregates(self):
        metrics.record_impression(self.db, self.sid, count=3, day="2026-12-01")
        metrics.setup(self.db)
        columns = self.db.execute("pragma table_info(sponsor_events)").fetchall()
        self.assertEqual([c[1] for c in columns],
                         ["sponsor_id", "day", "channel", "impressions", "clicks"])
        self.assertEqual([c[5] for c in columns], [1, 2, 3, 0, 0])
        self.assertEqual(self.db.execute("select * from sponsor_events").fetchone(),
                         (self.sid, "2026-12-01", "web", 3, 0))
        self.db.rollback()
        self.assertEqual(self.db.execute("select count(*) from sponsor_events").fetchone()[0], 0)

    def test_upserts_and_redirect(self):
        for _ in range(2):
            self.assertEqual(metrics.record_click(self.db, self.sid), self.url)
        metrics.record_impression(self.db, self.sid)
        metrics.record_impression(self.db, self.sid, count=10)
        rows = self.db.execute("select channel, impressions, clicks from sponsor_events")
        self.assertEqual(rows.fetchall(), [("web", 11, 2)])

    def test_missing_or_insecure_destination(self):
        self.assertIsNone(metrics.record_click(self.db, 999))
        self.assertIsNone(metrics.campaign_report(self.db, 999))
        self.db.execute("update sponsors set url='http://example.org'")
        self.assertIsNone(metrics.record_click(self.db, self.sid))
        self.assertEqual(self.db.execute("select * from sponsor_events").fetchall(), [])

    def test_invalid_inputs(self):
        for record in (metrics.record_click, metrics.record_impression):
            with self.assertRaises(ValueError):
                record(self.db, self.sid, "other")
            with self.assertRaises(ValueError):
                record(self.db, self.sid, day="reader@example.org")
        for count in (0, -1, 1.5, "1"):
            with self.assertRaises(ValueError):
                metrics.record_impression(self.db, self.sid, count=count)
        self.assertEqual(self.db.execute("select * from sponsor_events").fetchall(), [])

    def test_campaign_report(self):
        other = sponsors.create_sponsor(self.db, "Other", *(["copy"] * 6), self.url,
                                        slot_type="classified", active=False)
        metrics.record_click(self.db, other, "api")
        first, last = "2026-12-01", "2026-12-02"
        metrics.record_impression(self.db, self.sid, "email", 4, last)
        metrics.record_impression(self.db, self.sid, "email", 1, first)
        metrics.record_impression(self.db, self.sid, "mcp", 1, first)
        metrics.record_click(self.db, self.sid, "email", first)
        report = metrics.campaign_report(self.db, self.sid)
        self.assertEqual(report, {
            "sponsor_id": self.sid, "name": "Example", "url": self.url,
            "slot_type": "primary", "active": True, "total_impressions": 6,
            "total_clicks": 1, "ctr_pct": 16.67,
            "by_channel": {
                "email": {"impressions": 5, "clicks": 1, "ctr_pct": 20.0},
                "mcp": {"impressions": 1, "clicks": 0, "ctr_pct": 0.0},
            },
            "by_day": [
                {"day": first, "impressions": 2, "clicks": 1, "ctr_pct": 50.0},
                {"day": last, "impressions": 4, "clicks": 0, "ctr_pct": 0.0},
            ],
        })
        newest, oldest = metrics.campaign_report(self.db)
        self.assertEqual(oldest, report)
        self.assertEqual(newest["sponsor_id"], other)
        self.assertFalse(newest["active"])
        self.assertEqual(newest["slot_type"], "classified")
        self.assertEqual(newest["ctr_pct"], 0.0)

    def test_render_report_text(self):
        report = metrics.campaign_report(self.db, self.sid)
        self.assertEqual(report["by_day"], [])
        self.assertEqual(report["by_channel"], {})
        self.assertIn("0.00% CTR", metrics.render_report_text(report))
        metrics.record_impression(self.db, self.sid, "email", 10, "2026-12-01")
        metrics.record_click(self.db, self.sid, "email", "2026-12-01")
        text = metrics.render_report_text(metrics.campaign_report(self.db, self.sid))
        for snippet in ("Slop Letter Sponsor Report", "Example", "1 click, 10 impressions",
                        "10.00% CTR", "email", "2026-12-01"):
            self.assertIn(snippet, text)


if __name__ == "__main__":
    unittest.main()
