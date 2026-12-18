"""Public Slop Letter data. Flask is optional for the stdio client."""
import json
import os
import sqlite3
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote
from xml.etree import ElementTree as ET

DATA = Path(__file__).resolve().parent / "data"
LEVELS = ("beginner", "practitioner", "advanced")
LANGS = ("en", "fr")


def origin(default="http://127.0.0.1:8765"):
    return (os.getenv("SITE_URL") or default).rstrip("/")


@contextmanager
def readonly(path):
    db = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        db.row_factory = sqlite3.Row
        yield db
    finally:
        db.close()


def columns(db, table):
    return {r[1] for r in db.execute(f"pragma table_info({table})")}


def normalize(value):
    return "".join(c for c in unicodedata.normalize("NFD", value.casefold())
                   if not unicodedata.combining(c))


def matches(query, *values):
    return normalize(query) in normalize(" ".join(v or "" for v in values))


def analysis_module():
    try:
        import confrontation
    except ImportError:
        return None
    return confrontation


def classify(project, section=None, en=None):
    module = analysis_module()
    if module:
        return module.classify_level(dict(title=project, body=" ".join(json.loads(en)) if en else ""))["level"]
    return {"apps": "beginner", "models": "advanced"}.get(section, "practitioner")


def public_lead(lead):
    if not lead:
        return None
    return {key: lead[key] for key in (
        "topic", "title", "links", "latest", "signal", "stars", "delta", "reason",
        "release_url", "score", "compound_signals", "source_families", "verdict",
        "substance_score", "hype_score", "confrontation_note", "level", "maturity",
        "forks", "contributors", "commits", "is_startup") if key in lead}


@contextmanager
def scout_connection(path):
    with readonly(path) as db:
        if columns(db, "repo_stats") and not columns(db, "repo_events"):
            # signals_repo expects both tables, even for pre-release snapshots.
            db.execute("CREATE TEMP TABLE repo_events(topic TEXT)")
        yield db


def startup_rows(db, limit, batch, query):
    try:
        from osint_sources import list_startups
    except ImportError:
        list_startups = None

    fields = columns(db, "startups")
    keys = [k for k in ("name", "url", "source", "batch", "description", "one_liner",
                         "repo_url", "tags", "launched_at", "score", "published") if k in fields]
    if not keys:
        return
    if list_startups and {"id", "first_seen", "launched_at", "tags", "batch"} <= fields and not query:
        for row in list_startups(db, limit=limit, batch=batch):
            yield {k: row[k] for k in keys}
        return

    order = "launched_at DESC, rowid DESC" if "launched_at" in fields else "rowid DESC"
    for row in db.execute(f"SELECT {','.join(keys)} FROM startups ORDER BY {order}"):
        item = dict(row)
        if batch and (item.get("batch") or "").casefold() != batch.casefold():
            continue
        if query and not matches(query, *[str(v) for v in item.values()]):
            continue
        if item.get("tags"):
            item["tags"] = json.loads(item["tags"])
        yield item


