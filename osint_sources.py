"""Public startup, paper and emerging repository feeds for Slop Letter."""

import datetime as dt
import html
import json
import os
import re
import sqlite3
import time
from http.client import HTTPException
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree

DAY = 86400
ERRORS = (
    OSError,
    HTTPException,
    ValueError,
    TypeError,
    KeyError,
    AttributeError,
    OverflowError,
    ElementTree.ParseError,
)
LINK = re.compile(r"""https?://[^\s<>"'\]]+""", re.IGNORECASE)
REPO = re.compile(r"https?://(?:www\.)?github\.com/[\w.-]+/[\w.-]+", re.IGNORECASE)
CODE = re.compile(r"https?://(?:www\.)?(?:github\.com|huggingface\.co)/", re.IGNORECASE)


def setup(db):
    db.execute("""CREATE TABLE IF NOT EXISTS startups(
        id text primary key, name text, batch text, one_liner text, url text,
        repo_url text, source text, tags text, launched_at integer,
        first_seen integer, score integer default 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS osint_items(
        url text primary key, source text, title text, summary text, topic text,
        category text, published integer, first_seen integer, meta text)""")


def _get(url, **params):
    if params:
        url += "?" + urlencode(params, quote_via=quote)
    headers = {"User-Agent": "SlopLetterScout/0.1"}
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if token and url.startswith("https://api.github.com/"):
        headers["Authorization"] = "Bearer " + token
    request = Request(url, headers=headers)
    with urlopen(request, timeout=10) as response:
        return response.read()


def _stamp(value):
    if not value:
        return 0
    if str(value).isdigit():
        return int(value)
    return int(dt.datetime.fromisoformat(value).timestamp())


def _links(text):
    return [s.rstrip(".,;:!)}") for s in LINK.findall(html.unescape(text))]


def _repo(text):
    match = REPO.search(text)
    return match.group().rstrip(".").removesuffix(".git") if match else ""


def _batch_key(row):
    batch = row["batch"].lower()
    year = re.search(r"\d{2,4}", batch)
    season = re.match(r"[a-z]+", batch)
    seasons = {
        "w": 1,
        "winter": 1,
        "p": 2,
        "spring": 2,
        "s": 3,
        "summer": 3,
        "f": 4,
        "fall": 4,
    }
    return (
        int(year.group()[-2:]) if year else -1,
        seasons.get(season.group(), 0) if season else 0,
        row["launched_at"],
    )


def fetch_yc_ai_startups(now, limit=40):
    try:
        data = json.loads(
            _get("https://yc-oss.github.io/api/tags/artificial-intelligence.json")
        )
        if not isinstance(data, list):
            raise TypeError("Expected YC company list")
        rows = []
        for x in data:
            if not isinstance(x, dict) or not x.get("name"):
                continue
            url = x.get("website") or x.get("url") or ""
            key = x.get("id") or x.get("slug") or url or x["name"]
            rows.append(
                {
                    "id": f"yc:{key}",
                    "name": x["name"],
                    "batch": x.get("batch") or "",
                    "one_liner": x.get("one_liner") or "",
                    "url": url,
                    "source": "yc",
                    "repo_url": _repo(x.get("github_url") or url)
                    or _repo(x.get("long_description") or ""),
                    "tags": x.get("tags") or [],
                    "launched_at": _stamp(x.get("launched_at")),
                    "first_seen": now,
                    "score": 0,
                }
            )
        return sorted(rows, key=_batch_key, reverse=True)[:limit], None
    except ERRORS as exc:
        return [], str(exc) or type(exc).__name__


