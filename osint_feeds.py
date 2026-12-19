"""Public discussion, daily paper and AI lab feeds for Slop Letter."""

import html
import json
import re
import sqlite3
import time
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree

import osint_sources as sources

LAB_FEEDS = {
    "huggingface": "https://huggingface.co/blog/feed.xml",
    "openai": "https://openai.com/news/rss.xml",
    "deepmind": "https://deepmind.google/blog/rss.xml",
    "ollama": "https://ollama.com/blog/rss.xml",
}
ENGINEER_FEEDS = {
    "simonwillison": "https://simonwillison.net/atom/everything/",
    "interconnects": "https://www.interconnects.ai/feed",
    "ahead_of_ai": "https://magazine.sebastianraschka.com/feed",
    "latent_space": "https://www.latent.space/feed",
    "anthropic_eng": "https://www.anthropic.com/engineering/rss.xml",
}
HN = "https://news.ycombinator.com/item?id="


def setup(db):
    sources.setup(db)
    db.execute("""CREATE TABLE IF NOT EXISTS community_notes(
        topic text not null, source text not null, author text not null,
        quote text not null, url text not null, at integer not null,
        primary key(topic, url))""")


def _get(url):
    request = Request(url, headers={"User-Agent": "SlopLetterScout/0.2"})
    with urlopen(request, timeout=10) as response:
        return response.read()


def _plain(text):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text or "")).split())


def _stamp(value, now):
    if value:
        try:
            return sources._stamp(value)
        except (ValueError, TypeError, OverflowError):
            try:
                return int(parsedate_to_datetime(value).timestamp())
            except (ValueError, TypeError, OverflowError, AttributeError):
                pass
    return now


def _xml_feeds(now, source, feeds, limit):
    rows, errors = [], []
    for name, endpoint in feeds:
        try:
            root = ElementTree.fromstring(_get(endpoint))
            entries = root.findall("{*}entry") or root.findall("{*}channel/{*}item")
            for entry in entries[:limit]:
                url = next(
                    (link.get("href") or link.text or ""
                     for link in entry.findall("{*}link")
                     if link.get("rel", "alternate") == "alternate"), ""
                ).strip()
                title = _plain(entry.findtext("{*}title"))
                if not url or not title:
                    continue
                body = (entry.findtext("{*}content") or entry.findtext("{*}summary")
                        or entry.findtext("{*}description") or "")
                date = (entry.findtext("{*}published") or entry.findtext("{*}pubDate")
                        or entry.findtext("{*}updated"))
                links = []
                if source == "reddit":
                    for link in sources._links(body):
                        host = urlsplit(link).hostname or ""
                        if host and not re.search(r"(^|\.)(reddit\.com|redd\.it|redditmedia\.com)$", host):
                            links.append(link)
                code = [link for link in links if sources.CODE.match(link)]
                rows.append({
                    "url": url, "source": source, "category": name,
                    "title": title, "summary": _plain(body),
                    "topic": next(iter(code or links), url),
                    "published": _stamp(date, now), "first_seen": now,
                    "meta": {"external_urls": links, "code_urls": code},
                })
        except Exception as exc:  # Keep the remaining feeds independent.
            errors.append(f"{name}: {exc}")
    return rows, "; ".join(errors) or None


def fetch_reddit_rss(now, subreddits=("LocalLLaMA", "ClaudeCode", "MachineLearning"),
                     limit_per_sub=15):
    feeds = [(sub, f"https://www.reddit.com/r/{sub}/hot.rss") for sub in subreddits]
    return _xml_feeds(now, "reddit", feeds, limit_per_sub)


def fetch_ai_lab_feeds(now, feeds=None, limit_per_feed=8):
    if feeds is None:
        feeds = LAB_FEEDS
    if isinstance(feeds, dict):
        feeds = feeds.items()
    return _xml_feeds(now, "ai_labs", feeds, limit_per_feed)


