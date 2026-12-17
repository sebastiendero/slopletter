"""Public GitHub evidence. Missing observations never count as zero."""

import datetime as dt
import os, sqlite3, json, re, time
from urllib.request import Request, urlopen
from urllib.error import HTTPError

DAY = 86400
PREFIX = "https://github.com/"
TRACK = [
    "ollama/ollama",
    "vllm-project/vllm",
    "ggml-org/llama.cpp",
    "huggingface/transformers",
    "open-webui/open-webui",
    "langchain-ai/langchain",
]


def setup(db):
    db.executescript("""
 CREATE TABLE IF NOT EXISTS repo_stats(topic text, at integer, stars integer, created integer, forks integer, primary key(topic,at));
 CREATE TABLE IF NOT EXISTS repo_events(topic text primary key, released integer, tag text, link text, contributors integer, commits integer, checked integer);
 """)


def timestamp(x):
    return int(dt.datetime.fromisoformat(x.replace("Z", "+00:00")).timestamp())


def snapshot(db, topic, x, now):
    if not db.execute("select 1 from sqlite_master where name='repo_stats'").fetchone():
        setup(db)
    db.execute(
        "insert or replace into repo_stats values (?,?,?,?,?)",
        (
            topic,
            now,
            x["stargazers_count"],
            timestamp(x["created_at"]),
            x["forks_count"],
        ),
    )


def assess(stars, age, delta, release):
    if stars >= 500 and delta is not None and delta >= max(50, stars * 0.01):
        return "Trending"
    if stars >= 100 and 0 <= age <= 7:
        return "Breakout"
    if stars >= 5000 and release:
        return "Release"
    return "Watch"


def enrich(db, groups, now):
    history = {}
    events = {}
    if db.execute("select 1 from sqlite_master where name='repo_stats'").fetchone():
        for key, ts, stars, created, forks in db.execute(
            "select * from repo_stats where at<=? order by at desc", (now,)
        ):
            history.setdefault(key, []).append((ts, stars, created, forks))
        for key, *event in db.execute("select * from repo_events"):
            events[key] = event
    output = []
    for group in groups:
        g = group.copy()
        topic = g["topic"].split("/releases/tag/")[0]
        mentions = len(set(g["links"]) & {"hn", "reddit", "x"})
        g.update(
            signal="Unchecked" if topic.startswith(PREFIX) else "Other",
            mentions=mentions,
            delta=None,
            stars=None,
            reason="",
            release_url="",
            activity="",
        )
        if topic in history:
            hist = history[topic]
            ts, stars, created, forks = hist[0]
            prev = min(hist, key=lambda h: abs(ts - DAY - h[0]))
            hours = (ts - prev[0]) / 3600
            delta = stars - prev[1] if 22 <= hours <= 26 else None
            released, tag, url, authors, commits, checked = events.get(
                topic, (0, "", "", None, None, 0)
            )
            recent = now - 7 * DAY <= released <= now and released > 0
            signal = assess(stars, (ts - created) / DAY, delta, recent)
            if now - ts > DAY:
                signal = "Stale"
            why = [f"{stars:,} stars", f"{forks:,} forks"]
            why.append(
                f"{delta:+,} stars in {hours:.1f}h"
                if delta is not None
                else "No daily comparison yet"
            )
            if signal == "Breakout":
                why.append("Created within 7 days")
            if mentions:
                why.append(
                    f"{mentions} community feed" + ("s" if mentions != 1 else "")
                )
            if recent:
                why.append("Release " + tag)
            if authors is not None and now - checked < DAY:
                why.append(
                    f"{authors} linked authors in {commits} sampled commits this week"
                )
            g.update(
                signal=signal,
                stars=stars,
                delta=delta,
                reason=" · ".join(why),
                release_url=url if recent else "",
                observed=dt.datetime.fromtimestamp(ts, dt.UTC).strftime(
                    "%d %b %H:%M UTC"
                ),
            )
        if (
            re.search(
                r"offensive framework|jailbreak|remove refusals|uncensored",
                g["title"] + " " + g["body"] + " " + topic,
                re.I,
            )
            and g["signal"] != "Other"
        ):
            g["signal"] = "Watch"
        g["qualified"] = g["signal"] in ("Trending", "Release", "Breakout")
        output.append(g)

    def rank(g):
        return (
            g["qualified"],
            g["signal"] == "Trending",
            g["mentions"] >= 2,
            g["delta"] or 0,
            bool(g["release_url"]),
            g["stars"] or 0,
            g["score"],
        )

    return sorted(output, key=rank, reverse=True)