def _hn_startup(hit, now):
    title = hit.get("title") or ""
    prefix = re.match(r"(Launch|Show) HN\s*:\s*(.+)", title, re.IGNORECASE)
    if not prefix or not hit.get("objectID"):
        return None
    parts = re.split(r"\s+[-–—]\s+|:\s+", prefix[2], maxsplit=1)
    name = parts[0]
    description = parts[1] if len(parts) > 1 else ""
    batch = re.search(r"\(YC\s+([WPSF]\d{2})\)", name, re.IGNORECASE)
    text = (hit.get("url") or "") + " " + (hit.get("story_text") or "")
    links = _links(text)
    repo = next((_repo(link) for link in links if REPO.match(link)), "")
    site = next((link for link in links if not REPO.match(link)), "")
    discussion = "https://news.ycombinator.com/item?id=" + str(hit["objectID"])
    return {
        "id": f"hn:{hit['objectID']}",
        "name": name[: batch.start()].strip() if batch else name.strip(),
        "batch": batch[1].upper() if batch else "",
        "one_liner": description,
        "url": site or repo or discussion,
        "repo_url": repo,
        "source": "launch_hn",
        "tags": [prefix[1] + " HN"],
        "launched_at": _stamp(hit.get("created_at_i") or hit.get("created_at")),
        "first_seen": now,
        "score": hit.get("points") or 0,
        "discussion": discussion,
        "title": title,
    }


def fetch_launch_hn_ai(now, limit=30):
    rows = {}
    errors = []
    for query in ("Launch HN AI", "Show HN AI"):
        try:
            raw = _get(
                "https://hn.algolia.com/api/v1/search_by_date",
                query=query,
                tags="story",
                hitsPerPage=limit,
            )
            for hit in json.loads(raw)["hits"]:
                row = _hn_startup(hit, now)
                if row:
                    rows[row["id"]] = row
        except ERRORS as exc:
            errors.append(f"{query}: {exc}")
    newest = sorted(rows.values(), key=lambda row: row["launched_at"], reverse=True)
    return newest[:limit], "; ".join(errors) or None


def fetch_arxiv_ai(now, categories=("cs.AI", "cs.LG"), limit=25):
    try:
        raw = _get(
            "https://export.arxiv.org/api/query",
            search_query=" OR ".join("cat:" + cat for cat in categories),
            sortBy="submittedDate",
            sortOrder="descending",
            max_results=limit,
        )
        rows = []
        for entry in ElementTree.fromstring(raw).findall("{*}entry")[:limit]:
            url = entry.findtext("{*}id", "").strip()
            if not url:
                continue
            title = " ".join(entry.findtext("{*}title", "").split())
            summary = " ".join(entry.findtext("{*}summary", "").split())
            links = [link for link in _links(summary) if CODE.match(link)]
            rows.append(
                {
                    "url": url,
                    "source": "arxiv",
                    "title": title,
                    "summary": summary,
                    "topic": links[0] if links else url,
                    "category": "paper",
                    "published": _stamp(entry.findtext("{*}published")),
                    "first_seen": now,
                    "meta": {"paper_has_code": bool(links), "code_urls": links},
                }
            )
        return rows, None
    except ERRORS as exc:
        return [], str(exc) or type(exc).__name__


def fetch_github_emerging(now, limit=25):
    since = now - 14 * DAY
    date = dt.datetime.fromtimestamp(since, dt.UTC).date().isoformat()
    try:
        raw = _get(
            "https://api.github.com/search/repositories",
            q=f"AI OR agent OR MCP created:>={date} stars:>=25",
            sort="stars",
            order="desc",
            per_page=limit,
        )
        rows = []
        for repo in json.loads(raw)["items"]:
            published = _stamp(repo["created_at"])
            stars = repo["stargazers_count"]
            if stars < 25 or not since <= published <= now:
                continue
            url = repo["html_url"]
            rows.append(
                {
                    "url": url,
                    "topic": url,
                    "source": "github_emerging",
                    "category": "repo",
                    "title": repo["full_name"],
                    "summary": repo.get("description") or "",
                    "published": published,
                    "first_seen": now,
                    "meta": {"stars": stars, "language": repo.get("language")},
                }
            )
        return rows[:limit], None
    except ERRORS as exc:
        return [], str(exc) or type(exc).__name__