def fetch_engineer_blogs(now, feeds=None, limit_per_feed=6):
    if feeds is None:
        feeds = ENGINEER_FEEDS
    if isinstance(feeds, dict):
        feeds = feeds.items()
    return _xml_feeds(now, "engineer_blogs", feeds, limit_per_feed)


def fetch_hf_trending_models_spaces(now, limit=25):
    errors = []
    for endpoint in (
        f"https://huggingface.co/api/trending?limit={limit}",
        f"https://huggingface.co/api/models?sort=trendingScore&direction=-1&limit={limit}",
    ):
        try:
            data = json.loads(_get(endpoint))
            items = data.get("recentlyTrending") if isinstance(data, dict) else data
            if not isinstance(items, list):
                raise TypeError("Expected trending list")
            rows = []
            for item in items[:limit]:
                if not isinstance(item, dict):
                    continue
                repo = item.get("repoData") or item
                if not isinstance(repo, dict):
                    continue
                kind = item.get("repoType") or item.get("type") or repo.get("type") or "model"
                name = repo.get("modelId") or repo.get("id")
                if not isinstance(name, str) or "/" not in name:
                    name = repo.get("name") or name
                if kind not in ("model", "space") or not isinstance(name, str) or not name:
                    continue
                prefix = "spaces/" if kind == "space" else ""
                url = "https://huggingface.co/" + prefix + name.removeprefix(prefix)
                likes, downloads = repo.get("likes", 0), repo.get("downloads", 0)
                tag = repo.get("pipeline_tag") or repo.get("pipelineTag") or ""
                date = (repo.get("createdAt") or repo.get("lastModified")
                        or repo.get("publishedAt") or item.get("publishedAt"))
                rows.append({
                    "url": url, "topic": url, "source": "hf_trending", "category": kind,
                    "title": repo.get("title") or name,
                    "summary": f"{likes} likes · {downloads} downloads · {tag}".rstrip(" ·"),
                    "published": _stamp(date, now), "first_seen": now,
                    "meta": {"likes": likes, "downloads": downloads, "pipeline_tag": tag},
                })
            if rows or not items:
                return rows, None
            errors.append("No usable trending models or spaces")
        except sources.ERRORS as exc:
            errors.append(str(exc) or type(exc).__name__)
    return [], "; ".join(errors)


def fetch_lobsters_ai(now, limit=25):
    rows = []
    try:
        items = json.loads(_get("https://lobste.rs/t/ai.json"))
        if not isinstance(items, list):
            raise TypeError("Expected Lobsters list")
        for item in items[:limit]:
            if not isinstance(item, dict):
                continue
            comments = item.get("comments_url")
            topic = item.get("url") or comments
            if not topic or not item.get("title"):
                continue
            tags = ", ".join(item.get("tags") or [])
            score, count = item.get("score", 0), item.get("comment_count", 0)
            rows.append({
                # Separate discussion identity from the project it links to.
                "url": comments or topic, "topic": topic, "source": "lobsters",
                "category": "ai", "title": item["title"],
                "summary": f"{tags} · score {score} · {count} comments",
                "published": _stamp(item.get("created_at"), now), "first_seen": now,
                "meta": {"comments_url": comments},
            })
        return rows, None
    except sources.ERRORS as exc:
        return rows, str(exc) or type(exc).__name__


def fetch_hf_daily_papers(now, limit=25):
    rows = []
    try:
        data = json.loads(_get("https://huggingface.co/api/daily_papers"))
        if not isinstance(data, list):
            raise TypeError("Expected daily papers list")
        for item in data[:limit]:
            paper = item.get("paper") or item
            pid = paper.get("id")
            title = paper.get("title") or item.get("title")
            if not pid or not title:
                continue
            repo = paper.get("githubRepo") or item.get("githubRepo") or ""
            arxiv = f"https://arxiv.org/abs/{pid}"
            url = f"https://huggingface.co/papers/{pid}"
            rows.append({
                "url": url, "source": "hf_papers", "category": "paper",
                "title": title, "summary": paper.get("summary") or item.get("summary") or "",
                "topic": repo or arxiv, "first_seen": now,
                "published": _stamp(paper.get("publishedAt") or item.get("publishedAt"), now),
                "meta": {
                    "upvotes": paper.get("upvotes", item.get("upvotes")) or 0,
                    "paper_has_code": bool(repo), "code_urls": [repo] if repo else [],
                    "arxiv_url": arxiv, "hf_url": url,
                },
            })
        return rows, None
    except sources.ERRORS as exc:
        return rows, str(exc) or type(exc).__name__