def refresh(db, now):
    from scout import save, shortlist, initialize, feed

    initialize(db)
    setup(db)
    # A standalone refresh can also pick up the newest GitHub search results.
    if not db.execute("select 1 from repo_stats where at>=?", (now - 120,)).fetchone():
        for url, title, body, ts in feed("github", now - 7 * DAY, db, now):
            save(db, "github", url, title, body, ts, now)
    db.commit()
    keys = {PREFIX + r.lower() for r in TRACK}
    keys.update(
        g["topic"].split("/releases/tag/")[0]
        for g in shortlist(db, now)
        if g["topic"].startswith(PREFIX)
    )
    last = dict(db.execute("select topic,max(at) from repo_stats group by topic"))
    failures = 0
    calls = 0

    def api(key, suffix=""):
        nonlocal calls, failures
        if calls >= 44:
            return None
        name = key[len(PREFIX) :]
        if not re.fullmatch("[a-z0-9_-]+/[a-z0-9_.-]+", name):
            return None
        calls += 1
        try:
            headers = {"User-Agent": "SlopLetterScout/1"}
            token = os.getenv("GITHUB_TOKEN", "").strip()
            if token:
                headers["Authorization"] = "Bearer " + token
            req = Request(
                "https://api.github.com/repos/" + name + suffix,
                headers=headers,
            )
            with urlopen(req, timeout=10) as res:
                if int(res.headers.get("X-RateLimit-Remaining", "60")) <= 5:
                    calls = 44
                return json.load(res)
        except HTTPError as exc:
            failures += 1
            if exc.code in (403, 429):
                calls = 44
        except (ValueError, OSError):
            failures += 1

    for key in sorted(
        keys,
        key=lambda k: (k not in {PREFIX + x.lower() for x in TRACK}, last.get(k, 0), k),
    ):
        if now - last.get(key, 0) < 3600:
            continue
        data = api(key)
        if data:
            snapshot(db, key, data, now)
    db.commit()
    recent = db.execute(
        """select topic,stars from repo_stats where at>=? and stars>=100
    and (topic,at) in (select topic,max(at) from repo_stats group by topic) order by stars desc limit 10""",
        (now - 3600,),
    ).fetchall()
    since = dt.datetime.fromtimestamp(now - 7 * DAY, dt.UTC).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )
    for key, stars in recent:
        if calls >= 44:
            break
        releases = api(key, "/releases?per_page=5")
        if releases is None:
            continue
        release = next(
            (
                x
                for x in releases
                if x.get("published_at")
                and not x.get("prerelease")
                and not x.get("draft")
            ),
            None,
        )
        published = timestamp(release["published_at"]) if release else 0
        tag = release["tag_name"] if release else ""
        link = release["html_url"] if release else ""
        if published >= now - 7 * DAY and stars >= 5000 and link.startswith(PREFIX):
            save(
                db,
                "release",
                key,
                key[len(PREFIX) :] + " " + tag,
                "New stable release",
                published,
                now,
            )
        commits = api(key, "/commits?per_page=100&since=" + since)
        authors = (
            len(
                {
                    x["author"]["login"]
                    for x in commits
                    if x.get("author") and x["author"].get("type") == "User"
                }
            )
            if commits is not None
            else None
        )
        db.execute(
            "insert or replace into repo_events values(?,?,?,?,?,?,?)",
            (
                key,
                published,
                tag,
                link,
                authors,
                len(commits) if commits is not None else None,
                now,
            ),
        )
        db.commit()
    return db.execute("select count(*) from repo_stats where at=?", (now,)).fetchone()[
        0
    ], failures


if __name__ == "__main__":
    from scout import DATA

    with sqlite3.connect(DATA / "scout.db") as db:
        print("observations, errors", refresh(db, int(time.time())))
