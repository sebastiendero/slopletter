import datetime as dt
import json
import plistlib
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import scheduler_daily as daily
import sponsors


class SponsorTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = sqlite3.connect(self.root / "letter.db")
        self.addCleanup(self.db.close)
        self.db.executescript((Path(__file__).parent / "schema.sql").read_text())
        sponsors.setup(self.db)
        self.fields = {
            "name": "Studio",
            "tagline_fr": "Bonjour",
            "tagline_en": "Hello",
            "body_fr": "Un test",
            "body_en": "A test",
            "cta_fr": "Lire",
            "cta_en": "Read",
            "url": "https://studio.example/demo",
        }

    def test_seed_and_crud(self):
        sponsors.seed_default_sponsor(self.db)
        sponsors.seed_default_sponsor(self.db)
        (house,) = sponsors.list_sponsors(self.db)
        self.assertEqual(house["cta_fr"], "Devenir partenaire")
        sid = sponsors.create_sponsor(self.db, **self.fields, slot_type="classified")
        self.assertEqual(sponsors.active_sponsor(self.db)["id"], sid)
        sponsors.toggle_sponsor(self.db, sid, False)
        self.assertEqual(sponsors.active_sponsor(self.db)["id"], house["id"])
        sponsors.toggle_sponsor(self.db, sid, True)
        sponsors.delete_sponsor(self.db, house["id"])
        sponsors.seed_default_sponsor(self.db)
        self.assertEqual([r["id"] for r in sponsors.list_sponsors(self.db)], [sid])
        sponsors.delete_sponsor(self.db, sid)
        self.assertIsNone(sponsors.active_sponsor(self.db))

    def test_issue_priority_and_localization(self):
        issue = sponsors.create_sponsor(self.db, **self.fields, issue_id=5)
        self.assertIsNone(sponsors.active_sponsor(self.db))
        other = sponsors.create_sponsor(self.db, **self.fields)
        for lang in ("fr", "en"):
            row = sponsors.active_sponsor(self.db, 5, lang)
            self.assertEqual(row["id"], issue)
            for key in ("tagline", "body", "cta"):
                self.assertEqual(row[key], self.fields[key + "_" + lang])
        self.assertEqual(sponsors.active_sponsor(self.db, 6)["id"], other)
        sponsors.toggle_sponsor(self.db, issue, False)
        self.assertEqual(sponsors.active_sponsor(self.db, 5)["id"], other)

    def test_validation(self):
        for bad in [
            {"url": "http://example.org"},
            {"url": "https:///x"},
            {"url": "javascript:alert(1)"},
            {"url": "https://bad host"},
            {"body_en": " "},
            {"slot_type": "banner"},
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                sponsors.create_sponsor(self.db, **(self.fields | bad))

    def test_metrics(self):
        self.db.executescript("""
            insert into readers(email,active) values ('a',1),('b',0);
            insert into issues(published) values ('2026-01-01'),(null);
            insert into stories(slug,published) values ('a','2026-01-01'),('b','');
        """)
        path = self.root / "scout.db"
        self.assertEqual(sponsors.media_kit_stats(self.db)["tracked_repos"], 0)
        self.assertFalse(path.exists())
        scout = sqlite3.connect(path)
        self.addCleanup(scout.close)
        scout.executescript("""
            create table repo_stats(topic);
            insert into repo_stats values ('a'),('a'),('b');
            create table startups(name);
            insert into startups values ('x');
        """)
        self.assertEqual(
            sponsors.media_kit_stats(self.db, path),
            {
                "confirmed_subscribers": 1,
                "published_issues": 1,
                "published_stories": 1,
                "tracked_repos": 2,
                "scanned_startups": 1,
                "mcp_enabled": True,
                "geo_enabled": True,
            },
        )


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(
            self.enterContext(tempfile.TemporaryDirectory(prefix="slop letter "))
        )

    def test_schedule(self):
        plist = plistlib.loads(daily.build_launchd_plist(self.root).encode())
        self.assertEqual(plist["StartCalendarInterval"], {"Hour": 6, "Minute": 0})
        self.assertEqual(plist["Label"], "local.slopletter.daily6am")
        self.assertEqual(plist["ProgramArguments"][-1], "--run-now")
        cron = daily.build_cron_line(self.root)
        self.assertTrue(cron.startswith("0 6 * * * "))
        self.assertIn(f"'{self.root.resolve()}/scheduler_daily.py' --run-now", cron)
        self.assertTrue(
            daily.build_cron_line(self.root, 7, 15).startswith("15 7 * * * ")
        )

    def test_pipeline(self):
        calls = Mock()
        calls.build.return_value = {"morning_signal": "Atlas"}
        modules = {
            "osint_sources": SimpleNamespace(collect_all=calls.collect),
            "osint_feeds": SimpleNamespace(collect_extended=calls.feeds),
            "scout": SimpleNamespace(run=calls.run),
            "signals_repo": SimpleNamespace(refresh=calls.refresh),
            "confrontation": SimpleNamespace(
                build_daily_briefing=calls.build,
                render_briefing_markdown=lambda b: "# " + b["morning_signal"],
            ),
        }
        now = dt.datetime(2026, 12, 16, 6)
        with patch.dict(sys.modules, modules):
            report = daily.run_daily_pipeline(self.root, now)
            self.assertEqual(report["status"], "ok")
            self.assertEqual(
                [c[0] for c in calls.mock_calls], ["collect", "feeds", "run", "refresh", "build"]
            )
            self.assertEqual(calls.build.call_args.args[1], int(now.timestamp()))
            calls.collect.side_effect = TimeoutError("offline")
            calls.build.return_value = {"morning_signal": "Updated"}
            report = daily.run_daily_pipeline(self.root, now)
        self.assertEqual(report["steps"]["osint_sources"]["status"], "error")
        self.assertEqual(report["steps"]["confrontation"]["status"], "ok")
        reports = self.root / "reports"
        self.assertEqual((reports / "daily-2026-12-16.md").read_text(), "# Updated")
        self.assertEqual(
            json.loads((reports / "latest-briefing.json").read_text()),
            calls.build.return_value,
        )

    def test_existing_scout_and_failed_briefing(self):
        reports = self.root / "reports"
        reports.mkdir()
        latest = reports / "latest-briefing.json"
        latest.write_text("{}")
        scout = SimpleNamespace(initialize=Mock(), collect=Mock())
        modules = {
            "osint_sources": None,
            "scout": scout,
            "signals_repo": SimpleNamespace(refresh=Mock()),
            "confrontation": SimpleNamespace(
                build_daily_briefing=Mock(side_effect=RuntimeError("busy"))
            ),
        }
        with patch.dict(sys.modules, modules):
            report = daily.run_daily_pipeline(self.root, 1234567890)
        scout.initialize.assert_called_once()
        scout.collect.assert_called_once()
        self.assertEqual(report["steps"]["osint_sources"]["status"], "skipped")
        self.assertEqual(report["steps"]["confrontation"]["status"], "error")
        self.assertEqual(latest.read_text(), "{}")

    def test_cli_writes_plist_without_running(self):
        with (
            patch.object(daily, "ROOT", self.root),
            patch.object(
                sys, "argv", ["scheduler_daily.py", "--write-plist", "--print-cron"]
            ),
            patch.object(daily, "run_daily_pipeline") as pipeline,
            patch("builtins.print") as output,
        ):
            daily.main()
        pipeline.assert_not_called()
        path = self.root / "data" / (daily.LABEL + ".plist")
        self.assertEqual(path.read_text(), daily.build_launchd_plist(self.root))
        output.assert_called_with(daily.build_cron_line(self.root))