def _stories(db, limit):
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    queries = []
    if "osint_items" in tables:
        queries.append("""SELECT url,topic,published,meta FROM osint_items
            WHERE source='launch_hn' OR meta LIKE '%"objectID"%'""")
    if "items" in tables:
        queries.append("""SELECT url,topic,published,NULL FROM items
            WHERE source IN ('hn','launch_hn')""")
    stories = {}
    if queries and limit > 0:
        for url, topic, _, meta in db.execute(" UNION ALL ".join(queries) + " ORDER BY published DESC"):
            try:
                story = (json.loads(meta or "{}") or {}).get("objectID")
            except (ValueError, AttributeError):
                story = None
            if not story:
                match = re.search(r"news\.ycombinator\.com/item\?id=(\d+)", url or "")
                story = match[1] if match else ""
            if str(story).isdigit():
                stories.setdefault(str(story), topic or url or HN + str(story))
            if len(stories) >= limit:
                break
    return stories


def fetch_hn_comments(db, now, limit=10):
    rows, errors = [], []
    try:
        stories = _stories(db, limit)
    except sqlite3.Error as exc:
        return [], str(exc)
    for story, topic in stories.items():
        try:
            data = json.loads(_get(f"https://hn.algolia.com/api/v1/items/{story}"))
            count = 0
            for child in data.get("children") or []:
                quote = _plain(child.get("text"))
                if len(quote) < 80 or not child.get("id"):
                    continue
                rows.append({
                    "topic": topic, "source": "hn", "author": child.get("author") or "",
                    "quote": quote[:280], "url": HN + str(child["id"]),
                    "at": _stamp(child.get("created_at_i") or child.get("created_at"), now),
                })
                count += 1
                if count == 3:
                    break
        except sources.ERRORS as exc:
            errors.append(f"{story}: {exc}")
    return rows, "; ".join(errors) or None


def collect_extended(db, now=None):
    now = int(time.time()) if now is None else now
    setup(db)
    health = {}
    for source, fetch in (
        ("reddit", fetch_reddit_rss),
        ("hf_papers", fetch_hf_daily_papers),
        ("ai_labs", fetch_ai_lab_feeds),
        ("hn_comments", fetch_hn_comments),
        ("hf_trending", fetch_hf_trending_models_spaces),
        ("lobsters", fetch_lobsters_ai),
        ("engineer_blogs", fetch_engineer_blogs),
    ):
        try:
            rows, error = fetch(db, now) if source == "hn_comments" else fetch(now)
            with db:
                if source == "hn_comments":
                    db.executemany("""INSERT INTO community_notes(topic,source,author,quote,url,at)
                        VALUES (:topic,:source,:author,:quote,:url,:at)
                        ON CONFLICT(topic,url) DO UPDATE SET source=excluded.source,
                        author=excluded.author, quote=excluded.quote, at=excluded.at""", rows)
                else:
                    for row in rows:
                        sources._save_item(db, row)
            health[source] = {"count": len(rows), "error": error}
        except Exception as exc:  # Isolate feed and storage failures.
            health[source] = {"count": 0, "error": str(exc) or type(exc).__name__}
    return health


def list_community_notes(db, topic=None, limit=20):
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    try:
        cursor.execute("""SELECT * FROM community_notes WHERE (? IS NULL OR topic=?)
            ORDER BY at DESC, url, topic LIMIT ?""", (topic, topic, limit))
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return []
        raise
    return [dict(row) for row in cursor]
