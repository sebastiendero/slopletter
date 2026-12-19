"""Read-only, seven-day evidence synthesis for Scout and the morning desk."""

import datetime as dt
import json
import re
import time
from zoneinfo import ZoneInfo

import scout
import signals_repo

DAY = scout.DAY
COMMUNITY = {"hn", "reddit", "x", "lobsters"}
CODE = {"github", "hf"}
LABELS = {
    "github": "GitHub",
    "hf": "Hugging Face",
    "arxiv": "arXiv",
    "hn": "HN",
    "reddit": "Reddit",
    "x": "X",
    "yc": "YC",
    "web": "Web",
    "lobsters": "Lobste.rs",
    "engineer_blogs": "Blogs IA",
    "ai_labs": "AI Labs",
    "hf_trending": "HF Trending",
    "hf_papers": "HF Papers",
}
SWITCH = re.compile(
    r"\b(?:switch(?:ing|ed)?|migrat(?:e|ing|ed|ion)|replac(?:e|ing|ed|ement)|"
    r"alternatives? (?:to|for)|ditched|moved away from|runs on \d+\s*gb|better than)\b",
    re.IGNORECASE,
)


def _family(source):
    source = source.lower().replace("-", "_")
    if source in ("release", "github_emerging"):
        return "github"
    if source == "monid_x":
        return "x"
    if source in ("monid_reddit", "reddit_rss"):
        return "reddit"
    if source in ("monid_web", "engineer_blogs", "ai_labs"):
        return "web"
    if source in ("huggingface", "hf_trending", "hf_papers"):
        return "hf"
    if source in ("launch_hn", "show_hn", "hn_launch", "hn_show"):
        return "hn"
    return source


def _text(lead):
    return " ".join(str(lead.get(k) or "") for k in ("title", "body", "snippet"))


def _families(lead):
    return {_family(s) for s in lead.get("source_families", lead.get("links", {}))}


def _startup(lead):
    return bool(
        lead.get("is_startup")
        or "launch_hn" in lead.get("links", {})
        or "yc" in _families(lead)
        or re.search(r"\bLaunch HN\b", _text(lead), re.IGNORECASE)
    )


def classify_level(lead):
    """Classify the skills needed to use the project independently of its age."""
    text = _text(lead).lower()
    known = re.search(
        r"\b(?:ollama|open[ -]?webui|localgpt)\b",
        lead.get("title", "").lower().split("/")[-1],
    )
    established = (
        known
        or (lead.get("stars") or 0) >= 5000
        or lead.get("signal") == "Release"
        or (lead.get("age_days") or 0) >= 180
    )
    if "arxiv" in _families(lead) or re.search(
        r"\b(?:kernels?|cuda|mlx|vllm|custom training|fine[ -]?tun\w*|weights|"
        r"quantiz\w*|research paper|runtime internals|low[ -]level)\b",
        text,
    ):
        level, reason = "advanced", "Research or low-level model engineering"
    elif known or re.search(
        r"\b(?:consumer|desktop|mobile|ios|android|gui|web[ -]?ui|"
        r"(?:no|low)[ -]?code|starter kits?)\b",
        text,
    ):
        level, reason = "beginner", "Accessible app, interface or starter kit"
    elif re.search(
        r"\b(?:frameworks?|mcp|coding agents?|rag|evals?|sdks?|developer tools?)\b",
        text,
    ):
        level, reason = "practitioner", "Developer tooling or integration workflow"
    else:
        level, reason = (
            "practitioner",
            "General technical topic without a clear skill indicator",
        )
    return {
        "level": level,
        "maturity": "established" if established else "emerging",
        "reason": reason,
    }


LIST_ONLY = re.compile(
    r"\b(?:curated (?:list|collection)|list of (?:ai )?(?:tools|links|resources)|"
    r"link aggregator|collection of links|list[- ]only)\b", re.I
)


