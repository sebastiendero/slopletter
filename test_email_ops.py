import sqlite3
import tempfile
import unittest
from pathlib import Path

import email_ops as ops


BASE = "https://slopletter.com"
REMOVE = BASE + "/en/unsubscribe/abc"
EMAIL = "reader@example.org"


class RenderingTests(unittest.TestCase):
    def test_headers(self):
        self.assertEqual(ops.one_click_headers(REMOVE), {
            "List-Unsubscribe": f"<{REMOVE}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        })

    def test_issue(self):
        story = dict(slug="demo", title="<script>", summary="A & B",
                     body="First\n\nSecond", category="AI", level_label="Expert",
                     test="Run it", project="Example", url="https://example.org")
        partner = dict(name="<Brand>", tagline="Hello", body="Offer",
                       cta="Try", url="https://example.org/?a=1&b=2")
        for lang, online, test, label in [
            ("en", "Read online", "What to test", "Partner"),
            ("fr", "Lire en ligne", "Le test à faire", "Partenaire"),
        ]:
            for sponsor in (None, partner):
                with self.subTest(lang=lang, sponsor=bool(sponsor)):
                    html = ops.render_issue_html(
                        lang, "<News>", f"{BASE}/{lang}/issues/1", [story],
                        sponsor, REMOVE, BASE + "/invite" if sponsor else None,
                    )
                    for value in (online, test, REMOVE, "Slop Letter · 06:00",
                                  "max-width:600px", "&lt;News&gt;", "&lt;script&gt;",
                                  "A &amp; B", "First</p>", "Second</p>", "Run it",
                                  "AI", "Expert", story["url"], f"{BASE}/{lang}/stories/demo"):
                        self.assertIn(value, html)
                    for value in (label, "&lt;Brand&gt;", "Offer", "a=1&amp;b=2", "/invite"):
                        self.assertEqual(value in html, bool(sponsor))
                    self.assertNotIn("<script>", html)
                    self.assertNotIn("<img", html)

    def test_transactional_messages(self):
        for lang, confirm, welcome, remove in [
            ("en", "Confirm", "Welcome", "Unsubscribe"),
            ("fr", "Confirme", "Bienvenue", "Se désinscrire"),
        ]:
            confirmation = ops.render_confirm_html(lang, BASE + '/confirm/"', REMOVE)
            greeting = ops.render_welcome_html(lang, BASE + "/latest", BASE + "/agents", REMOVE)
            for html in (confirmation, greeting):
                self.assertIn(remove, html)
                self.assertIn(REMOVE, html)
            self.assertIn(confirm, confirmation)
            self.assertIn("/confirm/&quot;", confirmation)
            self.assertIn(welcome, greeting)
            self.assertIn("/latest", greeting)
            self.assertIn("/agents", greeting)
        self.assertNotIn("javascript:", ops.render_confirm_html("en", "javascript:x", REMOVE))


class WebhookTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = sqlite3.connect(Path(directory.name) / "letter.db")
        self.addCleanup(self.db.close)
        self.db.execute("pragma foreign_keys=on")
        self.db.executescript(Path(__file__).with_name("schema.sql").read_text())
        ops.setup(self.db)
        ops.setup(self.db)
        self.db.execute("insert into readers(email,active) values (?,1)", (EMAIL,))
        self.db.execute("insert into mail(email) values (?)", (EMAIL,))
        self.db.commit()

    def check_event(self, payload, event):
        for _ in range(2):
            result = ops.process_bounce_webhook(self.db, payload, "secret", "secret")
            self.assertEqual(result, dict(handled=True, email=EMAIL, event_type=event))
        self.assertEqual(self.db.execute("select email,event_type from email_bounces").fetchall(),
                         [(EMAIL, event)])
        self.assertIsNone(self.db.execute("select * from readers").fetchone())
        self.assertIsNone(self.db.execute("select * from mail").fetchone())
        self.db.rollback()
        self.assertIsNotNone(self.db.execute("select * from mail").fetchone())

    def test_resend(self):
        self.check_event({"type": "email.bounced", "data": {
            "to": [EMAIL.upper()], "bounce": {"type": "Permanent", "message": "Gone"},
        }}, "bounce")
        self.check_event({"type": "email.complained", "data": {"to": EMAIL}}, "complaint")

    def test_postmark(self):
        self.check_event({"RecordType": "SpamComplaint", "Email": EMAIL}, "complaint")
        self.check_event({"RecordType": "Bounce", "Type": "HardBounce", "Email": EMAIL}, "bounce")

    def test_generic(self):
        for event in ("bounce", "complaint"):
            self.check_event({"event": event, "email": EMAIL}, event)

    def test_ignore(self):
        for payload in [
            {"type": "email.delivered", "data": {"to": [EMAIL]}},
            {"type": "email.bounced", "data": {"to": []}},
            {"type": "email.bounced", "data": {"to": [EMAIL, "other@example.org"]}},
            {"type": "email.bounced", "data": {"to": EMAIL, "bounce": "unknown"}},
            {"type": "email.bounced", "data": ["invalid"]},
            {"event": "bounce", "type": "soft", "email": EMAIL},
            {"RecordType": []},
            None,
            {"RecordType": "Bounce", "Type": "SoftBounce", "Email": EMAIL},
            {"event": "bounce", "email": EMAIL, "bounce_type": "soft"},
            {"type": "email.bounced", "data": {"to": [EMAIL], "bounce": {"type": "Transient"}}},
        ]:
            self.assertEqual(ops.process_bounce_webhook(self.db, payload), {"handled": False})
        self.assertIsNotNone(self.db.execute("select * from readers").fetchone())
        self.assertIsNone(self.db.execute("select * from email_bounces").fetchone())

    def test_secret(self):
        for secret in (None, "wrong", "é"):
            with self.assertRaises(PermissionError):
                ops.process_bounce_webhook(self.db, {"event": "bounce", "email": EMAIL},
                                           "expected", secret)
        self.assertIsNotNone(self.db.execute("select * from readers").fetchone())
        self.assertIsNone(self.db.execute("select * from email_bounces").fetchone())
