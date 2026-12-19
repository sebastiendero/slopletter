import json
import sqlite3
import unittest
from unittest.mock import patch

import monid_osint as m


NOW = 1735689600
PROJECT = "https://github.com/org/tool"
POST = "https://x.com/a/status/1"


class Fake:
    def __init__(self):
        self.inspections = []
        self.calls = []
        self.amount = {"currency": "USD", "value": 0}
        self.cost = 0
        self.status = "COMPLETED"
        self.outputs = {}

    def __call__(self, argv):
        key = argv[3], argv[5]
        if argv[1] == "inspect":
            self.inspections.append(key)
            return {"price": {"amount": self.amount}}
        self.calls.append((key, argv[7:-1], json.loads(argv[-1])))
        output = self.outputs.get(key, {})
        if isinstance(output, Exception):
            raise output
        return dict(status=self.status, billing={"reportedCost": {"value": self.cost}}, output=output)


class MonidTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.fake = Fake()

    def test_price(self):
        for amount in ({}, {"value": 0}, {"currency": "EUR", "value": 0},
                       {"currency": "USD", "value": False}, {"currency": "USD", "value": .01}):
            self.fake.amount = amount
            run = m.FreeRun(self.fake)
            self.assertEqual(m.fetch_x_ai_gems(NOW, run), [])
            self.assertTrue(run.errors)
        self.assertFalse(self.fake.calls)
        with self.assertRaises(ValueError):
            m.FreeRun(self.fake).request(("sft", "/paid"))

    def test_billing_and_status(self):
        self.fake.outputs[m.X] = {"posts": [{"url": POST}]}
        self.fake.cost = .01
        result = m.collect_monid_free(self.db, NOW, self.fake)
        self.assertEqual(result["calls_used"], 1)
        self.assertTrue(result["errors"])
        self.assertFalse(any(result["counts"].values()))
        self.fake.cost = 0
        self.fake.status = "PENDING"
        self.assertEqual(m.fetch_x_ai_gems(NOW, self.fake), [])

    def test_cap_and_cache(self):
        result = m.collect_monid_free(self.db, NOW, self.fake, max_calls=2)
        self.assertEqual(result["calls_used"], 2)
        self.assertEqual(len(self.fake.calls), 2)
        self.assertEqual(self.fake.inspections, [m.X])
        for _, flags, params in self.fake.calls:
            self.assertEqual(flags, ["--wait", "-i"])
            self.assertIn("after:2024-12-31", params["query"])
            self.assertNotIn("since:", params["query"])

    @patch("monid_osint.subprocess.run")
    def test_unavailable(self, cli):
        with patch("monid_osint.shutil.which", return_value=None):
            self.assertEqual(m.collect_monid_free(self.db), dict(
                skipped=True, reason="monid_unavailable", counts={}, errors=[]))
        with patch.dict(m.os.environ, MONID_API_KEY=""), patch("monid_osint.shutil.which", return_value="monid"):
            self.assertTrue(m.collect_monid_free(self.db)["skipped"])
        cli.assert_not_called()

    def test_feeds_and_notes(self):
        self.fake.outputs = {
            m.X: {"posts": [{"url": POST, "text": "Try https://github.com/Org/Tool.git/tree/main"}]},
            m.REPLIES: {"replies": [{"url": POST + "2", "author": "private", "text": "a" * 400}]},
            m.SUB: {"posts": [{"url": "https://reddit.com/r/ai/1", "title": "AI",
                               "text": "github.com/Org/Tool?utm_source=test"}]},
            m.REDDIT: {"posts": [{"url": "https://reddit.com/r/ai/2",
                                  "text": "https://huggingface.co/team/model/tree/main"}]},
            m.SEARCH: {"results": [{"url": "https://tool.ai", "title": "Launch", "snippet": "New"}]},
        }
        result = m.collect_monid_free(self.db, NOW, self.fake)
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["calls_used"], 12)
        self.assertCountEqual(self.fake.inspections, m.FREE - {m.FETCH})
        for key, flags, params in self.fake.calls:
            self.assertEqual(flags, ["--wait", "--query" if key == m.SEARCH else "-i"])
        self.assertCountEqual(self.db.execute("SELECT source,topic FROM osint_items").fetchall(), [
            ("monid_x", PROJECT), ("monid_reddit", PROJECT),
            ("monid_reddit", "https://huggingface.co/team/model"), ("monid_web", "https://tool.ai")])
        self.assertEqual(self.db.execute("SELECT * FROM community_notes").fetchall(),
                         [(PROJECT, "monid_x", "", "a" * 280, POST + "2", NOW)])

    def test_isolation(self):
        self.fake.outputs = {m.X: TimeoutError(), m.SEARCH: [{"url": "https://tool.ai"}]}
        result = m.collect_monid_free(self.db, NOW, self.fake)
        self.assertTrue(result["errors"])
        self.assertEqual(result["counts"]["monid_web"], 1)

    def test_pages(self):
        urls = [f"https://example.org/{i}" for i in range(11)]
        self.fake.outputs[m.FETCH] = {"pages": [
            {"url": url, "markdown": "<p>Facts</p>" + "x" * 4000} for url in urls]}
        unsafe = ["https://localhost", "https://127.0.0.1", "http://example.org", "https://a@b.org"]
        pages = m.fetch_pages_markdown(urls + unsafe, runner=self.fake)
        self.assertEqual([p["urls"] for _, _, p in self.fake.calls], [urls[:10], urls[10:]])
        self.assertEqual(set(pages), set(urls))
        self.assertEqual(pages[urls[0]], "Facts\n" + "x" * 3494)
        self.fake.outputs[m.FETCH] = TimeoutError()
        self.assertEqual(m.fetch_pages_markdown(urls, runner=self.fake), {})


if __name__ == "__main__":
    unittest.main()
