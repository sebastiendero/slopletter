"""Reader preferences and confirmation history. The caller owns the transaction."""

import secrets
import sqlite3
import time

LEVELS = ("all", "beginner", "practitioner", "advanced")


def setup(db):
    db.execute("""create table if not exists reader_profiles(
        email text primary key references readers(email) on delete cascade,
        level text not null default 'all',
        ref_code text unique not null,
        referred_by text,
        confirmed_at integer,
        referrals_count integer not null default 0)""")


def get_profile(db, email):
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    row = cursor.execute("select * from reader_profiles where email=?", (email,)).fetchone()
    return dict(row) if row else None


def upsert_profile(db, email, level="all", referred_by=None):
    if level not in LEVELS:
        level = "all"

    # Keep the first valid attribution and freeze it at confirmation.
    updated = db.execute(
        """update reader_profiles set level=?,
               referred_by=case when confirmed_at is null and referred_by is null
                   then (select ref_code from reader_profiles where ref_code=? and email<>?)
                   else referred_by end
           where email=?""",
        (level, referred_by, email, email),
    )
    if not updated.rowcount:
        while True:
            inserted = db.execute(
                """insert into reader_profiles(email, level, ref_code, referred_by)
                   values(?, ?, ?, (select ref_code from reader_profiles where ref_code=?))
                   on conflict(ref_code) do nothing""",
                (email, level, secrets.token_urlsafe(6), referred_by),
            )
            if inserted.rowcount:
                break
    return get_profile(db, email)


def mark_confirmed(db, email, now=None):
    changed = db.execute(
        """update reader_profiles set confirmed_at=?
           where email=? and confirmed_at is null""",
        (int(now or time.time()), email),
    )
    profile = get_profile(db, email)
    if changed.rowcount and profile["referred_by"]:
        # Readers confirmed before profiles existed may only have readers.active.
        db.execute(
            """update reader_profiles set referrals_count=referrals_count+1
               where ref_code=? and email<>?
                 and (confirmed_at is not null or exists (
                     select 1 from readers
                     where readers.email=reader_profiles.email and active=1))""",
            (profile["referred_by"], email),
        )
    return profile


def referral_summary(db):
    summary = dict(total_profiles=0, confirmed_with_timestamp=0,
                   by_level=dict.fromkeys(LEVELS, 0), total_referrals=0)
    for level, count, confirmed, referrals in db.execute(
        """select level, count(*), count(confirmed_at), sum(referrals_count)
           from reader_profiles group by level"""
    ):
        summary["by_level"][level] = count
        summary["total_profiles"] += count
        summary["confirmed_with_timestamp"] += confirmed
        summary["total_referrals"] += referrals
    return summary
