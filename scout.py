"""Private, read-only AI discovery pilot."""

import datetime as dt
import fcntl
import signals_repo as signals
from followup import research
import json
import re
import sqlite3
import subprocess
import time
from pathlib import Path
from urllib.parse import urlsplit, urlencode, quote
from urllib.request import urlopen, Request
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
REPORTS = ROOT / "reports"
DAY = 86400
SOCIAL = {"/free/reddit/subreddit-posts", "/free/x/search"}
AI = re.compile(
    r"\b(ai|llms?|agentic|agents?|inference|transformers?|embeddings?|fine.tun\w*|claude|codex|gpt|gemini|qwen\w*|deepseek|llama|mcp|rag|diffusion|mlx|vllm|generative|asr|tts)\b",
    re.I,
)


def canonical(url):
    try:
        parts = urlsplit(url.strip().rstrip(".,;)"))
        host = parts.hostname
        if (
            parts.scheme not in ("http", "https")
            or not host
            or not re.fullmatch(r"[a-z0-9.-]+", host)
        ):
            return ""
        path = parts.path.rstrip("/")
        if host == "github.com":
            path = path.removesuffix(".git").lower()
        if host == "news.ycombinator.com" and re.fullmatch(r"id=\d+", parts.query):
            path += "?" + parts.query
        return "https://" + host + quote(path, safe="/%-._~?=")
    except ValueError:
        return ""


def eligible(text):
    return bool(AI.search(text))


def initialize(db):
    db.execute("""CREATE TABLE IF NOT EXISTS items(
        source TEXT, url TEXT PRIMARY KEY, title TEXT, body TEXT,
        published INTEGER, first INTEGER, topic TEXT)""")


def save(db, source, url, title, body, published, now):
    initialize(db)
    url = canonical(url)
    if not url or not now - 7 * DAY <= published <= now + 300:
        return
    topic = url
    for target in [url] + re.findall(r"https://[^\s<>\]]+", body):
        link = canonical(target)
        if re.fullmatch(
            r"https://(github.com|huggingface.co)/[\w.-]+/[\w.-]+(?:/releases/tag/[\w.-]+)?",
            link,
        ):
            topic = link
            break
    db.execute(
        """INSERT INTO items VALUES (?,?,?,?,?,?,?)
        ON CONFLICT(url) DO UPDATE SET title=excluded.title, body=excluded.body,
        topic=excluded.topic, published=excluded.published""",
        (source, url, title, body[:1500], published, now, topic),
    )