def _list_only(lead):
    name = lead.get("topic", "").rstrip("/").split("/")[-1].lower()
    return name.startswith("awesome-") or bool(LIST_ONLY.search(_text(lead)))


def _hidden_gem(lead):
    age = lead.get("age_days")
    stars = lead.get("stars") or 0
    delta = lead.get("delta") or 0
    return (
        age is not None and 0 <= age <= 45 and 80 <= stars <= 3000
        and lead.get("signal") != "Stale"
        and not _list_only(lead)
        and (delta >= 25 or delta / max(1, stars - delta) >= 0.20
             or (lead.get("forks") or 0) / stars >= 0.10)
    )


def detect_compound_signals(leads):
    """Annotate in place. Re-running replaces tags instead of appending duplicates."""
    for lead in leads:
        families = _families(lead)
        buzz = families & COMMUNITY
        tags = []
        if lead.get("signal") == "Breakout" and buzz:
            tags.append("breakout_plus_buzz")
        if buzz and (
            lead.get("signal") == "Release"
            or (lead.get("release_url") and lead.get("maturity") == "established")
        ):
            tags.append("release_plus_buzz")
        if "arxiv" in families and families & CODE:
            tags.append("paper_to_code")
        if lead.get("switching") or SWITCH.search(_text(lead)):
            tags.append("switching_chatter")
        active = (
            lead.get("qualified")
            or lead.get("commits")
            or lead.get("release_url")
            or (lead.get("stars") or 0) > 0
            or any(_family(src) in CODE for src in lead.get("links", families))
        )
        if _startup(lead) and (
            active or buzz - {"hn"} or ("hn" in buzz and "yc" in families)
        ):
            tags.append("startup_with_traction")
        if "github" in families and _hidden_gem(lead):
            tags.append("hidden_gem")
        if len(families) >= 3:
            tags.append("cross_world_buzz")
        lead["compound_signals"] = tags
    return leads


def _project(url):
    url = scout.canonical(url or "")
    return url.split("/releases/tag/")[0]


def _optional(db, table, now):
    """Adapt additive collector rows without importing or initializing collectors."""
    cursor = db.execute(f"SELECT * FROM {table}")
    columns = [c[0] for c in cursor.description]
    for values in cursor:
        row = dict(zip(columns, values))
        stamp = row.get("published")
        if stamp is None:
            stamp = row.get("first_seen") or now
        if not now - 7 * DAY <= stamp <= now + 300:
            continue
        try:
            meta = json.loads(row.get("meta") or row.get("meta_json") or "{}")
        except ValueError:
            meta = {}
        url = row.get("url") or row.get("website") or ""
        code = meta.get("code_urls") or []
        topic = _project(
            row.get("repo_url")
            or row.get("github_url")
            or (code[0] if code else None)
            or row.get("topic")
            or url
        )
        if not topic:
            continue
        source = row.get("source") or "yc"
        yield {
            "topic": topic,
            "title": row.get("title") or row.get("name") or topic,
            "body": row.get("summary")
            or row.get("one_liner")
            or row.get("snippet")
            or row.get("description")
            or row.get("body")
            or "",
            "first": row.get("first_seen") or stamp,
            "latest": stamp,
            "score": row.get("score") or 0,
            "priority": -1,
            "links": {source: scout.canonical(url) or topic},
            "is_startup": table == "startups",
            "meta": meta,
        }


