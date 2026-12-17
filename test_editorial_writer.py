import io
import json
import sqlite3
import sys
import unittest
from unittest.mock import patch

import editorial_writer as writer
import osint_sources
import scout
import signals_repo


NOW = 100 * scout.DAY - 60
LEAD = dict(title="icdm2026_feature_selection", topic="https://github.com/acme/select",
            stars=451, contributors=2, source_families=["github", "hn"], slot="deep_dive")
DOSSIER = dict(description="A model for selecting features in noisy datasets", license="Apache-2.0",
               release_tag="v1.2", community_quotes=[{"quote": "Runs on my laptop"}])


class EditorialTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        scout.initialize(self.db)
        signals_repo.setup(self.db)
        osint_sources.setup(self.db)
        guard = patch("urllib.request.urlopen", side_effect=AssertionError("unexpected network"))
        self.network = guard.start()
        self.addCleanup(guard.stop)
        self.addCleanup(self.network.assert_not_called)

    def repo(self, name, description, stars):
        url = "https://github.com/acme/" + name
        scout.save(self.db, "github", url, name, description, NOW, NOW)
        self.db.execute("INSERT INTO repo_stats VALUES (?,?,?,?,?)",
                        (url, NOW, stars, NOW - scout.DAY, 12))

    def seed(self):
        self.repo("freefall", "An AI speech toolkit for meetings", 2000)
        self.repo("desk", "Desktop app for organizing AI notes", 210)
        self.repo("agentjam", "An MCP framework for coding agents", 420)
        self.db.execute("INSERT INTO startups VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        ("yc:1", "Tally", "W26", "AI invoicing for small shops",
                         "https://tally.example", "", "yc", "[]", NOW, NOW, 20))
        for i in range(5):
            scout.save(self.db, "arxiv", f"https://arxiv.org/abs/2601.1234{i}",
                       f"icdm2026_feature_{i}", "AI model weights", NOW, NOW)

    def test_select_and_exclude(self):
        self.seed()
        picks = writer.select_balanced_edition(self.db, now=NOW)
        self.assertEqual([p["slot"] for p in picks], list(writer.SLOTS))
        self.assertEqual([p["slug"] for p in picks], ["freefall", "tally", "desk", "agentjam"])
        self.assertEqual(len({p["url"] for p in picks}), 4)
        picks = writer.select_balanced_edition(self.db, {"Freefall", "tally"}, NOW)
        self.assertEqual({p["slug"] for p in picks}, {"agentjam", "desk"})
        self.assertFalse(any("arxiv.org" in p["url"] for p in picks))

    def test_reassign_only_beginner(self):
        self.seed()
        self.db.execute("UPDATE repo_stats SET stars=5000 WHERE topic LIKE '%/desk'")
        picks = writer.select_balanced_edition(self.db, now=NOW)
        self.assertEqual(len(picks), 4)
        self.assertEqual(picks[2]["slug"], "desk")

    def test_papers_only(self):
        self.seed()
        self.db.execute("DELETE FROM startups")
        self.db.execute("DELETE FROM items WHERE source!='arxiv'")
        self.assertEqual(writer.select_balanced_edition(self.db, now=NOW), [])

    def test_fallback(self):
        with patch.dict("os.environ", {}, clear=True):
            story = writer.write_aktionnaire_story(LEAD, DOSSIER)
        for lang in ("fr", "en"):
            title, hook, body, test = story[lang]
            self.assertNotIn("_", title)
            self.assertEqual(len(body.split("\n\n")), 3)
            self.assertGreaterEqual(len(body.split()), 130)
            self.assertTrue(170 <= len(" ".join(story[lang]).split()) <= 260)
            self.assertTrue(18 <= len(hook.split()) <= 35)
            for fact in ("Apache-2.0", "451", DOSSIER["description"], "Runs on my laptop", "v1.2"):
                self.assertIn(fact, body)
            self.assertIn("minutes", test)

    def test_long_dossier_keeps_word_budget(self):
        rich = dict(DOSSIER, description="model " * 120, release_notes="update " * 80,
                    community_quotes=["experience " * 60])
        for slot in writer.SLOTS:
            story = writer.write_aktionnaire_story(dict(LEAD, slot=slot), rich, lambda p: None)
            for lang in ("fr", "en"):
                self.assertTrue(170 <= len(" ".join(story[lang]).split()) <= 260)
                self.assertEqual(len(story[lang][2].split("\n\n")), 3)

    def test_llm(self):
        fallback = writer.write_aktionnaire_story(LEAD, DOSSIER, lambda p: None)
        copy = {lang: fallback[lang].copy() for lang in ("fr", "en")}
        copy["en"][0] = "A smarter shortlist for noisy datasets"
        accepted = writer.write_aktionnaire_story(LEAD, DOSSIER, lambda p: json.dumps(copy))
        self.assertEqual(accepted["en"], copy["en"])
        for bad in ("not json", {"en": [], "fr": copy["fr"]},
                    dict(copy, en=copy["en"][:3]), dict(copy, en=copy["en"][:3] + [" "]),
                    dict(copy, en=copy["en"][:3] + ["Try https://invented.example"])):
            self.assertEqual(writer.write_aktionnaire_story(LEAD, DOSSIER, lambda p: bad), fallback)

    def test_provider_envelopes(self):
        story = writer.write_aktionnaire_story(LEAD, DOSSIER, lambda p: None)
        copy = {lang: story[lang] for lang in ("fr", "en")}
        raw = json.dumps(copy)
        for key, envelope in (
            ("GEMINI_API_KEY", {"candidates": [{"content": {"parts": [{"text": raw}]}}]}),
            ("OPENAI_API_KEY", {"choices": [{"message": {"content": raw}}]}),
            ("ANTHROPIC_API_KEY", {"content": [{"text": raw}]}),
        ):
            with self.subTest(key=key), patch.dict("os.environ", {key: "test"}, clear=True):
                response = io.BytesIO(json.dumps(envelope).encode())
                with patch("urllib.request.urlopen", return_value=response):
                    self.assertEqual(writer._call_llm("test"), copy)
                with patch("urllib.request.urlopen", side_effect=TimeoutError):
                    self.assertEqual(writer.write_aktionnaire_story(LEAD, DOSSIER), story)

    def test_shared_startup_repository(self):
        self.seed()
        self.db.execute("UPDATE startups SET repo_url='https://github.com/acme/freefall'")
        picks = writer.select_balanced_edition(self.db, now=NOW)
        self.assertEqual(len([g for g in picks if g["slug"] == "freefall"]), 1)
        picks = writer.select_balanced_edition(self.db, {"tally"}, NOW)
        self.assertFalse(any(g["slug"] == "freefall" for g in picks))

    def test_edition_offline(self):
        self.seed()
        edition = writer.compose_aktionnaire_edition(self.db, now=NOW, fetch_live=False,
                                                    llm_caller=lambda p: None)
        self.assertEqual(edition["date"], "1970-04-11")
        self.assertEqual(len(edition["stories"]), 4)
        self.assertIn("W26", edition["stories"][1]["fr"][2])
        self.assertIn("Tally", edition["title_en"])
        self.assertIn("2 signaux", edition["title_fr"])
        with patch.dict(sys.modules, {"research_enricher": None}):
            self.assertEqual(writer.compose_aktionnaire_edition(self.db, now=NOW, fetch_live=False),
                             edition)

    def test_openrouter_free_fallback(self):
        copy = {"fr": ["t", "s", "a\n\nb\n\nc", "x"], "en": ["t", "s", "a\n\nb\n\nc", "x"]}
        fenced = "```json\n" + json.dumps(copy) + "\n```"
        ok_resp = io.BytesIO(json.dumps({"choices": [{"message": {"content": fenced}}]}).encode())
        with patch.dict("os.environ", {"OPENROUTER_API_KEY": "sk-or-test"}, clear=True):
            with patch("urllib.request.urlopen", side_effect=[TimeoutError("429"), ok_resp]) as mocked:
                self.assertEqual(writer._call_llm("test"), copy)
                self.assertEqual(mocked.call_count, 2)
                first_body = json.loads(mocked.call_args_list[0].args[0].data)
                second_body = json.loads(mocked.call_args_list[1].args[0].data)
                self.assertEqual(first_body["model"], "openrouter/free")
                self.assertTrue(second_body["model"].endswith(":free"))


if __name__ == "__main__":
    unittest.main()