def shortlist(db, now):
    groups = {}
    for src, url, title, body, ts, first, key in db.execute(
        "SELECT * FROM items WHERE published>=? ORDER BY published DESC,url",
        (now - 7 * DAY,),
    ):
        g = groups.setdefault(
            key, dict(topic=key, links={}, first=first, latest=ts, priority=-1)
        )
        g["links"].setdefault(src, url)
        g["first"] = min(first, g["first"])
        priority = (
            2 if src in ("github", "huggingface") else int(src in ("hn", "arxiv"))
        )
        if priority > g["priority"]:
            g.update(priority=priority, title=title, body=body)
    for g in groups.values():
        release = bool(
            re.search(
                r"\b(released?|launch\w*|open.source|show hn|introducing|shipped|weights|cli|toolkit|sdk)\b",
                g["title"] + " " + g["body"],
                re.I,
            )
        )
        g["score"] = (
            3 * g["priority"]
            + 4 * min(2, len(g["links"]) - 1)
            + 3 * release
            + 2
            * (
                g["topic"].startswith(
                    ("https://github.com/", "https://huggingface.co/")
                )
            )
            + max(0, 4 - (now - g["latest"]) // DAY)
        )
    return sorted(
        groups.values(), key=lambda g: (g["score"], g["latest"]), reverse=True
    )


def free(row, endpoint):
    return (
        endpoint in SOCIAL
        and row.get("provider") == "sft"
        and row.get("endpoint") == endpoint
        and row.get("price")
        == {"type": "PER_CALL", "amount": {"value": 0, "currency": "USD"}}
    )


def budget(db, now):
    db.execute("CREATE TABLE IF NOT EXISTS calls(t INTEGER)")
    hour, day = db.execute(
        "SELECT count(*) FILTER(WHERE t>?),count(*) FROM calls WHERE t>?",
        (now - 3600, now - DAY),
    ).fetchone()
    if hour >= 20 or day >= 40:
        return False
    db.execute("INSERT INTO calls VALUES (?)", (now,))
    db.commit()
    return True


def monid(action, endpoint, *args):
    p = subprocess.run(
        ["monid", action, "-p", "sft", "-e", endpoint, "-j", *args],
        capture_output=True,
        timeout=100,
    )
    if p.returncode:
        try:
            code = json.loads(p.stdout or p.stderr)["error"]["code"]
        except (ValueError, TypeError, KeyError):
            code = "unknown"
        raise RuntimeError(
            f"Monid {action} failed ({code}), remaining social requests paused"
        )
    return json.loads(p.stdout)


def social(db, endpoint, params):
    if not free(monid("inspect", endpoint), endpoint) or not budget(
        db, int(time.time())
    ):
        raise RuntimeError("price or budget guard")
    result = monid("run", endpoint, "-i", json.dumps(params))
    if (
        not free(result, endpoint)
        or result["billing"]["reportedCost"]["value"] != 0
        or result["status"] != "COMPLETED"
    ):
        raise RuntimeError("unverified run or cost")
    for post in result["output"]["posts"]:
        body = post.get("text") or ""
        yield (
            post["url"],
            post.get("title") or body[:130],
            body,
            stamp(post["postedAt"]),
        )


def stamp(s):
    return int(dt.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())


def get(base, **args):
    req = Request(
        base + "?" + urlencode(args), headers={"User-Agent": "SlopLetterScout/0.1"}
    )
    with urlopen(req, timeout=25) as r:
        return r.read(6000000)


def feed(src, since, db=None, now=None):
    date = dt.datetime.fromtimestamp(since, dt.UTC).date().isoformat()
    if src == "github":
        for topic in ["llm", "ai-agents"]:
            data = get(
                "https://api.github.com/search/repositories",
                q=f"topic:{topic} created:>={date} stars:>=3",
                sort="stars",
                per_page=25,
            )
            for x in json.loads(data)["items"]:
                if db is not None:
                    signals.snapshot(db, canonical(x["html_url"]), x, now)
                yield (
                    x["html_url"],
                    x["full_name"],
                    x["description"] or "",
                    stamp(x["created_at"]),
                )
    elif src == "huggingface":
        for x in json.loads(
            get(
                "https://huggingface.co/api/models",
                sort="trendingScore",
                direction=-1,
                limit=100,
            )
        ):
            if x.get("createdAt"):
                yield (
                    "https://huggingface.co/" + x["id"],
                    x["id"],
                    x.get("pipeline_tag") or "",
                    stamp(x["createdAt"]),
                )
    elif src == "hn":
        data = get(
            "https://hn.algolia.com/api/v1/search",
            tags="show_hn",
            numericFilters=f"created_at_i>{since}",
            hitsPerPage=100,
        )
        for x in json.loads(data)["hits"]:
            if eligible(x["title"]):
                yield (
                    "https://news.ycombinator.com/item?id=" + x["objectID"],
                    x["title"],
                    x.get("url") or "",
                    x["created_at_i"],
                )
    else:
        raw = get(
            "https://export.arxiv.org/api/query",
            search_query="cat:cs.CL",
            sortBy="submittedDate",
            sortOrder="descending",
            max_results=20,
        )
        for x in ElementTree.fromstring(raw).findall("{*}entry"):
            yield (
                x.findtext("{*}id"),
                x.findtext("{*}title"),
                "",
                stamp(x.findtext("{*}published")),
            )


def collect(db, now):
    day = dt.datetime.fromtimestamp(now - 3 * DAY, dt.UTC).date().isoformat()
    streams = [
        (s, s, feed(s, now - 7 * DAY, db, now))
        for s in ["github", "huggingface", "hn", "arxiv"]
    ]
    for sub, sort in [
        ("LocalLLaMA", "new"),
        ("LocalLLaMA", "hot"),
        ("ClaudeCode", "new"),
    ]:
        streams.append(
            (
                sub + " " + sort,
                "reddit",
                social(
                    db,
                    "/free/reddit/subreddit-posts",
                    dict(subreddit=sub, sort=sort, limit=25),
                ),
            )
        )
    streams.append(
        (
            "X",
            "x",
            social(
                db,
                "/free/x/search",
                dict(query=f"open source AI github released after:{day}", limit=10),
            ),
        )
    )
    health = {}
    paused = False
    for name, src, rows in streams:
        count = 0
        if paused and src in ("reddit", "x"):
            health[name] = "paused"
            continue
        try:
            for url, title, body, ts in rows:
                if now - 7 * DAY <= ts <= now + 300 and canonical(url) and title:
                    save(db, src, url, title, body, ts, now)
                    count += 1
            health[name] = str(count)
        except Exception as e:
            health[name] = f"{count} before error: {type(e).__name__} {str(e)[:100]}"
            if src in ("reddit", "x"):
                paused = True
        db.commit()
        print(name, health[name], flush=True)
    return health


def clean(text):
    text = re.sub(r"https?://\S+", "", text)
    return " ".join(re.sub(r"[<>\[\]*_#`\\|]", " ", text).split())[:170]


def report(db, now, health):
    picks = signals.enrich(db, shortlist(db, now), now)
    date = dt.datetime.fromtimestamp(now, dt.UTC).strftime("%Y-%m-%d-%H%M")
    lines = [
        "# Slop Letter · Discovery desk",
        "",
        f"{date} UTC · {len(picks)} distinct leads over seven days",
        "",
        "These are leads for review. Descriptions come from the sources. A second link can repeat the same claim.",
        "",
        "## Collection",
        "",
        "Counts below cover this pass before deduplication. Shortlists include saved leads from earlier passes.",
        "",
    ]
    lines.extend(
        f"- {source} — {clean(str(status))}" for source, status in health.items()
    )
    try:
        context = research(DATA, date[:10], picks)
        if context:
            lines.extend(
                [
                    "",
                    "## Last30days · " + clean(context["query"]),
                    "",
                    "Source status — " + clean(str(context["source_status"])),
                    "",
                ]
            )
            for item in context["results"][:6]:
                if canonical(item["url"]):
                    lines.append(
                        f"- [{clean(item['title'])}]({canonical(item['url'])})"
                    )
    except Exception as e:
        lines.extend(["", f"Last30days unavailable ({type(e).__name__})"])
    lines.extend(
        [
            "",
            "## Repository signals",
            "",
            "Projects to investigate. No daily change is inferred from a single observation.",
            "",
        ]
    )
    seen = set()
    for g in picks:
        if not g["qualified"] or re.search(
            r"offensive framework|jailbreak|remove refusals",
            g["title"] + " " + g["body"],
            re.I,
        ):
            continue
        seen.add(g["topic"])
        lines.append(
            f"- **{g['signal']}** [{clean(g['title'])}]({g['topic']}) — {clean(g['reason'])}"
            + (f" [Release notes]({g['release_url']})" if g["release_url"] else "")
        )
    if not seen:
        lines.append("No qualifying repository signals yet.")
    for heading, source, limit in [
        ("Across feeds", None, 4),
        ("New model uploads", "huggingface", 4),
        ("Show HN", "hn", 3),
        ("Community tips", "reddit", 3),
        ("From X", "x", 2),
        ("Papers", "arxiv", 2),
    ]:
        section = []
        for g in picks:
            if re.search(
                r"offensive framework|jailbreak|remove refusals",
                g["title"] + " " + g["body"],
                re.I,
            ):
                continue
            if (
                g["signal"] != "Other"
                or g["topic"] in seen
                or (source and source not in g["links"])
                or (not source and len(g["links"]) < 2)
            ):
                continue
            seen.add(g["topic"])
            name = clean(g["title"]) or "Untitled"
            body = clean(g["body"])
            links = " · ".join(
                f"[{src}]({url})"
                for src, url in g["links"].items()
                if url != g["topic"]
            )
            first = dt.datetime.fromtimestamp(g["first"], dt.UTC).strftime("%b %d")
            desc = (
                " — " + body
                if body and not body.startswith(name) and source not in ("reddit", "x")
                else ""
            )
            section.append(
                f"- [{name}]({g['topic']}){desc} · first seen {first}"
                + (" · " + links if links else "")
            )
            if len(section) >= limit:
                break
        if section:
            lines.extend(["", f"## {heading}", "", *section])
    if not picks:
        lines.extend(["", "No recent leads. Check source health."])
    content = "\n".join(lines) + "\n"
    for filename in (date + ".md", "latest.md"):
        tmp = REPORTS / (filename + ".tmp")
        tmp.write_text(content)
        tmp.replace(REPORTS / filename)
    print(date, len(picks), "leads", flush=True)


def main():
    DATA.mkdir(exist_ok=True)
    REPORTS.mkdir(exist_ok=True)
    with (DATA / "lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        db = sqlite3.connect(DATA / "scout.db")
        now = int(time.time())
        initialize(db)
        health = collect(db, now)
        try:
            count, errors = signals.refresh(db, now)
            health["GitHub observations"] = (
                str(count) + " checked, " + str(errors) + " request failures"
            )
        except Exception as exc:
            health["GitHub observations"] = type(exc).__name__
        report(db, now, health)
        db.close()
        if not any(value.isdigit() and int(value) > 0 for value in health.values()):
            raise SystemExit("No successful feed returned leads")


if __name__ == "__main__":
    main()
