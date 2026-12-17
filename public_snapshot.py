"""Export a compact public scout database and seed a bilingual daily issue."""

import argparse
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
from urllib.parse import urlsplit

import draft_edition
import editorial_writer
import newsroom

PUBLIC_TABLES = ("items", "repo_stats", "repo_events", "startups", "osint_items", "community_notes")
# Explicit projections keep future private columns and source DDL out of the bundle.
_COLUMNS = {
    "items": "source url title body published first topic first_seen",
    "repo_stats": "topic at stars created forks",
    "repo_events": "topic released tag link contributors commits checked",
    "startups": "id name batch one_liner url repo_url source tags launched_at first_seen score",
    "osint_items": "url source title summary topic category published first_seen meta",
    "community_notes": "topic source author quote url at published first_seen checked note",
}
_META = {"paper_has_code", "code_urls", "stars", "language", "site", "repo_url", "arxiv_url", "hf_url", "upvotes"}
_EMAIL = re.compile(r"[^\s<>@]+@[^\s<>@]+\.[^\s<>@]+")
_SECTIONS = ("voice", "apps", "models", "agents")
_FIELDS = ("slug", "project", "section", "url", "fr", "en", "level")


def _readonly(path):
    return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)


@contextmanager
def _atomic(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temp = Path(handle.name)
    try:
        yield temp
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _public_value(column, value):
    if column == "author":
        return ""
    if isinstance(value, bytes):
        return None
    if not isinstance(value, str):
        return value
    if column == "meta":
        try:
            meta = json.loads(value)
        except ValueError:
            return "{}"
        if not isinstance(meta, dict):
            return "{}"
        value = json.dumps({k: v for k, v in meta.items() if k in _META}, separators=(",", ":"))
        if _EMAIL.search(value):
            return "{}"
    if column == "tags" and _EMAIL.search(value):
        return "[]"
    return _EMAIL.sub("[redacted]", value) if "@" in value else value


def _copy_table(src, dest, table, cutoff):
    types = {row[1]: row[2].upper() for row in src.execute(f'pragma table_info("{table}")')}
    columns = [c for c in _COLUMNS[table].split() if c in types]
    if not columns:
        raise ValueError(f"No recognized public columns in {table}")
    definitions = ", ".join(
        f'"{c}" ' + ("INTEGER" if "INT" in types[c] else "TEXT") for c in columns
    )
    dest.execute(f'CREATE TABLE "{table}" ({definitions})')
    stamps = [c for c in ("first_seen", "at", "checked", "published") if c in columns]
    sql = f'SELECT {", ".join(columns)} FROM "{table}"'
    if stamps:
        stamp = stamps[0] if len(stamps) == 1 else f'coalesce({", ".join(stamps)})'
        sql += f" WHERE {stamp} >= ?"
    rows = src.execute(sql, (cutoff,) if stamps else ())
    values = (tuple(_public_value(c, v) for c, v in zip(columns, row)) for row in rows)
    placeholders = ",".join("?" for _ in columns)
    return dest.executemany(f'INSERT INTO "{table}" VALUES ({placeholders})', values).rowcount


def export_public_scout(src_scout_db, dest_scout_db, days=14, now=None):
    if Path(src_scout_db).resolve() == Path(dest_scout_db).resolve():
        raise ValueError("Source and destination must differ")
    cutoff = int(time.time() if now is None else now) - days * 86400
    counts = {}
    with _atomic(dest_scout_db) as temp:
        with closing(_readonly(src_scout_db)) as src, closing(sqlite3.connect(temp)) as dest:
            src.execute("BEGIN")
            tables = {r[0] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            with dest:
                for table in PUBLIC_TABLES:
                    if table in tables:
                        counts[table] = _copy_table(src, dest, table, cutoff)
            dest.execute("VACUUM")
        size = temp.stat().st_size
    return {"tables": counts, "bytes": size}


def recent_covered_slugs(archive_dir, days=30, now=None):
    """Return slugs already published in archived daily issues within `days`."""
    if not archive_dir:
        return set()
    folder = Path(archive_dir)
    if not folder.is_dir():
        return set()
    cutoff = datetime.fromtimestamp(int(time.time() if now is None else now) - days * 86400, timezone.utc).date()
    slugs = set()
    for file in sorted(folder.glob("*.json")):
        try:
            issue = json.loads(file.read_text(encoding="utf-8"))
            if not _valid_issue(issue):
                continue
            if date.fromisoformat(issue["date"]) >= cutoff:
                slugs.update(s["slug"] for s in issue["stories"])
        except (OSError, ValueError, TypeError):
            continue
    return slugs


def export_daily_issue(
    scout_db_path,
    dest_json_path,
    now=None,
    limit=4,
    fetch_live=False,
    use_newsroom=False,
    strict=False,
    archive_dir=None,
):
    now = int(time.time() if now is None else now)
    minutes_md = None
    today_iso = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
    excluded = recent_covered_slugs(archive_dir, days=30, now=now)
    # Allow refreshing today's own edition without excluding today's slugs.
    if archive_dir:
        today_file = Path(archive_dir) / f"{today_iso}.json"
        if today_file.is_file():
            try:
                existing_today = json.loads(today_file.read_text(encoding="utf-8"))
                if _valid_issue(existing_today):
                    excluded -= {s["slug"] for s in existing_today["stories"]}
            except (OSError, ValueError, TypeError):
                pass
    with closing(_readonly(scout_db_path)) as scout:
        if use_newsroom:
            session = newsroom.run_newsroom(
                scout, excluded_slugs=excluded, now=now, fetch_live=fetch_live, strict=strict
            )
            edition = session["edition"]
            minutes_md = newsroom.render_newsroom_minutes(session)
        else:
            edition = editorial_writer.compose_aktionnaire_edition(
                scout, excluded_slugs=excluded, now=now, fetch_live=fetch_live
            )
    stories = [
        {k: s[k] for k in _FIELDS}
        for s in (edition.get("stories") or [])[:limit]
    ]
    if strict and not stories:
        if minutes_md:
            reports_dir = Path(__file__).resolve().parent / "reports"
            reports_dir.mkdir(exist_ok=True)
            with _atomic(reports_dir / f"newsroom-{today_iso}.md") as mtemp:
                mtemp.write_text(minutes_md, encoding="utf-8")
        return {
            "date": edition.get("date") or today_iso,
            "title_fr": edition.get("title_fr", ""),
            "title_en": edition.get("title_en", ""),
            "stories": [],
            "skipped": True,
        }
    if not stories:
        with closing(sqlite3.connect(":memory:")) as letter, closing(_readonly(scout_db_path)) as scout:
            letter.executescript(Path(__file__).with_name("schema.sql").read_text())
            result = draft_edition.generate_daily_drafts(letter, scout, now=now, limit=limit)
            stories = [{k: draft[k] for k in _FIELDS} for draft in draft_edition.list_drafts(letter)]
        edition = {
            "date": today_iso,
            "title_fr": result["suggested_issue_fr"],
            "title_en": result["suggested_issue_en"],
        }
    issue = {
        "date": edition.get("date") or today_iso,
        "title_fr": edition["title_fr"],
        "title_en": edition["title_en"],
        "stories": stories,
    }
    encoded = json.dumps(issue, ensure_ascii=False, separators=(",", ":"))
    with _atomic(dest_json_path) as temp:
        temp.write_text(encoded, encoding="utf-8")
    if archive_dir:
        archive_path = Path(archive_dir) / f"{issue['date']}.json"
        with _atomic(archive_path) as atemp:
            atemp.write_text(encoded, encoding="utf-8")
    if minutes_md:
        reports_dir = Path(__file__).resolve().parent / "reports"
        reports_dir.mkdir(exist_ok=True)
        with _atomic(reports_dir / f"newsroom-{issue['date']}.md") as mtemp:
            mtemp.write_text(minutes_md, encoding="utf-8")
    return issue


def _valid_issue(issue):
    def text(value):
        return isinstance(value, str) and bool(value.strip())

    if not isinstance(issue, dict) or not all(text(issue.get(k)) for k in ("date", "title_fr", "title_en")):
        return False
    if date.fromisoformat(issue["date"]).isoformat() != issue["date"]:
        return False
    stories = issue.get("stories")
    if not isinstance(stories, list) or not stories:
        return False
    seen = set()
    for story in stories:
        if not isinstance(story, dict) or not all(text(story.get(k)) for k in ("slug", "project", "url")):
            return False
        slug = story["slug"]
        if slug in seen or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", slug):
            return False
        seen.add(slug)
        url = urlsplit(story["url"])
        if url.scheme not in ("http", "https") or not url.hostname or url.username is not None:
            return False
        if story.get("section") not in _SECTIONS or story.get("level") not in ("beginner", "practitioner", "advanced"):
            return False
        for lang in ("fr", "en"):
            copy = story.get(lang)
            if not isinstance(copy, list) or len(copy) != 4 or not all(map(text, copy)):
                return False
    return True


def seed_daily_issue_into_letter_db(letter_db, json_path):
    """Return newly inserted story count. Preserve any caller-owned transaction."""
    try:
        issue = json.loads(Path(json_path).read_text(encoding="utf-8"))
        if not _valid_issue(issue):
            return 0
        json.dumps(issue, ensure_ascii=False).encode("utf-8")  # Reject escaped lone surrogates.
    except (OSError, ValueError, RecursionError):
        return 0

    published = issue["date"]
    count = 0
    letter_db.execute("SAVEPOINT daily_seed")
    try:
        for story in issue["stories"]:
            count += letter_db.execute(
                """INSERT OR IGNORE INTO stories(slug,project,section,url,art,fr,en,published)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (story["slug"], story["project"], story["section"], story["url"],
                 _SECTIONS.index(story["section"]), json.dumps(story["fr"]),
                 json.dumps(story["en"]), published),
            ).rowcount
        slugs = ",".join(s["slug"] for s in issue["stories"])
        params = (issue["title_fr"], issue["title_en"], slugs, published)
        updated = letter_db.execute(
            """UPDATE issues SET fr=?, en=?, slugs=?
               WHERE id=(SELECT max(id) FROM issues WHERE id>1 AND published=?)""", params
        )
        if not updated.rowcount:
            letter_db.execute(
                """INSERT INTO issues(id,fr,en,slugs,published)
                   SELECT max(1,coalesce(max(id),1))+1, ?,?,?,? FROM issues""", params
            )
    except BaseException:
        letter_db.execute("ROLLBACK TO daily_seed")
        raise
    finally:
        letter_db.execute("RELEASE daily_seed")
    return count


def seed_all_archived_issues(letter_db, issues_dir, fallback_json=None):
    """Seed every archived daily edition chronologically so Vercel archives persist."""
    total = 0
    seen_dates = set()
    folder = Path(issues_dir) if issues_dir else None
    if folder and folder.is_dir():
        for file in sorted(folder.glob("*.json")):
            total += seed_daily_issue_into_letter_db(letter_db, file)
            seen_dates.add(file.stem)
    if fallback_json and Path(fallback_json).is_file():
        try:
            data = json.loads(Path(fallback_json).read_text(encoding="utf-8"))
            if data.get("date") not in seen_dates:
                total += seed_daily_issue_into_letter_db(letter_db, fallback_json)
        except (OSError, ValueError, TypeError):
            pass
    return total


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--src-scout", type=Path, default=Path("data/scout.db"))
    parser.add_argument("--out-dir", type=Path, default=Path("public_data"))
    parser.add_argument("--days", type=int, default=14)
    parser.add_argument("--fetch-live", action="store_true")
    parser.add_argument("--newsroom", action="store_true")
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()
    now = int(time.time())
    snapshot = args.out_dir / "scout.db"
    summary = export_public_scout(args.src_scout, snapshot, args.days, now)
    issue = export_daily_issue(
        snapshot,
        args.out_dir / "daily_issue.json",
        now,
        fetch_live=args.fetch_live,
        use_newsroom=args.newsroom,
        strict=args.strict,
        archive_dir=args.out_dir / "issues",
    )
    print(
        json.dumps(
            {
                **summary,
                "date": issue["date"],
                "stories": len(issue["stories"]),
                "skipped": bool(issue.get("skipped")),
            }
        )
    )


if __name__ == "__main__":
    main()
