import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

import editorial_writer as writer
import newsroom
import osint_sources
import scout
import signals_repo


NOW = 100 * scout.DAY - 60


class NewsroomTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.reports = Path(tmp.name) / "reports"
        reports = patch.object(newsroom, "REPORTS", self.reports)
        reports.start()
        self.addCleanup(reports.stop)
        for target in ("urllib.request.urlopen", "research_enricher.urlopen", "editorial_writer._call_llm"):
            guard = patch(target, side_effect=AssertionError("unexpected network"))
            mock = guard.start()
            self.addCleanup(guard.stop)
            self.addCleanup(mock.assert_not_called)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        scout.initialize(self.db)
        signals_repo.setup(self.db)
        osint_sources.setup(self.db)
        for name, description, stars in (
            ("freefall", "An AI speech toolkit for meetings", 2000),
            ("desk", "Desktop app for organizing AI notes", 210),
            ("agentjam", "An MCP framework for coding agents", 420),
            ("buzz", "An AI speech demo", 150),
        ):
            url = "https://github.com/acme/" + name
            scout.save(self.db, "github", url, name, description, NOW, NOW)
            self.db.execute("INSERT INTO repo_stats VALUES (?,?,?,?,?)",
                            (url, NOW, stars, NOW - scout.DAY, 12))
        self.db.execute("INSERT INTO startups VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        ("yc:1", "Tally", "W26", "AI invoicing for small shops",
                         "https://tally.example", "", "yc", "[]", NOW, NOW, 20))

    def meeting(self, caller=None):
        return newsroom.run_newsroom(self.db, now=NOW, fetch_live=False, llm_caller=caller)

    def check_edition(self, session):
        stories = session["edition"]["stories"]
        self.assertEqual([s["slot"] for s in stories], list(writer.SLOTS))
        self.assertEqual(len({s["slug"] for s in stories}), 4)
        for story in stories:
            for lang in ("fr", "en"):
                self.assertEqual(len(story[lang][2].split("\n\n")), 3)
                self.assertTrue(170 <= len(" ".join(story[lang]).split()) <= 260)

    def test_debate(self):
        pool = newsroom.gather_candidates(self.db, now=NOW, fetch_live=False)
        pitches = [dict(slug=c["slug"], slot=c["slot"], angle="Test portability",
                        why_now="New listing", evidence_summary="Scout") for c in pool]
        reviews = [dict(slug=p["slug"], verdict="KILL" if p["slug"] == "buzz" else "SHARPEN",
                        hype_risk="high", objections=["Empty wrapper" if p["slug"] == "buzz"
                                                      else "Check data export"],
                        must_mention=["No audited retention data"]) for p in pitches]
        briefs = [dict(slug=p["slug"], slot=p["slot"], assigned_angle="Exit costs",
                       mandatory_objections=[]) for p in pitches if p["slug"] != "buzz"]
        copy = {lang: ["The hidden cost of leaving", "summary " * 20,
                       "\n\n".join(["evidence " * 55] * 3), "Try exporting one file."]
                for lang in ("fr", "en")}
        caller = Mock(side_effect=[json.dumps(dict(pitches=pitches)), dict(challenges=reviews),
                                   dict(stories=briefs, title_fr="Partir", title_en="Leaving"),
                                   *[copy] * 4])
        session = self.meeting(caller)
        self.check_edition(session)
        prompts = [call.args[0] for call in caller.call_args_list]
        self.assertEqual(len(prompts), 7)
        for role, prompt in zip(["Pitcher", "Challenger", "Editor-in-Chief"] + ["Writer"] * 4, prompts):
            self.assertTrue(prompt.startswith("Agent: " + role))
            self.assertIn(newsroom.CHARTER, prompt)
        self.assertNotIn('"buzz"', prompts[2])
        for prompt in prompts[3:]:
            for text in ("Exit costs", "Check data export", "No audited retention data"):
                self.assertIn(text, prompt)
        self.assertEqual(session["edition"]["title_en"], "Leaving")
        for story in session["edition"]["stories"]:
            self.assertEqual(story["en"], copy["en"])
            self.assertNotEqual(story["slug"], "buzz")
        minutes = newsroom.render_newsroom_minutes(session)
        for text in ("**KILL** `buzz`", "Empty wrapper", "Check data export", "No audited retention data"):
            self.assertIn(text, minutes)

    def test_offline(self):
        session = self.meeting(lambda _: None)
        self.check_edition(session)
        self.assertEqual(session, self.meeting())
        self.assertIn("Single source", newsroom.render_newsroom_minutes(session))
        self.assertIn("License unverified", newsroom.render_newsroom_minutes(session))

    def test_bad_responses(self):
        for bad in ("{", RuntimeError("unavailable"), {"stories": [None], "title_en": 1}):
            with self.subTest(bad=bad):
                caller = Mock(side_effect=[None, bad, bad, bad, None, None, None])
                self.check_edition(self.meeting(caller))
                self.assertEqual(caller.call_count, 7)

    def test_minutes(self):
        session = self.meeting()
        md = newsroom.render_newsroom_minutes(session)
        self.assertTrue(md.startswith("# Newsroom — " + session["date"]))
        for heading in ("Candidates considered", "Challenger verdicts", "Final stories"):
            self.assertIn("\n## " + heading, md)
        self.assertEqual(md.count("\n### "), 4)
        self.assertEqual(md, (self.reports / f"newsroom-{session['date']}.md").read_text())

    def test_critique(self):
        copy = {lang: ["A useful tool for teams", "summary " * 20,
                       "\n\n".join(["word " * 55] * 3), "Try exporting one file."]
                for lang in ("fr", "en")}
        self.assertTrue(newsroom.critique_story(copy, {}))
        for index, value in [(0, "Test raw-slug on your desktop"), (2, "short"),
                             (2, copy["en"][2] + " https://example.com")]:
            altered = copy["en"].copy()
            altered[index] = value
            self.assertFalse(newsroom.critique_story(dict(copy, en=altered), {"slug": "raw-slug"}))

    def test_exclusions_and_empty_pool(self):
        pool = newsroom.gather_candidates(self.db, {"freefall"}, NOW, limit=2, fetch_live=False)
        self.assertEqual(len(pool), 2)
        self.assertNotIn("freefall", [c["slug"] for c in pool])
        self.db.execute("DELETE FROM startups")
        self.db.execute("DELETE FROM items")
        self.assertEqual(self.meeting()["edition"]["stories"], [])

    def test_strict_mode_drops_killed_and_refuses_canned_fallback(self):
        # Offline caller returns None -> strict mode must NOT publish canned fallback stories
        session = newsroom.run_newsroom(self.db, now=NOW, fetch_live=False, strict=True)
        self.assertEqual(session["edition"]["stories"], [])
        # Even when Editor gets pitches, KILL verdicts are never resurrected in strict mode
        pitches = [{"slug": "a", "slot": "morning_signal", "angle": "x"}]
        challenges = [{"slug": "a", "verdict": "KILL", "objections": ["slop"], "must_mention": []}]
        decision = newsroom.agent_editor_in_chief(pitches, challenges, lambda p: None, strict=True)
        self.assertEqual(decision["stories"], [])


if __name__ == "__main__":
    unittest.main()
