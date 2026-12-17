import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import subscribers as sub


class SubscriberTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.db = sqlite3.connect(Path(directory) / "letter.db")
        self.addCleanup(self.db.close)
        self.db.execute("pragma foreign_keys=on")
        self.db.executescript(Path(__file__).with_name("schema.sql").read_text())
        sub.setup(self.db)
        self.db.executemany("insert into readers(email) values(?)", [("a",), ("b",), ("c",)])
        self.db.commit()

    def test_setup_and_cascade(self):
        profile = sub.upsert_profile(self.db, "a")
        sub.setup(self.db)
        self.assertEqual(sub.get_profile(self.db, "a"), profile)
        with self.assertRaises(sqlite3.IntegrityError):
            sub.upsert_profile(self.db, "missing")
        self.db.execute("delete from readers where email='a'")
        self.assertIsNone(sub.get_profile(self.db, "a"))
        self.assertIsNone(sub.mark_confirmed(self.db, "a"))

    def test_levels_and_stable_unique_codes(self):
        self.assertEqual(sub.LEVELS, ("all", "beginner", "practitioner", "advanced"))
        code = sub.upsert_profile(self.db, "a")["ref_code"]
        self.assertRegex(code, r"^[A-Za-z0-9_-]{8}$")
        for level in (*sub.LEVELS, "invalid", None):
            profile = sub.upsert_profile(self.db, "a", level)
            self.assertEqual(profile["level"], level if level in sub.LEVELS else "all")
            self.assertEqual(profile["ref_code"], code)
        with patch("subscribers.secrets.token_urlsafe", side_effect=[code, "retry_01"]):
            self.assertNotEqual(sub.upsert_profile(self.db, "b")["ref_code"], code)

    def test_referrer_validation(self):
        code = sub.upsert_profile(self.db, "a")["ref_code"]
        for email, candidate in [("a", code), ("b", "bogus")]:
            self.assertIsNone(sub.upsert_profile(self.db, email, referred_by=candidate)["referred_by"])
        self.assertEqual(sub.upsert_profile(self.db, "b", referred_by=code)["referred_by"], code)
        self.assertEqual(sub.upsert_profile(self.db, "b", "advanced")["referred_by"], code)

    def test_first_confirmation_only_and_rollback(self):
        code = sub.upsert_profile(self.db, "a")["ref_code"]
        sub.mark_confirmed(self.db, "a", 100)
        sub.upsert_profile(self.db, "b", referred_by=code)
        self.db.commit()
        self.assertEqual(sub.mark_confirmed(self.db, "b", 200)["confirmed_at"], 200)
        self.assertEqual(sub.mark_confirmed(self.db, "b", 300)["confirmed_at"], 200)
        self.assertEqual(sub.get_profile(self.db, "a")["referrals_count"], 1)
        self.db.rollback()
        self.assertIsNone(sub.get_profile(self.db, "b")["confirmed_at"])
        self.assertEqual(sub.get_profile(self.db, "a")["referrals_count"], 0)

    def test_unconfirmed_referrer_gets_no_credit_even_on_retry(self):
        code = sub.upsert_profile(self.db, "a")["ref_code"]
        sub.upsert_profile(self.db, "b", referred_by=code)
        sub.mark_confirmed(self.db, "b")
        sub.mark_confirmed(self.db, "a")
        sub.mark_confirmed(self.db, "b")
        self.assertEqual(sub.get_profile(self.db, "a")["referrals_count"], 0)

    def test_preexisting_active_reader_without_audit_timestamp(self):
        self.db.execute("update readers set active=1 where email='a'")
        code = sub.upsert_profile(self.db, "a")["ref_code"]
        sub.upsert_profile(self.db, "b", referred_by=code)
        sub.mark_confirmed(self.db, "b")
        self.assertEqual(sub.get_profile(self.db, "a")["referrals_count"], 1)
        self.assertEqual(sub.referral_summary(self.db)["confirmed_with_timestamp"], 1)

    def test_summary(self):
        self.db.row_factory = sqlite3.Row
        self.assertEqual(sub.referral_summary(self.db)["total_referrals"], 0)
        code = sub.upsert_profile(self.db, "a", "advanced")["ref_code"]
        sub.mark_confirmed(self.db, "a")
        sub.upsert_profile(self.db, "b", "beginner", code)
        sub.mark_confirmed(self.db, "b")
        sub.upsert_profile(self.db, "c")
        self.assertEqual(sub.referral_summary(self.db), {
            "total_profiles": 3,
            "confirmed_with_timestamp": 2,
            "by_level": {"all": 1, "beginner": 1, "practitioner": 0, "advanced": 1},
            "total_referrals": 1,
        })
