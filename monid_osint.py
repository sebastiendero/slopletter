"""Headless, free-only Monid feeds. Inject runner(argv) -> JSON dict for offline use."""

import argparse
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import time
from urllib.parse import urlsplit

import osint_feeds as feeds
import osint_sources as sources
from research_enricher import clean_readme, extract_github_slug


X = ("sft", "/free/x/search")
REPLIES = ("sft", "/free/x/replies")
SUB = ("sft", "/free/reddit/subreddit-posts")
REDDIT = ("sft", "/free/reddit/search")
SEARCH = ("tinyfish", "/free/search")
FETCH = ("tinyfish", "/free/fetch")
FREE = frozenset((X, REPLIES, SUB, REDDIT, SEARCH, FETCH))


class Unavailable(Exception):
    pass


def _cli(argv):
    if not os.getenv("MONID_API_KEY", "").strip() or not shutil.which("monid"):
        raise Unavailable
    proc = subprocess.run(argv, capture_output=True, stdin=subprocess.DEVNULL, timeout=45)
    if proc.returncode:
        if re.search(rb"unauth|auth_required|not logged|api[_ -]?key|401", proc.stderr + proc.stdout, re.I):
            raise Unavailable
        raise RuntimeError("CLI failed")
    return json.loads(proc.stdout)


def _zero(value):
    return type(value) in (int, float) and value == 0


class FreeRun:
    """Budget counts attempted executions, including timeouts. Never retry a failed inspection."""

    def __init__(self, runner=None, max_calls=18):
        self.runner = runner or _cli
        self.max_calls = max_calls
        self.calls_used = 0
        self.checked = {}
        self.errors = []
        self.unavailable = self.stopped = False

    def request(self, key, **params):
        if self.stopped or self.calls_used >= self.max_calls:
            return []
        if key not in FREE:
            raise ValueError("Endpoint outside free allowlist")
        provider, endpoint = key
        args = ["-p", provider, "-e", endpoint, "-j"]
        try:
            if key not in self.checked:
                self.checked[key] = False
                info = self.runner(["monid", "inspect", *args])
                amount = info["price"]["amount"]
                if not (_zero(amount.get("value")) and amount.get("currency") == "USD"
                        and info.get("provider", provider) == provider
                        and info.get("endpoint", endpoint) == endpoint):
                    raise ValueError("unverified price")
                self.checked[key] = True
            if not self.checked[key]:
                return []
            self.calls_used += 1
            flag = "--query" if key == SEARCH else "-i"
            result = self.runner(["monid", "run", *args, "--wait", flag, json.dumps(params)])
            if "billing" in result:
                self.stopped = True
                if not _zero(result["billing"]["reportedCost"]["value"]):
                    raise ValueError("unverified cost")
                self.stopped = False
            if result.get("status") != "COMPLETED":
                raise ValueError("incomplete run")
            output = result["output"]
            if isinstance(output, dict):
                output = next((output[k] for k in ("replies", "posts", "results", "pages", "data", "items")
                               if isinstance(output.get(k), list)), [])
            return [r for r in output if isinstance(r, dict)]
        except (Unavailable, FileNotFoundError):
            self.unavailable = self.stopped = True
        except Exception as exc:
            # Never include CLI output, input payloads or credentials in logs.
            self.errors.append(f"{endpoint}: {type(exc).__name__}")
        return []


def _session(runner):
    return runner if isinstance(runner, FreeRun) else FreeRun(runner)