def _save_startup(db, row):
    db.execute(
        """INSERT INTO startups
        (id,name,batch,one_liner,url,repo_url,source,tags,launched_at,first_seen,score)
        VALUES (:id,:name,:batch,:one_liner,:url,:repo_url,:source,:tags,:launched_at,:first_seen,:score)
        ON CONFLICT(id) DO UPDATE SET
        name=excluded.name, batch=excluded.batch, one_liner=excluded.one_liner,
        url=excluded.url, repo_url=excluded.repo_url, tags=excluded.tags,
        launched_at=excluded.launched_at, score=excluded.score,
        first_seen=min(startups.first_seen,excluded.first_seen)""",
        dict(row, tags=json.dumps(row["tags"])),
    )


def _save_item(db, row):
    db.execute(
        """INSERT INTO osint_items
        (url,source,title,summary,topic,category,published,first_seen,meta)
        VALUES (:url,:source,:title,:summary,:topic,:category,:published,:first_seen,:meta)
        ON CONFLICT(url) DO UPDATE SET
        source=excluded.source, title=excluded.title, summary=excluded.summary,
        topic=excluded.topic, category=excluded.category, published=excluded.published,
        meta=excluded.meta, first_seen=min(osint_items.first_seen,excluded.first_seen)""",
        dict(row, meta=json.dumps(row["meta"])),
    )


def collect_all(db, now=None):
    now = int(time.time()) if now is None else now
    setup(db)
    health = {}
    for source, fetch in (
        ("yc", fetch_yc_ai_startups),
        ("launch_hn", fetch_launch_hn_ai),
        ("arxiv", fetch_arxiv_ai),
        ("github_emerging", fetch_github_emerging),
    ):
        try:
            rows, error = fetch(now)
            with db:
                for row in rows:
                    if source in ("yc", "launch_hn"):
                        _save_startup(db, row)
                    if source == "launch_hn":
                        # Keep the discussion distinct from the linked repository.
                        _save_item(
                            db,
                            {
                                "url": row["discussion"],
                                "source": source,
                                "title": row["title"],
                                "summary": row["one_liner"],
                                "topic": row["repo_url"] or row["url"],
                                "category": "launch",
                                "published": row["launched_at"],
                                "first_seen": now,
                                "meta": {
                                    "site": row["url"],
                                    "repo_url": row["repo_url"],
                                },
                            },
                        )
                    elif source != "yc":
                        _save_item(db, row)
            health[source] = {"count": len(rows), "error": error}
        except Exception as exc:  # noqa: BLE001 - isolate failures between feeds
            health[source] = {"count": 0, "error": str(exc) or type(exc).__name__}
    return health


def _read(db, sql, params, json_column):
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    rows = [dict(row) for row in cursor.execute(sql, params)]
    for row in rows:
        row[json_column] = json.loads(row[json_column])
    return rows


def list_startups(db, limit=30, batch=None):
    return _read(
        db,
        """SELECT * FROM startups WHERE (? IS NULL OR batch=?)
        ORDER BY launched_at DESC, first_seen DESC, id LIMIT ?""",
        (batch, batch, limit),
        "tags",
    )


def list_osint_items(db, days=7, source=None, limit=100):
    return _read(
        db,
        """SELECT * FROM osint_items
        WHERE published>=? AND (? IS NULL OR source=?)
        ORDER BY published DESC, first_seen DESC, url LIMIT ?""",
        (int(time.time()) - days * DAY, source, source, limit),
        "meta",
    )


if __name__ == "__main__":
    path = Path(__file__).resolve().parent / "data" / "scout.db"
    path.parent.mkdir(exist_ok=True)
    db = sqlite3.connect(path)
    try:
        print(json.dumps(collect_all(db)))
    finally:
        db.close()
