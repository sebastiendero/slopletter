import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, call, patch

import broadcast_resend as broadcast


class BroadcastTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.snapshot = Path(directory.name) / "daily_issue.json"
        self.db = Path(directory.name) / "letter.db"
        self.story = dict(slug="demo", project="Demo", section="apps",
                          url="https://example.org", level="beginner",
                          fr=["Titre", "Résumé", "Corps", "Essai"],
                          en=["Title", "Summary", "Body", "Try it"])
        self.issue = dict(date="2026-12-17", title_fr="À lire", title_en="Today",
                          stories=[self.story])
        self.snapshot.write_text(json.dumps(self.issue))
        self.contacts = [dict(email="a@example.org", lang="fr", level="advanced"),
                         dict(email="b@example.org", lang="en", level="all")]
        self.api = Mock()
        self.api.sign_token.side_effect = lambda email, *args, **kw: "token-" + email[0]
        self.client = self.api.ResendClient.from_env.return_value
        self.client.list_active_contacts.return_value = self.contacts
        self.enterContext(patch.dict(sys.modules, {"resend_client": self.api}))

    def test_snapshot_preferred(self):
        self.assertEqual(broadcast.load_latest_edition(self.snapshot, self.db),
                         dict(self.issue, issue_id=2))
        self.assertFalse(self.db.exists())

    def test_latest_sqlite_issue_in_editorial_order(self):
        db = sqlite3.connect(self.db)
        try:
            db.executescript(Path(__file__).with_name("schema.sql").read_text())
            for slug in ("first", "second"):
                db.execute("INSERT INTO stories VALUES (?,?,?,?,?,?,?,?)",
                           (slug, "Demo", "apps", self.story["url"], 0,
                            json.dumps(self.story["fr"]), json.dumps(self.story["en"]),
                            self.issue["date"]))
            db.executescript("""
                INSERT INTO issues VALUES (1,'Hier','Yesterday','first','2026-12-16');
                INSERT INTO issues VALUES (3,'À lire','Today','second,first','2026-12-17');
            """)
        finally:
            db.close()
        self.snapshot.unlink()
        edition = broadcast.load_latest_edition(self.snapshot, self.db)
        self.assertEqual(edition["issue_id"], 3)
        self.assertEqual(edition["title_en"], "Today")
        self.assertEqual([s["slug"] for s in edition["stories"]], ["second", "first"])
        self.assertEqual(edition["stories"][0]["fr"], self.story["fr"])
        self.assertIn("level", edition["stories"][0])

    def test_personalized_bilingual_messages(self):
        sponsor = dict(name="Sponsor FR", tagline="Bonjour", body="Annonce",
                       cta="Voir", url="https://example.org/ad")
        messages = broadcast.build_messages(dict(self.issue, issue_id=7), self.contacts,
                                            "https://slopletter.com/", "secret", {"fr": sponsor})
        self.assertEqual(len(messages), 2)
        for contact, message in zip(self.contacts, messages):
            email, lang = contact["email"], contact["lang"]
            url = f"https://slopletter.com/{lang}/unsubscribe/token-{email[0]}"
            self.assertEqual(message["to"], [email])
            self.assertIn(self.issue["title_" + lang], message["subject"])
            self.assertEqual(message["headers"], {
                "List-Unsubscribe": f"<{url}>",
                "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
            })
            for body in (message["text"], message["html"]):
                self.assertIn(url, body)
                self.assertIn(f"/{lang}/issues/7", body)
                self.assertIn(self.story[lang][2], body)
                self.assertEqual("Sponsor FR" in body, lang == "fr")
        self.assertEqual(self.api.sign_token.call_args_list, [
            call(c["email"], c["lang"], c["level"], "secret",
                 action="unsubscribe", ttl_seconds=None) for c in self.contacts
        ])

    def test_missing_key_skips_before_loading_edition(self):
        self.api.ResendClient.from_env.return_value = None
        self.assertEqual(broadcast.run_broadcast(False, daily_json_path=self.db),
                         dict(status="skipped", reason="RESEND_API_KEY not configured", count=0))

    def test_default_dry_run(self):
        result = broadcast.run_broadcast(signing_secret="secret", daily_json_path=self.snapshot)
        self.assertEqual(result, dict(status="dry_run", recipients=2, sent=0, dry_run=True,
                                      date=self.issue["date"]))
        self.assertEqual(self.api.sign_token.call_count, 2)
        self.client.send_batch.assert_not_called()

    def test_explicit_send(self):
        result = broadcast.run_broadcast(False, client=self.client, signing_secret="secret",
                                         daily_json_path=self.snapshot)
        self.assertEqual(result, dict(status="sent", recipients=2, sent=2, dry_run=False,
                                      date=self.issue["date"]))
        self.client.send_batch.assert_called_once()
        messages, = self.client.send_batch.call_args.args
        self.assertEqual([m["to"] for m in messages], [[c["email"]] for c in self.contacts])

    def test_no_signing_secret_blocks_send(self):
        with patch.dict("os.environ", {"EMAIL_SIGNING_SECRET": ""}):
            with self.assertRaisesRegex(ValueError, "EMAIL_SIGNING_SECRET"):
                broadcast.run_broadcast(False, client=self.client, daily_json_path=self.snapshot)
        self.client.send_batch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
