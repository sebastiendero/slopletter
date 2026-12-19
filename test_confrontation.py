import json
import sqlite3
import unittest

import scout
import signals_repo
from confrontation import (
    build_daily_briefing,
    classify_level,
    compare_topics,
    confront_leads,
    detect_compound_signals,
    render_briefing_markdown,
)

NOW = 100 * scout.DAY
REPO = "https://github.com/acme/atlas"
HN = "https://news.ycombinator.com/item?id=1"


class ConfrontationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        scout.initialize(self.db)

    def save(self, src, url, title, body=""):
        scout.save(self.db, src, url, title, body, NOW, NOW)

    def repo(self, url=REPO, stars=1400, authors=6, age=2, release=False):
        signals_repo.setup(self.db)
        self.save("github", url, url.split("/")[-1], "AI developer SDK")
        self.db.execute(
            "insert into repo_stats values (?,?,?,?,?)",
            (url, NOW, stars, NOW - age * scout.DAY, 37),
        )
        self.db.execute(
            "insert into repo_events values (?,?,?,?,?,?,?)",
            (
                url,
                NOW if release else 0,
                "v2",
                url + "/releases/tag/v2",
                authors,
                48,
                NOW,
            ),
        )

    def test_cross_check_without_optional_tables(self):
        self.repo()
        self.save("hn", HN, "Switching from Foo", REPO)
        self.save(
            "reddit", "https://reddit.com/post", "Test", REPO + "/releases/tag/v1"
        )
        (lead,) = confront_leads(self.db, NOW)
        self.assertEqual(lead["source_families"], ["github", "hn", "reddit"])
        self.assertEqual(lead["verdict"], "high_conviction")
        self.assertEqual(
            lead["compound_signals"], ["breakout_plus_buzz", "switching_chatter", "cross_world_buzz"]
        )
        self.assertIn("HN", lead["confrontation_note"])
        for key in ("hype_score", "substance_score"):
            self.assertTrue(0 <= lead[key] <= 100)

    def test_thin_evidence(self):
        self.repo(authors=1)
        self.save("hn", HN, "Discussion", REPO)
        (lead,) = confront_leads(self.db, NOW)
        self.assertEqual(lead["verdict"], "hype_watch")
        self.assertIn("1 contributor", lead["confrontation_note"])
        self.assertIsNone(build_daily_briefing(self.db, NOW)["morning_signal"])

    def test_release_and_comparison(self):
        self.repo()
        other = "https://github.com/acme/atlas-pro"
        self.repo(other, 8400, 20, 365, True)
        self.save("x", "https://x.com/post", "v2", other)
        result = compare_topics(self.db, "Atlas", "atlas-pro", NOW)
        self.assertEqual(result["a"]["stars"], 1400)
        self.assertEqual(result["b"]["forks"], 37)
        self.assertEqual(result["b"]["contributors"], 20)
        self.assertEqual(result["b"]["verdict"], "established_mover")
        self.assertIn("release_plus_buzz", result["b"]["compound_signals"])
        self.assertTrue(result["key_differences"])
        self.assertIsNone(compare_topics(self.db, REPO, "missing", NOW)["b"])

    def test_optional_feeds(self):
        self.repo()
        self.db.execute(
            "create table startups(name, source, url, github_url, published)"
        )
        self.db.execute(
            "insert into startups values ('Atlas','yc','https://yc.com/a',?,?)",
            (REPO, NOW),
        )
        self.db.execute(
            "create table osint_items(source,url,title,snippet,topic,published)"
        )
        self.db.execute(
            "insert into osint_items values ('reddit','https://reddit.com/p',"
            "'Atlas','Alternative to Foo',?,?)",
            (REPO, NOW),
        )
        self.db.execute(
            "insert into osint_items values ('x','https://x.com/p','Old','',?,0)",
            (REPO,),
        )
        (lead,) = confront_leads(self.db, NOW)
        self.assertEqual(lead["source_families"], ["github", "reddit", "yc"])
        self.assertIn("startup_with_traction", lead["compound_signals"])
        self.assertIn("switching_chatter", lead["compound_signals"])
        self.assertEqual(build_daily_briefing(self.db, NOW)["stats"]["startups"], 1)

    def test_paper_and_launch(self):
        hf = "https://huggingface.co/acme/model"
        self.save("huggingface", hf, "Model")
        self.save("arxiv", "https://arxiv.org/abs/123", "Model paper", hf)
        self.save("hn", HN, "Launch HN: Model", hf)
        (lead,) = confront_leads(self.db, NOW)
        self.assertEqual(
            lead["compound_signals"], ["paper_to_code", "startup_with_traction", "cross_world_buzz"]
        )
        self.assertIsNone(lead["stars"])
        self.assertEqual(lead["level"], "advanced")
        self.assertEqual(detect_compound_signals([lead]), [lead])

    def test_levels(self):
        for level, titles in {
            "beginner": [
                "Ollama",
                "Open WebUI",
                "No-code GUI",
                "LocalGPT",
                "starter kit",
            ],
            "practitioner": ["MCP server", "coding agent", "RAG eval workflow", "SDK"],
            "advanced": ["CUDA kernels", "MLX", "vLLM", "fine-tuning", "quantization"],
        }.items():
            for title in titles:
                with self.subTest(title=title):
                    result = classify_level({"title": title})
                    self.assertEqual(result["level"], level)
                    self.assertTrue(result["reason"])
        self.assertEqual(classify_level({"title": "Ollama"})["maturity"], "established")

    def test_briefing(self):
        self.repo()
        self.save("hn", HN, "Discussion", REPO)
        briefing = build_daily_briefing(self.db, NOW)
        json.dumps(briefing)
        self.assertEqual(briefing["edition_time"], "06:00")
        self.assertEqual(briefing["stats"]["scanned_items"], 2)
        self.assertEqual(briefing["stats"]["compound_signals"], 1)
        self.assertEqual(briefing["stats"]["confrontations"], 1)
        self.assertEqual(briefing["morning_signal"]["topic"], REPO)
        for group in ("breakouts_and_startups", "osint_confrontation"):
            self.assertEqual(briefing[group][0]["topic"], REPO)
        self.assertEqual(len(briefing["by_level"]["practitioner"]), 1)
        for lang, heading in (("en", "Morning signal"), ("fr", "Signal du matin")):
            md = render_briefing_markdown(briefing, lang)
            self.assertIn(heading, md)
            self.assertIn("06:00", md)
            self.assertIn(REPO, md)

    def test_collector_metadata_and_cross_source_priority(self):
        paper = "https://arxiv.org/abs/123"
        self.save("arxiv", paper, "Atlas paper")
        for index in range(4):
            self.save("reddit", f"https://reddit.com/{index}", "Switching from Foo")
        self.db.execute(
            "create table osint_items(url,source,title,summary,topic,category,published,first_seen,meta)"
        )
        self.db.executemany(
            "insert into osint_items values (?,?,?,?,?,?,?,?,?)",
            [
                (
                    paper,
                    "arxiv",
                    "Atlas paper",
                    "Research",
                    REPO,
                    "paper",
                    NOW,
                    NOW,
                    json.dumps({"code_urls": [REPO]}),
                ),
                (
                    REPO,
                    "github_emerging",
                    "Atlas",
                    "SDK",
                    REPO,
                    "repo",
                    NOW,
                    NOW,
                    json.dumps({"stars": 125}),
                ),
            ],
        )
        briefing = build_daily_briefing(self.db, NOW)
        top = briefing["osint_confrontation"][0]
        self.assertEqual(top["topic"], REPO)
        self.assertEqual(top["compound_signals"], ["paper_to_code"])
        self.assertEqual(top["signal"], "Breakout")
        self.assertEqual(len(briefing["by_level"]["advanced"]), 1)
        self.assertEqual(len(briefing["by_level"]["practitioner"]), 3)
        self.assertEqual(len(briefing["osint_confrontation"]), 3)

    def test_empty(self):
        briefing = build_daily_briefing(self.db, NOW)
        self.assertIsNone(briefing["morning_signal"])
        self.assertEqual(briefing["stats"]["scanned_items"], 0)
        self.assertIn("06:00", render_briefing_markdown(briefing))

    def test_gem_velocity_forks_and_age(self):
        for name, stars, delta, age in [
            ("absolute", 3000, 25, 45), ("relative", 120, 20, 10),
            ("forks", 370, 0, 10), ("old", 370, 30, 46),
            ("small", 79, 30, 1), ("giant", 150000, 0, 365),
        ]:
            url = REPO + "-" + name
            self.repo(url, stars=stars, age=age)
            if name != "forks":
                self.db.execute("UPDATE repo_stats SET forks=0 WHERE topic=?", (url,))
            self.db.execute("INSERT INTO repo_stats VALUES (?,?,?,?,?)",
                            (url, NOW - scout.DAY, stars - delta, NOW - age * scout.DAY, 0))
        leads = confront_leads(self.db, NOW)
        gems = [g for g in leads if "hidden_gem" in g["compound_signals"]]
        self.assertEqual({g["title"] for g in gems}, {"atlas-absolute", "atlas-relative", "atlas-forks"})
        giant = next(g for g in leads if g["title"] == "atlas-giant")
        self.assertGreater(gems[-1]["substance_score"], giant["substance_score"])

    def test_note_switching_is_topic_specific(self):
        self.repo()
        self.db.execute("CREATE TABLE community_notes(topic, quote)")
        self.db.execute("INSERT INTO community_notes VALUES (?,?)", (REPO + "-other", "ditched"))
        self.assertNotIn("switching_chatter", confront_leads(self.db, NOW)[0]["compound_signals"])
        for quote in ("Ditched Foo", "moved away from Foo", "runs on 8GB", "better than Foo"):
            self.db.execute("UPDATE community_notes SET topic=?, quote=?", (REPO, quote))
            self.assertIn("switching_chatter", confront_leads(self.db, NOW)[0]["compound_signals"])

    def test_cross_world_normalizes_aliases(self):
        self.repo()
        self.db.execute("DELETE FROM repo_events")
        self.db.execute("CREATE TABLE osint_items(source,url,topic,published)")
        for source in ("monid_reddit", "reddit_rss", "monid_x"):
            self.db.execute("INSERT INTO osint_items VALUES (?,?,?,?)",
                            (source, "https://example.org/" + source, REPO, NOW))
            lead, = confront_leads(self.db, NOW)
            if source != "monid_x":
                self.assertNotIn("cross_world_buzz", lead["compound_signals"])
                before = lead["substance_score"]
        self.assertEqual(lead["source_families"], ["github", "reddit", "x"])
        self.assertIn("cross_world_buzz", lead["compound_signals"])
        self.assertGreater(lead["substance_score"], before + 12)

    def test_list_penalty(self):
        self.repo()
        self.repo("https://github.com/acme/awesome-atlas")
        tool, links = confront_leads(self.db, NOW)
        self.assertEqual(tool["topic"], REPO)
        self.assertEqual(tool["substance_score"] - links["substance_score"], 18)
