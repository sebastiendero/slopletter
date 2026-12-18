"""Privacy-safe server-side traffic & AI/MCP/GEO crawler telemetry (zero PII, zero IPs)."""

import json
import re
import sys
from datetime import datetime, timezone
from urllib.parse import urlsplit

AI_CRAWLERS = (
    ("GPTBot", re.compile(r"\bgptbot\b", re.I)),
    ("OAI-SearchBot", re.compile(r"\boai-searchbot\b", re.I)),
    ("ChatGPT-User", re.compile(r"\bchatgpt-user\b", re.I)),
    ("ClaudeBot", re.compile(r"\bclaudebot\b|\banthropic-ai\b|\bclaude-web\b", re.I)),
    ("PerplexityBot", re.compile(r"\bperplexitybot\b|\bperplexity-user\b", re.I)),
    ("Google-Extended", re.compile(r"\bgoogle-extended\b", re.I)),
    ("Applebot-Extended", re.compile(r"\bapplebot-extended\b", re.I)),
    ("CCBot", re.compile(r"\bccbot\b", re.I)),
    ("Meta-ExternalAgent", re.compile(r"\bmeta-externalagent\b", re.I)),
)

SKIP_PREFIXES = ("/static/", "/_vercel/", "/favicon", "/healthz")


def setup(db):
    db.execute(
        """CREATE TABLE IF NOT EXISTS traffic_events(
            day text not null,
            kind text not null,
            path text not null,
            agent text not null default '',
            source text not null default '',
            hits integer not null default 0,
            primary key(day, kind, path, agent, source)
        )"""
    )


def detect_ai_agent(user_agent):
    ua = (user_agent or "").strip()
    for name, pattern in AI_CRAWLERS:
        if pattern.search(ua):
            return name
    return ""


def normalize_path(path):
    clean = (path or "/").split("?", 1)[0].strip() or "/"
    if len(clean) > 120:
        clean = clean[:120]
    # Collapse private token paths so tokens are NEVER logged or stored
    clean = re.sub(r"^/(fr|en)/(confirm|unsubscribe)/[^/]+$", r"/\1/\2/:token", clean)
    return clean


def classify_request(path, user_agent="", referrer="", utm_source=""):
    """Classify a request into (kind, agent, source) with zero PII."""
    clean_path = normalize_path(path)
    agent = detect_ai_agent(user_agent)
    if clean_path in ("/mcp", "/.well-known/mcp.json"):
        kind = "mcp_agent"
        agent = agent or "mcp_client"
    elif clean_path.startswith("/api/v1/") or clean_path in (
        "/llms.txt",
        "/llms-full.txt",
        "/fr/feed.xml",
        "/en/feed.xml",
    ):
        kind = "geo_api"
    elif agent:
        kind = "ai_crawler"
    else:
        kind = "web"

    src = re.sub(r"[^a-z0-9._-]", "", (utm_source or "").strip().lower())[:40]
    if not src and referrer:
        host = (urlsplit(referrer).hostname or "").lower()
        if host and host not in ("slopletter.com", "www.slopletter.com", "localhost", "127.0.0.1"):
            src = host[:60]
    return {"kind": kind, "path": clean_path, "agent": agent, "source": src}


def record_hit(db, path, user_agent="", referrer="", utm_source="", emit_log=False, day=None):
    clean_path = normalize_path(path)
    if any(clean_path.startswith(p) for p in SKIP_PREFIXES):
        return None
    event = classify_request(clean_path, user_agent, referrer, utm_source)
    event_day = day or datetime.now(timezone.utc).date().isoformat()
    db.execute(
        """INSERT INTO traffic_events(day, kind, path, agent, source, hits)
           VALUES (?,?,?,?,?,1)
           ON CONFLICT(day, kind, path, agent, source)
           DO UPDATE SET hits = hits + 1""",
        (event_day, event["kind"], event["path"], event["agent"], event["source"]),
    )
    if emit_log:
        print(
            "[traffic] " + json.dumps({"day": event_day, **event}, separators=(",", ":")),
            file=sys.stdout,
            flush=True,
        )
    return {"day": event_day, **event}


def summary(db, days=7):
    rows = db.execute(
        """SELECT kind, sum(hits) FROM traffic_events
           WHERE day >= date('now', ?)
           GROUP BY kind""",
        (f"-{int(days)} day",),
    ).fetchall()
    by_kind = {k: v for k, v in rows}
    top_pages = [
        {"path": r[0], "hits": r[1]}
        for r in db.execute(
            """SELECT path, sum(hits) as h FROM traffic_events
               WHERE day >= date('now', ?)
               GROUP BY path ORDER BY h DESC LIMIT 15""",
            (f"-{int(days)} day",),
        )
    ]
    top_sources = [
        {"source": r[0], "hits": r[1]}
        for r in db.execute(
            """SELECT source, sum(hits) as h FROM traffic_events
               WHERE source <> '' AND day >= date('now', ?)
               GROUP BY source ORDER BY h DESC LIMIT 15""",
            (f"-{int(days)} day",),
        )
    ]
    ai_agents = [
        {"agent": r[0], "hits": r[1]}
        for r in db.execute(
            """SELECT agent, sum(hits) as h FROM traffic_events
               WHERE agent <> '' AND day >= date('now', ?)
               GROUP BY agent ORDER BY h DESC LIMIT 15""",
            (f"-{int(days)} day",),
        )
    ]
    return {
        "days": days,
        "total_hits": sum(by_kind.values()),
        "by_kind": by_kind,
        "top_pages": top_pages,
        "top_sources": top_sources,
        "ai_agents": ai_agents,
    }
