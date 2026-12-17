import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import osint_sources
import public_snapshot as snapshot
import scout
import signals_repo


NOW = 100 * scout.DAY
CUTOFF = NOW - 14 * scout.DAY


class PublicSnapshotTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.source = root / "source.db"
        self.dest = root / "public_data/scout.db"
        self.issue = self.dest.with_name("daily_issue.json")
        self.scout = self.connect(self.source)
        self.letter = self.connect(":memory:")
        self.letter.executescript(Path(__file__).with_name("schema.sql").read_text())
        with self.scout:
            scout.save(self.scout, "github", "https://github.com/acme/atlas",
                       "acme/Atlas", "AI voice", NOW, NOW)

    def connect(self, path):
        db = sqlite3.connect(path)
        self.addCleanup(db.close)
        return db

    def export(self):
        return snapshot.export_public_scout(self.source, self.dest, now=NOW)

    def daily(self):
        self.export()
        snapshot.export_daily_issue(self.dest, self.issue, now=NOW, limit=1)
        return json.loads(self.issue.read_text())

    def seed(self):
        return snapshot.seed_daily_issue_into_letter_db(self.letter, self.issue)

    def test_public_columns_and_retention(self):
        db = self.scout
        signals_repo.setup(db)
        osint_sources.setup(db)
        db.executescript("""
            CREATE TABLE readers(email, token);
            INSERT INTO readers VALUES ('private@example.org','subscriber-secret');
            ALTER TABLE items ADD COLUMN token TEXT DEFAULT 'subscriber-secret';
            CREATE TABLE community_notes(topic, source, author, quote, url, at INTEGER);
        """)
        with db:
            for stamp in (CUTOFF - 1, CUTOFF):
                key = str(stamp)
                db.execute("INSERT INTO items(url,published) VALUES (?,?)", (key, stamp))
                db.execute("INSERT INTO repo_stats(topic,at) VALUES (?,?)", (key, stamp))
                db.execute("INSERT INTO repo_events(topic,checked) VALUES (?,?)", (key, stamp))
                db.execute("INSERT INTO startups(id,first_seen) VALUES (?,?)", (key, stamp))
                db.execute("INSERT INTO osint_items(url,first_seen,meta) VALUES (?,?,?)",
                           (key, stamp, '{"stars":12,"token":"subscriber-secret"}'))
                db.execute("INSERT INTO community_notes VALUES (?,'hn',?,?,?,?)",
                           (key, "secret-handle", "Contact private@example.org", key, stamp))
        original = self.source.read_bytes()
        self.dest.parent.mkdir()
        self.dest.write_bytes(b"old")
        summary = self.export()
        self.assertEqual(self.source.read_bytes(), original)
        self.assertEqual(summary["bytes"], self.dest.stat().st_size)
        self.assertEqual(summary["tables"], dict.fromkeys(snapshot.PUBLIC_TABLES, 1) | {"items": 2})
        public = self.connect(self.dest)
        tables = {r[0] for r in public.execute("SELECT name FROM sqlite_master")}
        self.assertEqual(tables, set(snapshot.PUBLIC_TABLES))
        self.assertEqual(public.execute("SELECT at FROM repo_stats").fetchone()[0], CUTOFF)
        self.assertEqual(public.execute("SELECT meta FROM osint_items").fetchone()[0], '{"stars":12}')
        for secret in (b"subscriber-secret", b"private@example.org", b"secret-handle"):
            self.assertNotIn(secret, self.dest.read_bytes())

    def test_cli_writes_both_files(self):
        args = ["public_snapshot.py", "--src-scout", str(self.source),
                "--out-dir", str(self.dest.parent), "--days", "7"]
        with patch("sys.argv", args), patch("sys.stdout", new_callable=io.StringIO) as output:
            with patch("public_snapshot.time.time", return_value=NOW):
                snapshot.main()
        summary = json.loads(output.getvalue())
        self.assertEqual(summary["stories"], 1)
        self.assertEqual(summary["bytes"], self.dest.stat().st_size)
        self.assertEqual(self.seed(), 1)

    def test_failed_replace_preserves_previous_files(self):
        self.daily()
        files = {path: path.read_bytes() for path in self.dest.parent.iterdir()}
        with patch("public_snapshot.os.replace", side_effect=OSError("failed")):
            with self.assertRaises(OSError):
                self.export()
            with self.assertRaises(OSError):
                snapshot.export_daily_issue(self.dest, self.issue, now=NOW, limit=0)
        self.assertEqual(files, {path: path.read_bytes() for path in self.dest.parent.iterdir()})
        with self.assertRaises(ValueError):
            snapshot.export_public_scout(self.source, self.source)

    def test_daily_issue_from_minimal_snapshot(self):
        with self.scout:
            scout.save(self.scout, "github", "https://github.com/acme/beta",
                       "acme/Beta", "AI desktop", NOW, NOW)
        issue = self.daily()
        self.assertEqual(set(issue), {"date", "title_fr", "title_en", "stories"})
        self.assertEqual(issue["date"], "1970-04-11")
        story, = issue["stories"]
        self.assertEqual(set(story), {"slug", "project", "section", "url", "fr", "en", "level"})
        for lang in ("fr", "en"):
            self.assertIn(story["project"], issue["title_" + lang])
            self.assertEqual(len(story[lang]), 4)
        self.assertNotEqual(story["fr"], story["en"])
        self.assertEqual(self.connect(self.dest).execute("SELECT name FROM sqlite_master").fetchall(),
                         [("items",)])

    def test_seed_updates_only_daily_issue_and_preserves_manual_edits(self):
        issue = self.daily()
        self.assertEqual(self.seed(), 1)
        self.assertEqual(self.letter.execute("SELECT id,slugs FROM issues").fetchall(), [(2, "atlas")])
        self.letter.execute("UPDATE stories SET project='Manual'")
        self.letter.execute("INSERT INTO issues(id,fr,published) VALUES (1,'Original',?)", (issue["date"],))
        issue["title_fr"] = "Mis à jour"
        self.issue.write_text(json.dumps(issue))
        self.assertEqual(self.seed(), 0)
        self.assertEqual(self.letter.execute("SELECT project FROM stories").fetchall(), [("Manual",)])
        self.assertEqual(self.letter.execute("SELECT id,fr FROM issues ORDER BY id").fetchall(),
                         [(1, "Original"), (2, "Mis à jour")])
        self.assertTrue(self.letter.in_transaction)

    def test_missing_and_invalid_are_noops(self):
        self.assertEqual(self.seed(), 0)
        issue = self.daily()
        story, = issue["stories"]
        for invalid in ("{", "null", json.dumps(dict(issue, date="not a date")),
                        json.dumps(dict(issue, stories=[])),
                        json.dumps(dict(issue, stories=[story, dict(story, slug="bad", fr=[])])),
                        json.dumps(dict(issue, stories=[dict(story, url="javascript:void(0)")]))):
            self.issue.write_text(invalid)
            self.assertEqual(self.seed(), 0)
        for table in ("stories", "issues"):
            self.assertEqual(self.letter.execute(f"SELECT * FROM {table}").fetchall(), [])

    def test_durable_archives_and_30_day_dedup(self):
        archives = self.issue.parent / "issues"
        archives.mkdir(parents=True, exist_ok=True)
        day1 = self.daily()
        day1["date"] = "2026-12-10"
        (archives / "2026-12-10.json").write_text(json.dumps(day1))
        day2 = json.loads(json.dumps(day1))
        day2["date"] = "2026-12-15"
        day2["stories"][0]["slug"] = "beta"
        (archives / "2026-12-15.json").write_text(json.dumps(day2))
        now = 1797465600  # 2026-12-17 UTC
        import public_snapshot as snap

        covered = snap.recent_covered_slugs(archives, days=30, now=now)
        self.assertEqual(covered, {"atlas", "beta"})
        with self.letter:
            inserted = snap.seed_all_archived_issues(self.letter, archives)
        self.assertEqual(inserted, 2)
        self.assertEqual(self.letter.execute("SELECT count(*) FROM issues").fetchone()[0], 2)


if __name__ == "__main__":
    unittest.main()
