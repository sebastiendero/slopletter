import json
import sqlite3
import unittest
from pathlib import Path
from unittest.mock import patch

import draft_edition as drafts
import scout

NOW = 100 * scout.DAY


def lead(name):
    return dict(title=name, topic=f"https://github.com/acme/{name.lower()}",
                source_families=["github"], level="beginner")


class DraftTests(unittest.TestCase):
    def setUp(self):
        self.letter = sqlite3.connect(":memory:")
        self.scout = sqlite3.connect(":memory:")
        self.addCleanup(self.letter.close)
        self.addCleanup(self.scout.close)
        self.letter.executescript(Path(__file__).with_name("schema.sql").read_text())
        scout.initialize(self.scout)

    def test_slugify(self):
        self.assertEqual(drafts.slugify("  Déjà vu / A_B! "), "deja-vu-a-b")
        for value in ("", "🔥", "a" * 59 + " b", "東京"):
            slug = drafts.slugify(value)
            self.assertRegex(slug, r"^[a-z0-9-]{1,60}$")
            self.assertFalse(slug.endswith("-"))
            self.assertEqual(slug, drafts.slugify(value))

    def test_section(self):
        for item, category in [
            (dict(title="Voice agent"), "voice"),
            (dict(body="MCP server for coding agents"), "agents"),
            (dict(title="Desktop app for LLMs"), "apps"),
            (dict(source_families=["hf"]), "models"),
            (dict(body="Quantized weights"), "models"),
            ({}, "apps"),
        ]:
            with self.subTest(item=item):
                self.assertEqual(drafts.infer_section(item), category)

    def test_evidence_and_proposed_checks(self):
        item = dict(lead("Atlas"), stars=17, source_families=["github", "arxiv"],
                    confrontation_note="One sampled author.", compound_signals=["paper_to_code"])
        story = drafts.draft_from_lead(item)
        self.assertEqual(story["source_note"], item["confrontation_note"])
        for lang in ("fr", "en"):
            copy = story[lang]
            self.assertEqual(len(copy), 4)
            self.assertTrue(all(isinstance(s, str) and s.strip() for s in copy))
            self.assertIn("17★", copy[1])
            self.assertIn("GitHub", copy[1])
            self.assertIn("arXiv", copy[1])
            self.assertIn("code", copy[2])
            self.assertNotRegex(" ".join(copy).lower(), r"we tested|nous avons testé|\d+%")
        self.assertIn("Aucun essai", story["fr"][2])
        self.assertIn("No editorial testing", story["en"][2])
        self.assertIn("One sampled author.", story["en"][2])
        self.assertIn("Rerun", story["en"][3])
        self.assertNotIn("★", drafts.draft_from_lead(lead("Thin"))["fr"][1])

    def test_real_briefing_and_crud(self):
        url = "https://github.com/acme/atlas"
        scout.save(self.scout, "github", url, "acme/Atlas", "AI voice", NOW, NOW)
        self.letter.row_factory = sqlite3.Row
        result = drafts.generate_daily_drafts(self.letter, self.scout, NOW)
        self.assertEqual(result["created"], ["atlas"])
        row = drafts.get_draft(self.letter, "atlas")
        self.assertEqual(drafts.list_drafts(self.letter), [row])
        self.assertEqual(row["status"], "draft")
        self.assertEqual(row["created"], NOW)
        self.assertEqual(row["url"], url)
        self.assertIn("Aucune confirmation externe", row["fr"][2])
        self.assertTrue(drafts.delete_draft(self.letter, "atlas"))
        self.assertFalse(drafts.delete_draft(self.letter, "atlas"))
        self.assertIsNone(drafts.get_draft(self.letter, "atlas"))
        self.assertEqual(drafts.list_drafts(self.letter), [])

    @patch("confrontation.build_daily_briefing")
    def test_rank_skip_backfill_and_preserve(self, build):
        build.return_value = dict(
            morning_signal=lead("First"),
            osint_confrontation=[lead("First"), lead("Live"), lead("Second")],
            breakouts_and_startups=[lead("Third")],
            by_level={"beginner": [lead("Fourth"), lead("Fifth")]},
        )
        self.letter.execute("INSERT INTO stories(slug) VALUES ('live')")
        result = drafts.generate_daily_drafts(self.letter, self.scout, NOW, limit=4)
        build.assert_called_once_with(self.scout, NOW)
        self.assertEqual(result["created"], ["first", "second", "third", "fourth"])
        self.assertEqual(result["skipped"], ["live"])
        for lang in ("fr", "en"):
            self.assertIn("First", result["suggested_issue_" + lang])
        self.assertEqual(self.letter.execute("SELECT count(*) FROM issues").fetchone()[0], 0)
        self.assertIsNone(drafts.get_draft(self.letter, "live"))
        edited = ["Edited", "summary", "body", "check"]
        self.letter.execute("UPDATE drafts SET en=? WHERE slug='first'", (json.dumps(edited),))
        again = drafts.generate_daily_drafts(self.letter, self.scout, NOW + 1)
        self.assertEqual(again["created"], ["fifth"])
        self.assertEqual(drafts.get_draft(self.letter, "first")["en"], edited)
        self.assertEqual(drafts.list_drafts(self.letter)[0]["slug"], "fifth")

    def test_empty(self):
        result = drafts.generate_daily_drafts(self.letter, self.scout, NOW)
        self.assertEqual(result["created"], [])
        self.assertEqual(result["suggested_issue_en"], "")
        self.assertEqual(drafts.list_drafts(self.letter), [])


if __name__ == "__main__":
    unittest.main()