def _safe(url):
    if not isinstance(url, str) or not url.startswith("https://") or re.search(r"[\\\s\x00-\x1f]", url):
        return False
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        return (parts.username is None and parts.port in (None, 443)
                and not host.endswith((".local", ".internal", ".localhost", ".lan"))
                and bool(re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,63}", host)))
    except ValueError:
        return False


def _topic(text, fallback):
    domain = hf = ""
    for link in re.findall(r"(?i)\b(?:https?://|(?:github\.com|huggingface\.co)/)[^\s<>\"']+", text):
        url = "https://" + link.split("://")[-1].rstrip(".,;:!?)]}")
        if not _safe(url):
            continue
        slug = extract_github_slug(url)
        if slug:
            return "https://github.com/" + slug.lower()
        parts = urlsplit(url)
        host = parts.hostname.removeprefix("www.")
        path = parts.path.strip("/").split("/")
        if host == "huggingface.co":
            size = 3 if path[0] in ("datasets", "spaces") else 2
            if len(path) >= size:
                hf = "https://huggingface.co/" + "/".join(path[:size])
        elif host not in ("github.com", "x.com", "twitter.com", "t.co", "reddit.com", "redd.it"):
            domain = domain or "https://" + host
    return hf or domain or fallback


def _stamp(row, now):
    return feeds._stamp(row.get("postedAt") or row.get("publishedAt") or row.get("createdAt")
                        or row.get("created_utc"), now)


def _items(rows, source, now):
    items = {}
    for row in rows:
        url = row.get("url") or row.get("link") or row.get("permalink")
        if not _safe(url):
            continue
        body = feeds._plain(str(row.get("text") or row.get("selftext") or row.get("body")
                                or row.get("snippet") or row.get("description") or ""))
        title = feeds._plain(str(row.get("title") or body or url))[:180]
        score = sum(v for k in ("likes", "likeCount", "replyCount", "retweetCount", "score")
                    if type(v := row.get(k)) in (int, float))
        text = f"{title} {body} {row.get('externalUrl', '')}"
        if source == "monid_web":
            text = url + " " + text
        items[url] = dict(url=url, source=source, title=title, summary=body[:1500],
                          topic=_topic(text, url), category="launch", published=_stamp(row, now),
                          first_seen=now, meta={"score": score})
    return list(items.values())


def fetch_x_ai_gems(now, runner=None):
    run = _session(runner)
    yesterday = datetime.fromtimestamp(now, timezone.utc).date() - timedelta(days=1)
    rows = []
    for query in ('"open sourced" github.com AI', '"just launched" (MCP OR "AI agent") github.com',
                  '"switched from" (Cursor OR Ollama OR LangChain OR Claude)'):
        rows.extend(run.request(X, query=f"{query} after:{yesterday}", limit=10))
    return _items(rows, "monid_x", now)


def fetch_x_replies(post_urls, now, runner=None, limit_posts=3):
    run = _session(runner)
    notes = []
    for post in list(dict.fromkeys(post_urls))[:limit_posts]:
        for row in run.request(REPLIES, post=post, limit=20):
            quote = feeds._plain(str(row.get("text") or row.get("body") or ""))[:280]
            if quote and _safe(row.get("url")):
                notes.append(dict(topic=post, source="monid_x", author="", quote=quote,
                                  url=row["url"], at=_stamp(row, now)))
    return notes


def fetch_reddit_ai(now, runner=None):
    run = _session(runner)
    rows = []
    for sub in ("LocalLLaMA", "ClaudeCode", "MachineLearning", "LocalLLM"):
        rows.extend(run.request(SUB, subreddit=sub, sort="hot", limit=20))
    for query in ('"switched from" LLM OR agent', '"open source alternative" AI github'):
        rows.extend(run.request(REDDIT, query=query, sort="new", postedWithin="this-week", limit=15))
    return _items(rows, "monid_reddit", now)


def fetch_web_ai_launches(now, runner=None):
    run = _session(runner)
    rows = []
    for query in ("fresh open-source AI tools GitHub released this week",
                  "YC AI launches indie AI benchmarks this week"):
        rows.extend(run.request(SEARCH, query=query, purpose="Find recent AI launches and primary evidence"))
    return _items(rows, "monid_web", now)


def fetch_pages_markdown(urls, purpose="Extract technical facts, pricing, license, and benchmarks",
                         runner=None):
    pages = {}
    run = _session(runner)
    safe = list(dict.fromkeys(u for u in (urls or []) if _safe(u)))
    for i in range(0, len(safe), 10):
        batch = safe[i:i + 10]
        for row in run.request(FETCH, urls=batch, purpose=purpose):
            url = row.get("url")
            content = row.get("markdown") or row.get("content") or row.get("text")
            if url in batch and isinstance(content, str):
                excerpt = clean_readme(content)
                if excerpt:
                    pages[url] = excerpt
    return pages


def collect_monid_free(db, now=None, runner=None, max_calls=18):
    feeds.setup(db)
    if runner is None and not shutil.which("monid"):
        return dict(skipped=True, reason="monid_unavailable", counts={}, errors=[])
    now = int(time.time()) if now is None else now
    run = FreeRun(runner, max_calls)
    counts = {}
    topics = {}
    for name, fetch in (("monid_x", fetch_x_ai_gems), ("monid_reddit", fetch_reddit_ai),
                        ("monid_web", fetch_web_ai_launches), ("community_notes", fetch_x_replies)):
        try:
            if name == "community_notes":
                rows = fetch(topics, now, run)
                for row in rows:
                    row["topic"] = topics[row["topic"]]
                with db:
                    db.executemany("""INSERT OR REPLACE INTO community_notes(topic,source,author,quote,url,at)
                                      VALUES (:topic,:source,:author,:quote,:url,:at)""", rows)
            else:
                rows = fetch(now, run)
                with db:
                    for row in rows:
                        sources._save_item(db, row)
                if name == "monid_x":
                    rows.sort(key=lambda r: r["meta"]["score"], reverse=True)
                    topics = {r["url"]: r["topic"] for r in rows}
            counts[name] = len(rows)
        except Exception as exc:
            counts[name] = 0
            run.errors.append(f"{name}: {type(exc).__name__}")
        if run.unavailable:
            return dict(skipped=True, reason="monid_unavailable", calls_used=run.calls_used,
                        counts=counts if run.calls_used else {}, errors=run.errors)
    return dict(skipped=False, calls_used=run.calls_used, counts=counts, errors=run.errors)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="data/scout.db", type=Path)
    args = parser.parse_args()
    args.db.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(args.db) as db:
        print(json.dumps(collect_monid_free(db)))