def _groups(db, tables, now):
    groups = {}
    count = 0
    extras = [
        item
        for table in ("osint_items", "startups")
        if table in tables
        for item in _optional(db, table, now)
    ]
    # The same paper may arrive without its implementation link via Scout.
    targets = {
        url: item["topic"]
        for item in extras
        for url in item["links"].values()
        if item["topic"].startswith((signals_repo.PREFIX, "https://huggingface.co/"))
    }

    def key(topic):
        normalized = _project(topic) or topic
        return targets.get(normalized, normalized)

    def merge(item):
        topic = key(item["topic"])
        item["topic"] = topic
        group = groups.setdefault(topic, item)
        for source, url in item["links"].items():
            group["links"].setdefault(source, url)
        if item["title"] != group["title"]:
            alias = item["title"]
            if item["priority"] > group["priority"]:
                alias = group["title"]
                group.update(
                    title=item["title"], body=item["body"], priority=item["priority"]
                )
            group.setdefault("aliases", []).append(alias)
        group["first"] = min(group["first"], item["first"])
        group["latest"] = max(group["latest"], item["latest"])
        group["score"] = max(group["score"], item["score"])
        group["is_startup"] = _startup(group) or _startup(item)
        group["switching"] = bool(group.get("switching") or SWITCH.search(_text(item)))
        if "github_emerging" in item["links"]:
            group["repo_created"] = item["latest"]
        if item.get("meta"):
            group.setdefault("meta", {}).update(item["meta"])

    if "items" in tables:
        for item in scout.shortlist(db, now):
            merge(item)
        # Shortlist keeps only the highest-priority description for each topic.
        for topic, title, body in db.execute(
            "SELECT topic,title,body FROM items WHERE published>=?", (now - 7 * DAY,)
        ):
            count += 1
            group = groups[key(topic)]
            text = f"{title} {body}"
            if SWITCH.search(text):
                group["switching"] = True
            if re.search(r"\bLaunch HN\b", text, re.IGNORECASE):
                group["is_startup"] = True
    for item in extras:
        merge(item)
    if "community_notes" in tables:
        columns = {row[1] for row in db.execute("PRAGMA table_info(community_notes)")}
        if {"topic", "quote"} <= columns:
            query = "SELECT topic,quote FROM community_notes"
            params = ()
            if "at" in columns:
                query += " WHERE at BETWEEN ? AND ?"
                params = (now - 7 * DAY, now + 300)
            for topic, quote in db.execute(query, params):
                if SWITCH.search(quote or ""):
                    group = groups.get(key(topic))
                    if group:
                        group["switching"] = True
    return groups.values(), count + len(extras)