class PublicData:
    """Borrow the site's letter connection. Only project public fields."""

    def __init__(self, letter, scout_path=None, site_url=None):
        self.db = letter
        self.scout_path = Path(scout_path or DATA / "scout.db")
        self.site = site_url or origin()

    def issues(self, lang):
        rows = self.db.execute("""
            SELECT id,fr,en,slugs,published FROM issues
            WHERE date(published)<=date('now') ORDER BY published DESC,id DESC
        """)
        return [dict(id=i, title=en if lang == "en" else fr, published=date,
                     slugs=[s.strip() for s in slugs.split(",") if s.strip()],
                     url=f"{self.site}/{lang}/issues/{i}")
                for i, fr, en, slugs, date in rows]

    def stories(self, lang, query="", category=None, level=None):
        fields = columns(self.db, "stories")
        level_col = "level" if "level" in fields else "NULL"
        rows = self.db.execute(f"""
            SELECT slug,project,section,url,fr,en,published,{level_col} FROM stories
            WHERE date(published)<=date('now') ORDER BY published DESC,rowid DESC
        """)
        result = []
        for slug, project, section, url, fr, en, date, experience in rows:
            if category and section != category:
                continue
            experience = experience or classify(project, section, en)
            if level and level != experience:
                continue
            title, summary, body, test = json.loads(en if lang == "en" else fr)
            if query and not matches(query, slug, project, title, summary, body, test, section):
                continue
            result.append(dict(slug=slug, project=project, category=section,
                               url=url, published=date, level=experience,
                               title=title, summary=summary, body=body, test=test,
                               permalink=f"{self.site}/{lang}/stories/{quote(slug, safe='')}"))
        return result

    def latest(self, lang, level=None):
        issue = next(iter(self.issues(lang)), None)
        stories = {s["slug"]: s for s in self.stories(lang, level=level)}
        if issue:
            issue["slugs"] = [k for k in issue["slugs"] if k in stories]
        selected = [stories[k] for k in issue["slugs"]] if issue else []
        return dict(lang=lang, issue=issue, stories=selected)

    def signals(self, limit=15, bucket=None, query=""):
        if not self.scout_path.is_file():
            return []
        import scout
        import signals_repo

        now = int(time.time())
        module = analysis_module()
        with scout_connection(self.scout_path) as db:
            if module:
                ranked = module.confront_leads(db, now)
            else:
                groups = scout.shortlist(db, now) if columns(db, "items") else []
                ranked = signals_repo.enrich(db, groups, now)
            # Some repositories are monitored without appearing in a feed.
            if columns(db, "repo_stats"):
                known = {g["topic"] for g in ranked}
                extra = [dict(topic=topic, title=topic.rsplit("/", 1)[-1],
                              body="", links={"github": topic}, latest=at, score=0)
                         for topic, at in db.execute("""
                             SELECT topic,max(at) FROM repo_stats
                             WHERE at BETWEEN ? AND ? GROUP BY topic
                         """, (now - 7 * 86400, now)) if topic not in known]
                if extra:
                    ranked.extend(signals_repo.enrich(db, extra, now))
        ranked.sort(key=lambda g: g["qualified"], reverse=True)
        result = []
        for g in ranked:
            buckets = {g["signal"].casefold(), *g.get("compound_signals", [])}
            if g.get("compound_signals"):
                buckets.update(("compound", "compound_signals"))
            if len(g.get("source_families", [])) > 1 or g.get("compound_signals"):
                buckets.update(("confrontation", "confrontations", "osint_confrontation"))
            if bucket and bucket.casefold() not in buckets:
                continue
            if query and not matches(query, g["topic"], g["title"], g["body"]):
                continue
            if "level" not in g:
                g["level"] = classify(g["title"])
            result.append(public_lead(g))
            if len(result) == limit:
                break
        return result

    def startups(self, limit=20, batch=None, query=""):
        rows = []
        if self.scout_path.is_file():
            with readonly(self.scout_path) as db:
                for item in startup_rows(db, limit, batch, query):
                    rows.append(item)
                    if len(rows) == limit:
                        break
        result = {"startups": rows[:limit]}
        if not rows:
            result["note"] = "No matching YC or Launch HN startups have been scanned."
        return result

    def briefing(self, lang, level=None):
        module = analysis_module()
        if not module or not self.scout_path.is_file():
            signals = self.signals()
            if level:
                signals = [g for g in signals if g.get("level") == level]
            return dict(self.latest(lang, level), briefing={"signals": signals})
        with scout_connection(self.scout_path) as db:
            daily = module.build_daily_briefing(db)

        def selected(g):
            return g and (not level or g["level"] == level)

        morning = daily["morning_signal"]
        daily["morning_signal"] = public_lead(morning) if selected(morning) else None
        for key in ("breakouts_and_startups", "osint_confrontation"):
            daily[key] = [public_lead(g) for g in daily[key] if selected(g)]
        daily["by_level"] = {k: [public_lead(g) for g in group]
                             for k, group in daily["by_level"].items() if not level or level == k}
        return dict(self.latest(lang, level), briefing=daily)

    def search(self, query, lang, limit):
        return dict(stories=self.stories(lang, query)[:limit],
                    signals=self.signals(limit, query=query),
                    startups=self.startups(limit, query=query)["startups"])

    def compare(self, project_a, project_b):
        module = analysis_module()
        if module and self.scout_path.is_file():
            with scout_connection(self.scout_path) as db:
                result = module.compare_topics(db, project_a, project_b)
                for key in ("a", "b"):
                    result[key] = public_lead(result[key])
                return result
        return {key: dict(project=name, **self.search(name, "en", 3))
                for key, name in (("project_a", project_a), ("project_b", project_b))}

    def index(self):
        lines = ["# Slop Letter", "",
                 "> Independent French and English coverage of AI projects, with hands-on verification tests.",
                 "", "## Agent access",
                 "- MCP over stdio from the checkout: python3 mcp_server.py",
                 f"- [Full digest]({self.site}/llms-full.txt)"]
        for endpoint in ("latest?lang=en", "stories?lang=en&q=&category=&level=",
                         "signals?limit=20", "startups?limit=20", "briefing?lang=en"):
            lines.append(f"- [{endpoint.split('?')[0]}]({self.site}/api/v1/{endpoint})")
        for lang in LANGS:
            lines.append(f"- [RSS {lang}]({self.site}/{lang}/feed.xml)")
            latest = self.latest(lang)
            if latest["issue"]:
                i = latest["issue"]
                lines.append(f"\n## [{i['title']}]({i['url']})")
                lines.extend(f"- [{s['title']}]({s['permalink']}) — {s['project']}"
                             for s in latest["stories"])
        return "\n".join(lines) + "\n"

    def digest(self):
        lines = ["# Slop Letter"]
        for lang in LANGS:
            lines.append(f"\n## Issues ({lang})")
            stories = self.stories(lang)
            published = {s["slug"] for s in stories}
            for i in self.issues(lang):
                slugs = ", ".join(k for k in i["slugs"] if k in published)
                lines.append(f"- {i['published']} [{i['title']}]({i['url']}) — {slugs}")
            lines.append(f"\n## Stories ({lang})")
            for s in stories:
                lines.extend(["", f"### [{s['title']}]({s['permalink']})",
                              f"{s['published']} · [{s['project']}]({s['url']})",
                              "", s["summary"], "", s["body"], "", f"**Test** — {s['test']}"])
        lines.append("\n## Live OSINT signals (unverified leads)")
        lines.extend(f"- {g['signal']} · [{g['title']}]({g['topic']}) {g['reason']}"
                     for g in self.signals(20))
        return "\n".join(lines) + "\n"


