import os, json, sqlite3, time, secrets, re, unicodedata
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, request, g, render_template, redirect, abort, Response
from urllib.parse import urlsplit
from content import SEED
import draft_edition
import geo
import sponsor_metrics
import sponsors

ROOT = Path(__file__).resolve().parent
DATABASE = ROOT / "data" / "letter.db"
CATEGORIES = {
    "voice": ("Voix", "Voice"),
    "apps": ("Applications", "Apps"),
    "models": ("Modèles", "Models"),
    "agents": ("Agents", "Agents"),
}
LEVELS = {
    "beginner": ("Débutant", "Beginner"),
    "practitioner": ("Builder", "Practitioner"),
    "advanced": ("Expert", "Advanced"),
}


def today():
    return datetime.now(timezone.utc).date().isoformat()


def connect(path):
    db = sqlite3.connect(path, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("pragma foreign_keys=on")
    return db


def init(path):
    path.parent.mkdir(exist_ok=True)
    db = connect(path)
    db.executescript((ROOT / "schema.sql").read_text())
    with db:
        sponsors.setup(db)
        sponsor_metrics.setup(db)
        draft_edition.setup(db)
        sponsors.seed_default_sponsor(db)
        for i, (slug, project, section, repo, fr, en) in enumerate(SEED):
            db.execute(
                "insert or ignore into stories values (?,?,?,?,?,?,?,?)",
                (
                    slug,
                    project,
                    section,
                    "https://github.com/" + repo,
                    i,
                    json.dumps(fr),
                    json.dumps(en),
                    "2026-12-16",
                ),
            )
        db.execute(
            "insert or ignore into issues values (1,?,?,?,?)",
            (
                "Trois projets à faire tourner chez soi",
                "Three projects to run at home",
                "parley,localgpt,minibrain",
                "2026-12-16",
            ),
        )
    db.close()
    os.chmod(path, 0o600)


def stories(db, lang):
    results = {}
    for r in db.execute("select * from stories order by published desc,rowid desc"):
        title, summary, body, test = json.loads(r[lang])
        lvl = geo.classify(r["project"], r["section"], r["en"])
        results[r["slug"]] = dict(
            r,
            title=title,
            summary=summary,
            body=body,
            test=test,
            category=CATEGORIES[r["section"]][lang == "en"],
            level=lvl,
            level_label=LEVELS[lvl][lang == "en"],
        )
    return results


def normalize(text):
    return "".join(
        c
        for c in unicodedata.normalize("NFD", text.casefold())
        if not unicodedata.combining(c)
    )


def create(path=DATABASE, editor=False):
    init(path)
    app = Flask(__name__)
    app.add_template_filter(json.loads, "fromjson")
    trusted = ["localhost", "127.0.0.1"]
    for raw in (os.getenv("SITE_URL", ""), os.getenv("DOMAIN", "")):
        host = urlsplit(raw if "://" in raw else "https://" + raw).hostname if raw else None
        if host and host not in trusted:
            trusted.append(host)
    app.config.update(MAX_CONTENT_LENGTH=100000, TRUSTED_HOSTS=trusted)

    @app.before_request
    def setup():
        if request.method == "POST" and request.headers.get(
            "Origin"
        ) != request.host_url.rstrip("/"):
            abort(403)
        g.db = connect(path)
        g.lang = (request.view_args or {}).get("lang", "fr")
        if g.lang not in ("fr", "en"):
            g.lang = "fr"
            abort(404)

    @app.teardown_request
    def close(err):
        if "db" in g:
            g.db.close()

    @app.after_request
    def headers(res):
        res.headers.update(
            {
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'",
                "Referrer-Policy": "same-origin",
                "Cache-Control": "private, no-store"
                if request.endpoint != "static"
                else "no-cache",
            }
        )
        return res

    @app.template_filter("issue_date")
    def issue_date(value):
        d = datetime.fromisoformat(value)
        if g.lang == "en":
            return d.strftime("%B %d, %Y")
        months = "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split()
        return f"{d.day} {months[d.month - 1]} {d.year}"

    @app.context_processor
    def common():
        en = g.get("lang") == "en"
        return dict(
            en=en,
            t=lambda fr, eng: eng if en else fr,
            base="/" + ("en" if en else "fr"),
            other=("/fr/" if en else "/en/") + request.path[4:],
            cats=CATEGORIES,
            levels=LEVELS,
            editor=editor,
        )

    @app.errorhandler(404)
    def missing(e):
        return render_template("page.html", page="404"), 404

    @app.get("/")
    def start():
        return redirect("/fr/")

    @app.get("/<any(fr,en):lang>/")
    @app.get("/<lang>/<page>")
    @app.get("/<lang>/issues/<int:number>")
    @app.get("/<lang>/stories/<slug>")
    def read(lang, page="home", number=None, slug=None):
        rows = stories(g.db, lang)
        issues = list(g.db.execute("select * from issues order by id desc"))
        issue = issues[0]
        story = None
        if number is not None:
            issue = next((x for x in issues if x["id"] == number), None)
            if not issue:
                abort(404)
            page = "issue"
        elif slug:
            story = rows.get(slug)
            if not story:
                abort(404)
            page = "story"
        elif page == "feed.xml":
            return Response(
                render_template("rss.xml", rows=rows.values()),
                mimetype="application/rss+xml",
            )
        elif page not in ("home", "articles", "archives", "privacy", "about", "agents", "sponsor"):
            abort(404)
        selected = [rows[k] for k in issue["slugs"].split(",") if k in rows]
        query = request.args.get("q", "").strip()[:100]
        category = request.args.get("category", "")
        level = request.args.get("level", "")
        matches = [
            r
            for r in rows.values()
            if (not category or category == r["section"])
            and (not level or level == r["level"])
            and normalize(query)
            in normalize(
                " ".join(
                    r[k] for k in ["project", "title", "summary", "body", "category", "level_label"]
                )
            )
        ]
        sponsor = sponsors.active_sponsor(g.db, issue["id"] if page in ("home", "issue") else None, lang)
        if sponsor and page in ("home", "issue"):
            with g.db:
                sponsor_metrics.record_impression(g.db, sponsor["id"], "web")
        kit_stats = sponsors.media_kit_stats(g.db, ROOT / "data" / "scout.db") if page == "sponsor" else None
        jsonld = geo.build_jsonld(page, lang, request.url_root, story=story, issue=issue)
        return render_template(
            "page.html",
            page=page,
            issue=issue,
            issues=issues,
            story=story,
            selected=selected,
            rows=rows,
            matches=matches,
            q=query,
            category=category,
            level=level,
            sponsor=sponsor,
            kit_stats=kit_stats,
            jsonld=jsonld,
            mcp_path=str(ROOT / "mcp_server.py"),
            python_path=str(ROOT / ".venv" / "bin" / "python"),
        )

    @app.post("/<lang>/subscribe")
    def subscribe(lang):
        email = request.form.get("email", "").strip().lower()
        if (
            len(email) > 254
            or not re.fullmatch(r"[a-z0-9._%+'-]+@[a-z0-9.-]+\.[a-z]{2,63}", email)
            or ".." in email
        ):
            return render_template("page.html", page="invalid"), 400
        now = int(time.time())
        with g.db:
            g.db.execute("begin immediate")
            old = g.db.execute(
                "select * from readers where email=?", (email,)
            ).fetchone()
            if not old or (not old["active"] and now - old["created"] > 900):
                g.db.execute("delete from readers where email=?", (email,))
                g.db.execute(
                    "insert into readers(email,lang,token,created) values(?,?,?,?)",
                    (email, lang, secrets.token_urlsafe(32), now),
                )
                g.db.execute("insert into mail(email,issue) values(?,0)", (email,))
        return redirect(f"/{lang}/pending", 303)

    @app.get("/<lang>/pending")
    def pending(lang):
        return render_template(
            "page.html", page="pending", local=not os.getenv("SMTP_HOST")
        )

    @app.route(
        "/<lang>/<any(confirm,unsubscribe):action>/<token>", methods=["GET", "POST"]
    )
    def manage(lang, action, token):
        r = g.db.execute("select * from readers where token=?", (token,)).fetchone()
        if not r:
            abort(404)
        if request.method == "POST":
            with g.db:
                if action == "confirm":
                    g.db.execute("update readers set active=1 where token=?", (token,))
                    g.db.execute(
                        "delete from mail where issue=0 and email=?", (r["email"],)
                    )
                    action = "confirmed"
                else:
                    g.db.execute("delete from readers where token=?", (token,))
                    action = "removed"
        return render_template("page.html", page=action, token=token)

    @app.get("/r/<int:sid>")
    def sponsor_redirect(sid):
        channel = request.args.get("c", "web")
        if channel not in ("web", "email", "mcp", "api"):
            channel = "web"
        with g.db:
            dest = sponsor_metrics.record_click(g.db, sid, channel)
        if not dest:
            abort(404)
        return redirect(dest, 302)

    geo.register_geo(app, lambda: g.db, ROOT / "data" / "scout.db")
    if editor:
        from desk import register

        register(app)
    return app


if __name__ == "__main__":
    import sys
    from waitress import serve

    private = "--editor" in sys.argv
    host = os.getenv("HOST", "127.0.0.1")
    port = int(os.getenv("PORT", "8766" if private else "8765"))
    serve(
        create(editor=private),
        host=host,
        port=port,
        expose_tracebacks=False,
    )