def _score(lead):
    families = _families(lead)
    buzz = len(families & COMMUNITY)
    authors = lead["contributors"]
    stars = lead["stars"] or 0
    # Stars and social reach measure attention. Independent observations,
    # recent engineering activity and a shipped release measure substance.
    hype = min(
        100, min(50, stars // 25) + buzz * 20 + min(20, max(0, lead["delta"] or 0) // 5)
    )
    substance = min(
        100,
        20 * bool(families & CODE)
        + min(30, (authors or 0) * 5)
        + min(20, lead["commits"] or 0)
        + 15 * bool(lead["release_url"])
        + min(30, 12 * (len(families) - 1))
        + 30 * ("hidden_gem" in lead["compound_signals"])
        + 16 * ("cross_world_buzz" in lead["compound_signals"]),
    )
    if "github" in families and _list_only(lead):
        substance -= 18
    if lead["maturity"] == "established" and (
        lead["release_url"] or lead["signal"] == "Trending"
    ):
        verdict = "established_mover"
    elif substance >= 60 and len(families) >= 2 and (authors is None or authors > 1):
        verdict = "high_conviction"
    elif hype >= 50 and (substance < 60 or authors == 1):
        verdict = "hype_watch"
    else:
        verdict = "under_the_radar"
    lead.update(hype_score=hype, substance_score=max(0, substance), verdict=verdict)


def _platforms(lead):
    labels = {}
    for source in lead.get("links", {}):
        family = _family(source)
        labels.setdefault(family, LABELS.get(source, LABELS.get(family)))
    return ", ".join(labels.get(s) or LABELS[s] for s in lead["source_families"])


def _note(lead, fr=False):
    platforms = _platforms(lead)
    facts = [platforms]
    if lead["stars"] is not None:
        facts.append(f"{lead['stars']:,}★")
    if "switching_chatter" in lead["compound_signals"]:
        facts.append("changement d’outil évoqué" if fr else "switching discussed")
    if lead["release_url"]:
        facts.append("version récente" if fr else "recent release")
    n = lead["contributors"]
    if n is not None:
        noun = "contributeur" if fr else "contributor"
        facts.append(f"{n} {noun}{'' if n == 1 else 's'}")
    if n == 1:
        check = (
            "Une seule personne contribue, adoption à vérifier."
            if fr
            else "Only one sampled author, so verify adoption."
        )
    elif lead["verdict"] == "high_conviction":
        check = (
            "Les autres sources confirment l’activité du projet."
            if fr
            else "Independent coverage backs up development activity."
        )
    elif len(lead["source_families"]) == 1:
        check = "Aucune confirmation externe." if fr else "No independent coverage yet."
    elif lead["verdict"] == "hype_watch":
        check = (
            "La visibilité dépasse les preuves d’adoption."
            if fr
            else "Attention outpaces evidence of adoption."
        )
    elif "paper_to_code" in lead["compound_signals"]:
        check = (
            "L’article renvoie à une implémentation."
            if fr
            else "The paper links to an implementation."
        )
    else:
        check = (
            "Plusieurs sources, adoption à vérifier."
            if fr
            else "Multiple sources, adoption still unverified."
        )
    return " · ".join(facts) + ". " + check


def _scan(db, now):
    tables = {
        r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    groups, count = _groups(db, tables, now)
    snapshots, events = {}, {}
    if "repo_stats" in tables:
        for topic, forks, created, at in db.execute(
            "SELECT topic,forks,created,max(at) FROM repo_stats WHERE at<=? GROUP BY topic",
            (now,),
        ):
            snapshots[topic] = (forks, (at - created) // DAY)
    if "repo_events" in tables:
        for topic, authors, commits in db.execute(
            "SELECT topic,contributors,commits FROM repo_events WHERE checked>? AND checked<=?",
            (now - DAY, now),
        ):
            events[topic] = (authors, commits)
    leads = signals_repo.enrich(db, groups, now)
    for lead in leads:
        topic = lead["topic"]
        lead["forks"], lead["age_days"] = snapshots.get(topic, (None, None))
        lead["contributors"], lead["commits"] = events.get(topic, (None, None))
        if lead["stars"] is None:
            lead["stars"] = lead.get("meta", {}).get("stars")
            if "github_emerging" in lead["links"] and lead["stars"] is not None:
                lead["age_days"] = (now - lead["repo_created"]) // DAY
                lead["signal"] = signals_repo.assess(
                    lead["stars"], lead["age_days"], None, False
                )
                lead["qualified"] = lead["signal"] == "Breakout"
        families = _families(lead) & LABELS.keys()
        if topic.startswith(signals_repo.PREFIX):
            families.add("github")
        elif topic.startswith("https://huggingface.co/"):
            families.add("hf")
        lead["source_families"] = sorted(families)
        lead["mentions"] = len(families & COMMUNITY)
        classification = classify_level(lead)
        lead["level_reason"] = classification.pop("reason")
        lead.update(classification)
    for lead in detect_compound_signals(leads):
        _score(lead)
        lead["confrontation_note"] = _note(lead)
    leads.sort(
        key=lambda g: (
            g["substance_score"],
            len(g["compound_signals"]),
            g["hype_score"],
            g["score"],
            g["latest"],
        ),
        reverse=True,
    )
    return leads, count


def confront_leads(db, now=None):
    return _scan(db, int(time.time()) if now is None else now)[0]


def _match(leads, query):
    query = query.strip().casefold().rstrip("/")
    if not query:
        return None

    def rank(lead):
        topic = lead["topic"].casefold()
        names = [topic, lead["title"].casefold(), topic.split("/")[-1]]
        names.extend(alias.casefold() for alias in lead.get("aliases", []))
        if query in names:
            return 3
        if any(query in name for name in names):
            return 2
        return int(query in _text(lead).casefold())

    best = max(leads, key=rank, default=None)
    return best if best and rank(best) else None


def compare_topics(db, query_a, query_b, now=None):
    """Missing matches are null. Unknown metrics stay null on either side."""
    leads = confront_leads(db, now)
    a, b = _match(leads, query_a), _match(leads, query_b)
    differences = []
    if a and b:
        for field in (
            "stars",
            "forks",
            "contributors",
            "source_families",
            "compound_signals",
            "level",
            "maturity",
            "verdict",
            "substance_score",
            "hype_score",
        ):
            if a[field] != b[field]:
                differences.append({"field": field, "a": a[field], "b": b[field]})
    return {"a": a, "b": b, "key_differences": differences}


def build_daily_briefing(db, now=None):
    now = int(time.time()) if now is None else now
    generated = dt.datetime.fromtimestamp(now, ZoneInfo("Europe/Paris"))
    leads, count = _scan(db, now)
    checks = [
        g for g in leads if len(g["source_families"]) > 1 or g["compound_signals"]
    ]
    checks.sort(
        key=lambda g: (
            len(g["source_families"]) > 1,
            len(g["compound_signals"]),
            abs(g["hype_score"] - g["substance_score"]),
        ),
        reverse=True,
    )
    return {
        "date": generated.date().isoformat(),
        "generated_at": generated.isoformat(),
        "edition_time": "06:00",
        "morning_signal": next(
            (g for g in leads if g["verdict"] == "high_conviction"), None
        ),
        "breakouts_and_startups": [
            g for g in leads if g["signal"] == "Breakout" or g["is_startup"]
        ][:5],
        "osint_confrontation": checks[:3],
        "by_level": {
            level: [g for g in leads if g["level"] == level][:3]
            for level in ("beginner", "practitioner", "advanced")
        },
        "stats": {
            "scanned_items": count,
            "compound_signals": sum(len(g["compound_signals"]) for g in leads),
            "startups": sum(g["is_startup"] for g in leads),
            "confrontations": len(checks),
        },
    }


def render_briefing_markdown(briefing, lang="en"):
    fr = lang == "fr"
    lines = [f"# Slop Letter · {briefing['date']} · {briefing['edition_time']}", ""]
    stats = briefing["stats"]
    labels = (
        ("éléments analysés", "signaux combinés", "startups", "recoupements")
        if fr
        else ("items scanned", "compound signals", "startups", "cross-checks")
    )
    lines.append(
        " · ".join(
            f"{stats[key]} {label}"
            for key, label in zip(
                ("scanned_items", "compound_signals", "startups", "confrontations"),
                labels,
            )
        )
    )

    def section(heading, picks, compact=False):
        lines.extend(["", heading, ""])
        if not picks:
            lines.append(
                "Aucune sélection aujourd’hui." if fr else "No qualifying picks today."
            )
        for lead in picks:
            title = " ".join(lead["title"].split())
            if len(title) > 100:
                title = title[:97].rstrip() + "…"
            title = re.sub(r"([\\\[\]*_<>\x60])", r"\\\1", title)
            url = scout.canonical(lead["topic"])
            name = f"[{title}]({url})" if url else title
            detail = (
                _platforms(lead)
                if compact
                else _note(lead, fr)
            )
            lines.append(f"- **{name}** — {detail}")

    morning = briefing["morning_signal"]
    section(
        "## Signal du matin" if fr else "## Morning signal",
        [morning] if morning else [],
    )
    section(
        "## Percées et startups" if fr else "## Breakouts and startups",
        briefing["breakouts_and_startups"],
    )
    section(
        "## Recoupements OSINT" if fr else "## OSINT cross-checks",
        briefing["osint_confrontation"],
    )
    lines.extend(["", "## Par niveau" if fr else "## By experience level"])
    for key, label in (
        ("beginner", "Débutant"),
        ("practitioner", "Praticien"),
        ("advanced", "Avancé"),
    ):
        section(
            "### " + (label if fr else key.title()), briefing["by_level"][key], True
        )
    return "\n".join(lines) + "\n"
