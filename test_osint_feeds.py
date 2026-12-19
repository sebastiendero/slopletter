import io
import json
import sqlite3
import unittest
from unittest.mock import patch

import osint_feeds as feeds

NOW = 1735689600
REPO = "https://github.com/org/model"
HN = "https://news.ycombinator.com/item?id="
ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
<title>Model release</title><link rel="self" href="https://example.org/feed"/>
<link href="https://www.reddit.com/r/demo/comments/xyz"/>
<published>2025-01-01T00:00:00Z</published>
<content type="html">&lt;a href="https://www.reddit.com/u/dev"&gt;dev&lt;/a&gt;
&lt;a href="https://github.com/org/model"&gt;code&lt;/a&gt;</content>
</entry></feed>"""
RSS = b"""<rss version="2.0"><channel><item><title>Research</title>
<link>https://lab.example/research</link><description>Results</description>
<pubDate>Wed, 01 Jan 2025 00:00:00 GMT</pubDate></item></channel></rss>"""


class FeedTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.paper = dict(id="2501.00001", title="Model", summary="Results",
                          upvotes=21, githubRepo=REPO, publishedAt="2025-01-01T00:00:00Z")
        self.enterContext(patch("osint_feeds.urlopen", side_effect=self.respond))

    def respond(self, request, timeout):
        self.assertEqual(timeout, 10)
        self.assertEqual(request.get_header("User-agent"), "SlopLetterScout/0.2")
        url = request.full_url
        if url in ("https://bad.example", "https://hn.algolia.com/api/v1/items/43"):
            raise OSError("down")
        if url.endswith("/hot.rss") or url == "https://atom.example":
            return io.BytesIO(ATOM)
        if url == "https://huggingface.co/api/daily_papers":
            data = [{"paper": self.paper}, {"paper": {"id": "123", "title": "Theory"}}]
        elif url == "https://huggingface.co/api/trending?limit=25":
            data = {"recentlyTrending": [
                {"repoType": "model", "repoData": {"name": "org/model", "likes": 42,
                    "downloads": 123, "pipeline_tag": "text-generation",
                    "createdAt": "2025-01-01T00:00:00Z"}},
                {"repoType": "dataset", "repoData": {"name": "org/data"}},
                {"repoType": "space", "repoData": {"name": "org/demo"}},
            ]}
        elif url == "https://lobste.rs/t/ai.json":
            data = [{"title": "Atlas", "url": REPO, "tags": ["ai", "dev"],
                     "score": 17, "comment_count": 4, "comments_url": "https://lobste.rs/s/a"},
                    {"title": "Discussion", "comments_url": "https://lobste.rs/s/b"}]
        elif url == "https://hn.algolia.com/api/v1/items/42":
            comment = dict(author="dev", created_at_i=NOW,
                           text="<p>Tested &amp; measured</p><b>" + "x" * 300 + "</b>")
            data = {"children": [{"id": 8, "text": "Short", "children": [dict(comment, id=7)]}]
                    + [dict(comment, id=i) for i in range(10, 14)]}
        else:
            return io.BytesIO(RSS)
        return io.BytesIO(json.dumps(data).encode())

    def test_reddit_uses_external_code_link(self):
        rows, error = feeds.fetch_reddit_rss(NOW, ("demo",))
        self.assertIsNone(error)
        row, = rows
        self.assertEqual((row["source"], row["category"], row["published"]),
                         ("reddit", "demo", NOW))
        self.assertEqual(row["url"], "https://www.reddit.com/r/demo/comments/xyz")
        self.assertEqual(row["topic"], REPO)
        self.assertEqual(row["title"], "Model release")

    def test_paper_urls_and_code(self):
        rows, error = feeds.fetch_hf_daily_papers(NOW)
        self.assertIsNone(error)
        paper, theory = rows
        self.assertEqual(paper["url"], "https://huggingface.co/papers/2501.00001")
        self.assertEqual(paper["meta"]["arxiv_url"], "https://arxiv.org/abs/2501.00001")
        self.assertEqual(paper["meta"]["upvotes"], 21)
        self.assertTrue(paper["meta"]["paper_has_code"])
        self.assertEqual(paper["topic"], REPO)
        self.assertFalse(theory["meta"]["paper_has_code"])

    def test_lab_outage_preserves_rss_and_atom(self):
        rows, error = feeds.fetch_ai_lab_feeds(NOW, {
            "one": "https://rss.example", "offline": "https://bad.example",
            "two": "https://atom.example"})
        self.assertIn("offline", error)
        self.assertEqual([(r["title"], r["published"]) for r in rows],
                         [("Research", NOW), ("Model release", NOW)])
        self.assertEqual(rows[0]["summary"], "Results")

    def test_scout_story_comments(self):
        self.assertEqual(feeds.list_community_notes(self.db), [])
        self.db.execute("CREATE TABLE items(source,url,topic,published)")
        self.db.execute("INSERT INTO items VALUES ('hn',?,?,?)", (HN + "42", REPO, NOW))
        feeds.setup(self.db)
        rows, error = feeds.fetch_hn_comments(self.db, NOW)
        self.assertIsNone(error)
        self.assertEqual([r["url"] for r in rows], [HN + str(i) for i in (10, 11, 12)])
        self.assertEqual(rows[0]["quote"], ("Tested & measured " + "x" * 300)[:280])
        self.assertEqual(rows[0]["topic"], REPO)

    def test_repeated_collection_updates_items_and_notes(self):
        feeds.setup(self.db)
        self.db.execute("INSERT INTO osint_items(url,source,topic,published,meta) "
                        "VALUES (?, 'launch_hn', ?, ?, '{}')", (HN + "42", REPO, NOW))
        first = feeds.collect_extended(self.db, NOW)
        self.paper["upvotes"] = 33
        self.assertEqual(feeds.collect_extended(self.db, NOW + 100), first)
        self.assertEqual(set(first), {"reddit", "hf_papers", "ai_labs", "hn_comments",
                                      "hf_trending", "lobsters", "engineer_blogs"})
        self.assertTrue(all(v["count"] and not v["error"] for v in first.values()), first)
        notes = feeds.list_community_notes(self.db, REPO)
        self.assertEqual(len(notes), 3)
        self.assertEqual(notes[0]["author"], "dev")
        self.assertEqual(feeds.list_community_notes(self.db, "other"), [])
        papers = self.db.execute("SELECT first_seen,meta FROM osint_items "
                                 "WHERE source='hf_papers' ORDER BY url").fetchall()
        self.assertEqual(len(papers), 2)
        self.assertEqual(papers[1][0], NOW)
        self.assertEqual(json.loads(papers[1][1])["upvotes"], 33)

    def test_metadata_story_survives_another_story_outage(self):
        feeds.setup(self.db)
        self.db.executemany(
            "INSERT INTO osint_items(url,source,topic,published,meta) VALUES (?,?,?,?,?)",
            [
                ("https://bad.example/story", "launch_hn", "bad", NOW, '{"objectID":43}'),
                ("https://example.org", "other", REPO, NOW - 1, '{"objectID":"42"}'),
            ],
        )
        rows, error = feeds.fetch_hn_comments(self.db, NOW)
        self.assertIn("43", error)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0]["topic"], REPO)

    def test_trending_models_spaces(self):
        rows, error = feeds.fetch_hf_trending_models_spaces(NOW + 42)
        self.assertIsNone(error)
        model, space = rows
        self.assertEqual(model["url"], "https://huggingface.co/org/model")
        self.assertEqual(model["published"], NOW)
        self.assertEqual(model["summary"], "42 likes · 123 downloads · text-generation")
        self.assertEqual(space["topic"], "https://huggingface.co/spaces/org/demo")

    def test_trending_raw_and_fallback(self):
        raw = b'[{"id":"org/model"}]'
        for responses in ([raw], [OSError("down"), raw], [b'{}', raw]):
            with patch.object(feeds, "_get", side_effect=responses) as get:
                rows, error = feeds.fetch_hf_trending_models_spaces(NOW, 1)
                self.assertIsNone(error)
                self.assertEqual(rows[0]["title"], "org/model")
                self.assertEqual(get.call_count, len(responses))
                if len(responses) == 2:
                    get.assert_called_with("https://huggingface.co/api/models?sort=trendingScore&direction=-1&limit=1")

    def test_lobsters_topics(self):
        rows, error = feeds.fetch_lobsters_ai(NOW)
        self.assertIsNone(error)
        article, discussion = rows
        self.assertEqual(article["topic"], REPO)
        self.assertEqual(article["meta"]["comments_url"], "https://lobste.rs/s/a")
        self.assertEqual(article["summary"], "ai, dev · score 17 · 4 comments")
        self.assertEqual(discussion["topic"], "https://lobste.rs/s/b")

    def test_blogs_and_collector_isolation(self):
        rows, error = feeds.fetch_engineer_blogs(NOW, {
            "offline": "https://bad.example", "atom": "https://atom.example",
            "rss": "https://rss.example"})
        self.assertIn("offline", error)
        self.assertEqual([r["category"] for r in rows], ["atom", "rss"])
        self.assertTrue(all(r["source"] == "engineer_blogs" for r in rows))
        with patch.object(feeds, "fetch_lobsters_ai", side_effect=RuntimeError("down")):
            health = feeds.collect_extended(self.db, NOW)
        self.assertEqual(health["lobsters"], {"count": 0, "error": "down"})
        self.assertEqual(health["engineer_blogs"]["count"], 5)
        self.assertEqual(health["hf_trending"]["count"], 2)
