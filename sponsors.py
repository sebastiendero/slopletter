"""Bilingual native sponsorships. The caller owns the letter transaction."""

import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit


def setup(db):
    db.execute("""create table if not exists sponsors(
        id integer primary key autoincrement, name text not null,
        tagline_fr text not null, tagline_en text not null,
        body_fr text not null, body_en text not null,
        cta_fr text not null, cta_en text not null, url text not null,
        slot_type text not null default 'primary', issue_id integer,
        active integer not null default 1, created integer not null)""")


def seed_default_sponsor(db):
    origin = os.getenv("SITE_URL", "").rstrip("/")
    if not origin.startswith("https://"):
        origin = "https://slopletter.example"
    db.execute(
        """insert into sponsors
        (name, tagline_fr, tagline_en, body_fr, body_en, cta_fr, cta_en, url, created)
        select ?,?,?,?,?,?,?,?,? where not exists (select 1 from sponsors)""",
        (
            "Sponsor Slop Letter",
            "Présentez votre outil aux lecteurs de Slop Letter",
            "Introduce your tool to Slop Letter readers",
            "Montrez ce que votre équipe construit avec un exemple concret.",
            "Show what your team is building with one practical example.",
            "Devenir partenaire",
            "Sponsor Slop Letter",
            origin + "/fr/sponsor",
            int(time.time()),
        ),
    )


def create_sponsor(
    db,
    name,
    tagline_fr,
    tagline_en,
    body_fr,
    body_en,
    cta_fr,
    cta_en,
    url,
    slot_type="primary",
    issue_id=None,
    active=True,
):
    fields = (name, tagline_fr, tagline_en, body_fr, body_en, cta_fr, cta_en, url)
    if any(not isinstance(s, str) or not s.strip() for s in fields):
        raise ValueError("All sponsor fields are required")
    if slot_type not in ("primary", "classified"):
        raise ValueError("Invalid sponsor slot")
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.port == 0
        or "\\" in url
        or any(c.isspace() for c in url)
    ):
        raise ValueError("A valid HTTPS URL is required")
    return db.execute(
        """insert into sponsors
        (name, tagline_fr, tagline_en, body_fr, body_en, cta_fr, cta_en,
         url, slot_type, issue_id, active, created) values (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            *(s.strip() for s in fields),
            slot_type,
            issue_id,
            int(bool(active)),
            int(time.time()),
        ),
    ).lastrowid


def toggle_sponsor(db, sponsor_id, active):
    db.execute(
        "update sponsors set active=? where id=?", (int(bool(active)), sponsor_id)
    )


def delete_sponsor(db, sponsor_id):
    db.execute("delete from sponsors where id=?", (sponsor_id,))


def _rows(cursor):
    keys = [field[0] for field in cursor.description]
    for row in cursor:
        yield dict(zip(keys, row))


def list_sponsors(db):
    return list(_rows(db.execute("select * from sponsors order by id desc")))


def active_sponsor(db, issue_id=None, lang="en"):
    rows = db.execute(
        """select * from sponsors where active=1 and (issue_id=? or issue_id is null)
           order by issue_id is null, created desc, id desc limit 1""",
        (issue_id,),
    )
    sponsor = next(_rows(rows), None)
    if sponsor:
        for key in ("tagline", "body", "cta"):
            sponsor[key] = sponsor[key + ("_fr" if lang == "fr" else "_en")]
    return sponsor


def media_kit_stats(letter_db, scout_db_path=None):
    def count(query):
        return letter_db.execute(query).fetchone()[0]

    stats = {
        "confirmed_subscribers": count("select count(*) from readers where active=1"),
        "published_issues": count("select count(*) from issues where published<>''"),
        "published_stories": count("select count(*) from stories where published<>''"),
        "tracked_repos": 0,
        "scanned_startups": 0,
        "mcp_enabled": True,
        "geo_enabled": True,
    }
    if scout_db_path is None:
        filename = letter_db.execute("pragma database_list").fetchone()[2]
        if not filename:
            return stats
        scout_db_path = Path(filename).with_name("scout.db")
    path = Path(scout_db_path)
    if path.is_file():
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            tables = {
                r[0]
                for r in db.execute("select name from sqlite_master where type='table'")
            }
            if "repo_stats" in tables:
                stats["tracked_repos"] = db.execute(
                    "select count(distinct topic) from repo_stats"
                ).fetchone()[0]
            if "startups" in tables:
                stats["scanned_startups"] = db.execute(
                    "select count(*) from startups"
                ).fetchone()[0]
    return stats