def build_jsonld(page, lang, site_url, story=None, issue=None):
    base = f"{site_url.rstrip('/')}/{lang}/"
    data = {"@context": "https://schema.org", "@type": ["Periodical", "WebSite"],
            "name": "Slop Letter", "url": base, "inLanguage": lang}
    publication = {"@type": "Periodical", "name": "Slop Letter", "url": base}
    if page == "story" and story:
        s = dict(story)
        data.update({"@type": "NewsArticle", "headline": s["title"], "name": s["title"],
                     "description": s["summary"], "datePublished": s["published"],
                     "url": base + "stories/" + quote(s["slug"], safe=""),
                     "isPartOf": publication, "about": {"@type": "SoftwareApplication",
                     "name": s["project"], "url": s["url"]}})
    elif page == "issue" and issue:
        i = dict(issue)
        data.update({"@type": "PublicationIssue", "issueNumber": i["id"],
                     "name": i.get(lang) or i.get("title"), "datePublished": i["published"],
                     "url": base + "issues/" + str(i["id"]), "isPartOf": publication})
    return data


def register_geo(app, letter_db_getter, scout_db_path=None):
    from flask import Blueprint, Response, jsonify, request

    bp = Blueprint("geo", __name__)

    def public():
        return PublicData(letter_db_getter(), scout_db_path, origin(request.url_root))

    @bp.get("/llms.txt")
    def llms():
        return Response(public().index(), mimetype="text/plain")

    @bp.get("/llms-full.txt")
    def full():
        return Response(public().digest(), mimetype="text/plain")

    @bp.get("/robots.txt")
    def robots():
        rules = ["User-agent: *", "Allow: /", "Disallow: /desk"]
        rules.extend(f"Disallow: /{lang}/{action}/" for lang in LANGS
                     for action in ("confirm", "unsubscribe"))
        rules.append(f"Sitemap: {origin(request.url_root)}/sitemap.xml")
        return Response("\n".join(rules) + "\n", mimetype="text/plain")

    @bp.get("/sitemap.xml")
    def sitemap():
        data = public()
        root = ET.Element("urlset", xmlns="http://www.sitemaps.org/schemas/sitemap/0.9")
        urls = [data.site + "/llms.txt"]
        for lang in LANGS:
            urls.extend(f"{data.site}/{lang}/{p}" for p in ("", "articles", "archives", "radar", "start", "compare", "agents", "sponsor"))
            urls.extend(s["permalink"] for s in data.stories(lang))
            urls.extend(i["url"] for i in data.issues(lang))
        for url in urls:
            ET.SubElement(ET.SubElement(root, "url"), "loc").text = url
        return Response(ET.tostring(root, encoding="utf-8", xml_declaration=True),
                        content_type="application/xml; charset=utf-8")

    @bp.after_request
    def cors(response):
        if request.path.startswith("/api/v1/"):
            response.headers["Access-Control-Allow-Origin"] = "*"
        return response

    @bp.get("/api/v1/<any(latest,stories,signals,startups,briefing):action>")
    def api(action):
        args = request.args
        lang = args.get("lang", "en")
        level = args.get("level") or None
        limit = args.get("limit", type=int) if "limit" in args else 20
        if lang not in LANGS or (level and level not in LEVELS):
            return jsonify(error="Invalid language or experience level"), 400
        if limit is None or not 1 <= limit <= 100:
            return jsonify(error="Limit must be an integer from 1 to 100"), 400
        data = public()
        if action == "latest":
            return jsonify(data.latest(lang, level))
        if action == "stories":
            return jsonify(stories=data.stories(lang, args.get("q", ""), args.get("category"), level))
        if action == "signals":
            return jsonify(signals=data.signals(limit, args.get("bucket")))
        if action == "startups":
            return jsonify(data.startups(limit, args.get("batch")))
        return jsonify(data.briefing(lang, level))

    app.register_blueprint(bp)
