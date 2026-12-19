import os, json, sqlite3, time, secrets, re, unicodedata, hashlib
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, request, g, render_template, redirect, abort, Response
from markupsafe import Markup, escape as html_escape
from urllib.parse import urlsplit
from content import SEED
import confrontation
import draft_edition
import editorial_cards
import email_ops
import geo
import mcp_http
import ops
import osint_sources
import public_snapshot
import radar_ui
import resend_client
import sponsor_metrics
import sponsors
import start_guide
import subscribers
import traffic

ROOT = Path(__file__).resolve().parent
DATABASE = Path("/tmp/letter.db") if os.getenv("VERCEL") else (ROOT / "data" / "letter.db")


def _asset_version():
    h = hashlib.sha256()
    for name in ("site.css", "site.js"):
        p = ROOT / "static" / name
        if p.is_file():
            h.update(p.read_bytes())
    return h.hexdigest()[:10]


ASSET_V = _asset_version()


def scout_db_path():
    local = ROOT / "data" / "scout.db"
    if local.is_file():
        return local
    pub = ROOT / "public_data" / "scout.db"
    return pub if pub.is_file() else local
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
        email_ops.setup(db)
        subscribers.setup(db)
        traffic.setup(db)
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
        if os.getenv("VERCEL"):
            public_snapshot.seed_all_archived_issues(
                db,
                ROOT / "public_data" / "issues",
                ROOT / "public_data" / "daily_issue.json",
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
    trusted = ["localhost", "127.0.0.1", "slopletter.com", "www.slopletter.com"]
    for raw in (os.getenv("SITE_URL", ""), os.getenv("DOMAIN", ""), os.getenv("VERCEL_URL", "")):
        host = urlsplit(raw if "://" in raw else "https://" + raw).hostname if raw else None
        if host and host not in trusted:
            trusted.append(host)
    if os.getenv("VERCEL"):
        trusted.append(".vercel.app")
    app.config.update(MAX_CONTENT_LENGTH=100000, TRUSTED_HOSTS=trusted)
    limiter = ops.RateLimiter(max_requests=10, window_seconds=300)
    mcp_limiter = ops.RateLimiter(max_requests=60, window_seconds=60)

    def client_ip():
        if os.getenv("VERCEL"):
            for header in ("X-Vercel-Forwarded-For", "X-Real-Ip", "X-Forwarded-For"):
                raw = request.headers.get(header, "").strip()
                if raw:
                    return raw.split(",", 1)[0].strip()[:64]
        return request.remote_addr or "local"

    @app.before_request
    def setup():
        if (
            request.method == "POST"
            and request.path == "/mcp"
            and not mcp_limiter.allow(client_ip())
        ):
            return (
                Response(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": None,
                            "error": {"code": -32000, "message": "Rate limit exceeded"},
                        }
                    ),
                    status=429,
                    mimetype="application/json",
                )
            )
        if (
            request.method == "POST"
            and request.path not in ("/mcp", "/webhooks/email")
            and not re.match(r"^/(?:fr|en)/unsubscribe/[^/]+$", request.path)
            and request.headers.get("Origin") != request.host_url.rstrip("/")
        ):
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
        if "db" in g and res.status_code < 400 and request.endpoint != "static":
            try:
                with g.db:
                    traffic.record_hit(
                        g.db,
                        request.path,
                        request.headers.get("User-Agent", ""),
                        request.headers.get("Referer", ""),
                        request.args.get("utm_source", ""),
                        emit_log=bool(os.getenv("VERCEL")),
                    )
            except Exception:
                pass
        extra_scripts = []
        extra_connect = []
        if os.getenv("PLAUSIBLE_DOMAIN"):
            extra_scripts.append("https://plausible.io")
            extra_connect.append("https://plausible.io")
        umami_src = os.getenv("UMAMI_SRC", "").strip()
        if umami_src and os.getenv("UMAMI_WEBSITE_ID"):
            u = urlsplit(umami_src)
            if u.scheme == "https" and u.netloc:
                origin_u = f"https://{u.netloc}"
                extra_scripts.append(origin_u)
                extra_connect.append(origin_u)
        if os.getenv("CF_ANALYTICS_TOKEN"):
            extra_scripts.append("https://static.cloudflareinsights.com")
            extra_connect.append("https://cloudflareinsights.com")
        script_src = " ".join(["'self'", *extra_scripts])
        connect_src = " ".join(["'self'", *extra_connect])
        csp = (
            f"default-src 'self'; script-src {script_src}; connect-src {connect_src}; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"
        )
        is_public_cacheable = (
            not editor
            and request.method == "GET"
            and res.status_code == 200
            and request.endpoint != "static"
            and not request.path.startswith(
                ("/desk", "/mcp", "/webhooks", "/healthz", "/r/")
            )
            and not re.match(r"^/(?:fr|en)/(?:pending|confirm/|unsubscribe/)", request.path)
        )
        if request.endpoint == "static":
            cache_control = (
                "public, max-age=31536000, immutable"
                if (os.getenv("VERCEL") and request.args.get("v"))
                else "no-cache"
            )
        elif is_public_cacheable:
            cache_control = res.headers.get(
                "Cache-Control",
                "public, max-age=60, s-maxage=300, stale-while-revalidate=600",
            )
        else:
            cache_control = "private, no-store"
        sec_headers = {
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": csp,
            "Referrer-Policy": "same-origin",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
            "Cache-Control": cache_control,
        }
        if request.is_secure or os.getenv("VERCEL"):
            sec_headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        res.headers.update(sec_headers)
        return res

    @app.template_filter("format_body")
    def format_body(value):
        chunks = []
        for block in (value or "").split("\n\n"):
            lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
            if not lines:
                continue
            if len(lines) == 1 and re.match(r"^#{2,3}\s+", lines[0]):
                heading = re.sub(r"^#{2,3}\s+", "", lines[0])
                chunks.append(f"<h3>{html_escape(heading)}</h3>")
            elif all(re.match(r"^[-*•]\s+", ln) for ln in lines):
                items = "".join(
                    f"<li>{html_escape(re.sub(r'^[-*•]\\s+', '', ln))}</li>" for ln in lines
                )
                chunks.append(f"<ul>{items}</ul>")
            else:
                chunks.append(f"<p>{html_escape(' '.join(lines))}</p>")
        return Markup("".join(chunks))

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
            asset_v=ASSET_V,
            analytics=dict(
                vercel=bool(os.getenv("VERCEL")),
                plausible_domain=os.getenv("PLAUSIBLE_DOMAIN", "").strip(),
                umami_src=os.getenv("UMAMI_SRC", "").strip(),
                umami_id=os.getenv("UMAMI_WEBSITE_ID", "").strip(),
                cf_token=os.getenv("CF_ANALYTICS_TOKEN", "").strip(),
            ),
        )

    @app.errorhandler(404)
    def missing(e):
        return render_template("page.html", page="404"), 404

    @app.get("/")
    def start():
        return redirect("/fr/")

    @app.get("/sponsor")
    def sponsor_root():
        return redirect("/fr/sponsor", 302)

    @app.get("/<any(fr,en):lang>/cards/<slug>.svg")
    def story_card_svg(lang, slug):
        rows = stories(g.db, lang)
        item = rows.get(slug)
        if not item:
            abort(404)
        meta = editorial_cards.extract_story_card_meta(item, scout_db_path(), lang)
        svg = editorial_cards.render_story_svg(item, meta, lang)
        res = Response(svg, mimetype="image/svg+xml")
        res.headers["Cache-Control"] = "public, max-age=3600"
        return res

    @app.get("/<any(fr,en):lang>/art/<slug>.svg")
    def story_art_svg(lang, slug):
        rows = stories(g.db, lang)
        item = rows.get(slug)
        if not item:
            abort(404)
        meta = editorial_cards.extract_story_card_meta(item, scout_db_path(), lang)
        svg = editorial_cards.render_editorial_art(item, meta, lang)
        res = Response(svg, mimetype="image/svg+xml")
        res.headers["Cache-Control"] = "public, max-age=3600"
        return res

    @app.get("/<any(fr,en):lang>/")
    @app.get("/<any(fr,en):lang>/<any(articles,archives,privacy,about,agents,sponsor,'feed.xml'):page>")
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
        scout_path = scout_db_path()
        for r in rows.values():
            r["meta"] = editorial_cards.extract_story_card_meta(r, scout_path, lang)
        selected = [rows[k] for k in issue["slugs"].split(",") if k in rows]
        if not selected:
            selected = list(rows.values())[:3]
        radar_preview = None
        if page == "home" and scout_path.is_file():
            try:
                sdb = sqlite3.connect(scout_path.resolve().as_uri() + "?mode=ro", uri=True)
                try:
                    now_ts = int(time.time())
                    top_leads = confrontation.confront_leads(sdb, now_ts)[:3]
                    top_startups = osint_sources.list_startups(sdb, limit=3)
                    radar_preview = {"leads": top_leads, "startups": top_startups}
                finally:
                    sdb.close()
            except Exception:
                radar_preview = None
        related = (
            [r for r in rows.values() if r["slug"] != story["slug"]][:3]
            if story
            else []
        )
        site_origin = geo.origin(request.url_root)
        og_slug = story["slug"] if story else (selected[0]["slug"] if selected else None)
        og_image = f"{site_origin}/{lang}/cards/{og_slug}.svg" if og_slug else None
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
        kit_stats = sponsors.media_kit_stats(g.db, scout_path) if page == "sponsor" else None
        jsonld = geo.build_jsonld(page, lang, request.url_root, story=story, issue=issue)
        return render_template(
            "page.html",
            page=page,
            issue=issue,
            issues=issues,
            story=story,
            selected=selected,
            related=related,
            radar_preview=radar_preview,
            rows=rows,
            matches=matches,
            q=query,
            category=category,
            level=level,
            sponsor=sponsor,
            kit_stats=kit_stats,
            jsonld=jsonld,
            og_image=og_image,
            mcp_path=str(ROOT / "mcp_server.py"),
            python_path=str(ROOT / ".venv" / "bin" / "python"),
        )

    @app.post("/<lang>/subscribe")
    def subscribe(lang):
        if not limiter.allow(client_ip()):
            return render_template("page.html", page="invalid"), 429
        if request.form.get("website", "").strip():
            return redirect(f"/{lang}/pending", 303)
        email = request.form.get("email", "").strip().lower()
        if (
            len(email) > 254
            or not re.fullmatch(r"[a-z0-9._%+'-]+@[a-z0-9.-]+\.[a-z]{2,63}", email)
            or ".." in email
        ):
            return render_template("page.html", page="invalid"), 400
        level = request.form.get("level", "all")
        referred_by = (request.form.get("ref") or request.args.get("ref") or "").strip() or None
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
            subscribers.upsert_profile(g.db, email, level=level, referred_by=referred_by)
        client = resend_client.ResendClient.from_env()
        secret = os.getenv("EMAIL_SIGNING_SECRET", "").strip()
        if client and secret:
            site = geo.origin(request.url_root)
            confirm_tok = resend_client.sign_token(email, lang, level, secret, action="confirm")
            unsub_tok = resend_client.sign_token(
                email, lang, level, secret, action="unsubscribe", ttl_seconds=None
            )
            confirm_url = f"{site}/{lang}/confirm/{confirm_tok}"
            unsub_url = f"{site}/{lang}/unsubscribe/{unsub_tok}"
            subject = (
                "Slop Letter · Confirm your subscription"
                if lang == "en"
                else "Slop Letter · Confirmez votre inscription"
            )
            text_body = (
                f"Confirm your Slop Letter subscription: {confirm_url}\n\nUnsubscribe: {unsub_url}"
                if lang == "en"
                else f"Confirmez votre inscription Slop Letter : {confirm_url}\n\nSe désinscrire : {unsub_url}"
            )
            try:
                client.send_email(
                    email,
                    subject,
                    email_ops.render_confirm_html(lang, confirm_url, unsub_url),
                    text_body,
                    headers=email_ops.one_click_headers(unsub_url),
                )
            except Exception:
                app.logger.exception("Resend confirmation email failed")
        return redirect(f"/{lang}/pending", 303)

    @app.get("/<lang>/pending")
    def pending(lang):
        return render_template(
            "page.html",
            page="pending",
            local=not (os.getenv("SMTP_HOST") or os.getenv("RESEND_API_KEY")),
        )

    @app.route(
        "/<lang>/<any(confirm,unsubscribe):action>/<token>", methods=["GET", "POST"]
    )
    def manage(lang, action, token):
        r = g.db.execute("select * from readers where token=?", (token,)).fetchone()
        secret = os.getenv("EMAIL_SIGNING_SECRET", "").strip()
        signed = (
            resend_client.verify_token(token, secret, expected_action=action)
            if (not r and secret)
            else None
        )
        if not r and not signed:
            abort(404)
        email = r["email"] if r else signed["email"]
        level = signed["level"] if signed else "all"
        unsub_token = token
        if request.method == "POST":
            with g.db:
                if action == "confirm":
                    if r:
                        g.db.execute("update readers set active=1 where token=?", (token,))
                        g.db.execute(
                            "delete from mail where issue=0 and email=?", (email,)
                        )
                        subscribers.mark_confirmed(g.db, email)
                    action = "confirmed"
                else:
                    if r:
                        g.db.execute("delete from readers where token=?", (token,))
                    action = "removed"
            client = resend_client.ResendClient.from_env()
            if client:
                try:
                    if action == "confirmed":
                        client.upsert_contact(email, lang=lang, level=level, unsubscribed=False)
                        if secret:
                            site = geo.origin(request.url_root)
                            unsub_token = resend_client.sign_token(
                                email, lang, level, secret, action="unsubscribe", ttl_seconds=None
                            )
                            unsub_url = f"{site}/{lang}/unsubscribe/{unsub_token}"
                            latest_url = f"{site}/{lang}/"
                            agents_url = f"{site}/{lang}/agents"
                            subject = (
                                "Welcome to Slop Letter"
                                if lang == "en"
                                else "Bienvenue sur Slop Letter"
                            )
                            text_body = (
                                f"You're subscribed to Slop Letter.\nLatest: {latest_url}\nMCP/Agents: {agents_url}\nUnsubscribe: {unsub_url}"
                                if lang == "en"
                                else f"Votre inscription Slop Letter est confirmée.\nDernière édition : {latest_url}\nMCP/Agents : {agents_url}\nSe désinscrire : {unsub_url}"
                            )
                            client.send_email(
                                email,
                                subject,
                                email_ops.render_welcome_html(lang, latest_url, agents_url, unsub_url),
                                text_body,
                                headers=email_ops.one_click_headers(unsub_url),
                            )
                    elif action == "removed":
                        client.unsubscribe_contact(email)
                except Exception:
                    app.logger.exception("Resend contact sync failed")
        return render_template("page.html", page=action, token=unsub_token)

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

    @app.post("/webhooks/email")
    def email_webhook():
        expected = os.getenv("EMAIL_WEBHOOK_SECRET", "").strip()
        if not expected:
            return {"error": "Webhook disabled"}, 503
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return {"error": "Invalid JSON"}, 400
        provided = request.headers.get("X-Webhook-Secret", "")
        try:
            with g.db:
                res = email_ops.process_bounce_webhook(
                    g.db, payload, expected_secret=expected, provided_secret=provided
                )
        except PermissionError:
            abort(403)
        return res, 200

    geo.register_geo(app, lambda: g.db, scout_db_path())
    mcp_http.register_mcp_http(app, path, scout_db_path())
    ops.register_ops(app, lambda: g.db, scout_db_path())
    radar_ui.register_radar(app, scout_db_path)
    start_guide.register_start_guide(app, stories, scout_db_path)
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
