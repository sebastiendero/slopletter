import json, re, sqlite3
from urllib.parse import urlsplit
from flask import g, request, redirect, abort, render_template, Response
from website import ROOT, stories, today, CATEGORIES
from scout import shortlist
from signals_repo import enrich
import confrontation
import draft_edition
import osint_sources
import sponsor_metrics
import sponsors
import traffic
import time


def _scout_data():
    path = ROOT / "data/scout.db"
    if not path.exists():
        return [], [], None
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        now = int(time.time())
        try:
            items = confrontation.confront_leads(db, now)
        except Exception:
            items = enrich(db, shortlist(db, now), now)
        tables = {
            r[0]
            for r in db.execute("select name from sqlite_master where type='table'")
        }
        startups = osint_sources.list_startups(db, limit=30) if "startups" in tables else []
        try:
            briefing = confrontation.build_daily_briefing(db, now)
        except Exception:
            briefing = None
        return items, startups, briefing
    finally:
        db.close()


def leads():
    return _scout_data()[0]


def required(field):
    value = request.form.get(field, "").strip()
    if not value:
        abort(400)
    return value


def register(app):
    @app.get("/desk")
    def desk():
        choices = dict(g.db.execute("select topic,status from review"))
        items, startups, briefing = _scout_data()
        draft_slug = request.args.get("draft", "")
        active_draft = draft_edition.get_draft(g.db, draft_slug) if draft_slug else None
        reports_map = {r["sponsor_id"]: r for r in sponsor_metrics.campaign_report(g.db)}
        return render_template(
            "desk.html",
            items=items,
            startups=startups,
            briefing=briefing,
            drafts=draft_edition.list_drafts(g.db),
            active_draft=active_draft,
            sponsors_list=sponsors.list_sponsors(g.db),
            sponsor_reports=reports_map,
            choices=choices,
            rows=stories(g.db, "en"),
            issues=g.db.execute("select * from issues order by id desc").fetchall(),
            active=g.db.execute("select count(*) from readers where active").fetchone()[
                0
            ],
            mails=g.db.execute(
                "select * from mail join readers using(email) where sent is null"
            ).fetchall(),
        )

    @app.post("/desk/review")
    def review():
        state = required("state")
        if state not in ("keep", "pass", "new"):
            abort(400)
        with g.db:
            g.db.execute(
                "insert or replace into review values(?,?)", (required("topic"), state)
            )
        return redirect("/desk#leads", 303)

    @app.post("/desk/story")
    def story():
        slug = required("slug")
        section = required("section")
        url = required("url")
        if (
            not re.fullmatch("[a-z0-9-]{1,70}", slug)
            or section not in CATEGORIES
            or not url.startswith("https://")
            or not urlsplit(url).hostname
        ):
            abort(400)
        previous = request.form.get("editing")
        if previous and previous != slug:
            abort(400)
        values = [
            json.dumps(
                [required(lang + key) for key in ("title", "summary", "body", "test")]
            )
            for lang in ("fr", "en")
        ]
        with g.db:
            g.db.execute("begin immediate")
            if (
                not previous
                and g.db.execute(
                    "select 1 from stories where slug=?", (slug,)
                ).fetchone()
            ):
                return (
                    "This slug is already in use. Go back and choose a different slug.",
                    409,
                )
            g.db.execute(
                """insert into stories values (?,?,?,?,?,?,?,?) on conflict(slug) do update set
         project=excluded.project,section=excluded.section,url=excluded.url,fr=excluded.fr,en=excluded.en""",
                (
                    slug,
                    required("project"),
                    section,
                    url,
                    list(CATEGORIES).index(section),
                    *values,
                    today(),
                ),
            )
            if request.form.get("topic"):
                g.db.execute(
                    "insert or replace into review values(?,'published')",
                    (request.form["topic"],),
                )
            draft_edition.delete_draft(g.db, slug)
        return redirect("/en/stories/" + slug, 303)

    @app.post("/desk/issue")
    def issue():
        slugs = list(dict.fromkeys(request.form.getlist("slug")))
        if not slugs or not set(slugs) <= stories(g.db, "en").keys():
            abort(400)
        with g.db:
            g.db.execute(
                "insert into issues(fr,en,slugs,published) values(?,?,?,?)",
                (required("fr"), required("en"), ",".join(slugs), today()),
            )
        return redirect("/desk#issues", 303)

    @app.post("/desk/queue/<int:number>")
    def queue(number):
        if not g.db.execute("select id from issues where id=?", (number,)).fetchone():
            abort(404)
        with g.db:
            g.db.execute(
                "insert or ignore into mail(email,issue) select email,? from readers where active=1",
                (number,),
            )
        return redirect("/desk#mail", 303)

    @app.get("/desk/mail/<int:mid>")
    def preview(mid):
        from delivery import render

        msg = render(g.db, mid, "http://127.0.0.1:8765")
        if msg is None:
            abort(404)
        return msg.get_body(("html",)).get_content()

    @app.post("/desk/sponsor")
    def add_sponsor():
        issue_raw = request.form.get("issue_id", "").strip()
        issue_id = int(issue_raw) if issue_raw.isdigit() else None
        try:
            with g.db:
                sponsors.create_sponsor(
                    g.db,
                    required("name"),
                    required("tagline_fr"),
                    required("tagline_en"),
                    required("body_fr"),
                    required("body_en"),
                    required("cta_fr"),
                    required("cta_en"),
                    required("url"),
                    slot_type=request.form.get("slot_type", "primary"),
                    issue_id=issue_id,
                    active=True,
                )
        except ValueError:
            abort(400)
        return redirect("/desk#sponsors", 303)

    @app.post("/desk/sponsor/<int:sid>/toggle")
    def toggle_sponsor(sid):
        state = request.form.get("active") == "1"
        with g.db:
            sponsors.toggle_sponsor(g.db, sid, state)
        return redirect("/desk#sponsors", 303)

    @app.post("/desk/sponsor/<int:sid>/delete")
    def remove_sponsor(sid):
        with g.db:
            sponsors.delete_sponsor(g.db, sid)
        return redirect("/desk#sponsors", 303)

    @app.get("/desk/sponsor/<int:sid>/report")
    def sponsor_report(sid):
        report = sponsor_metrics.campaign_report(g.db, sid)
        if not report:
            abort(404)
        return Response(sponsor_metrics.render_report_text(report), mimetype="text/plain")

    @app.get("/desk/traffic")
    def traffic_report():
        days = request.args.get("days", default=7, type=int) or 7
        return Response(
            json.dumps(traffic.summary(g.db, days=max(1, min(days, 90))), indent=2),
            mimetype="application/json",
        )

    @app.post("/desk/drafts")
    def generate_drafts():
        path = ROOT / "data/scout.db"
        if path.exists():
            scout_db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
            try:
                with g.db:
                    draft_edition.generate_daily_drafts(g.db, scout_db, int(time.time()))
            finally:
                scout_db.close()
        return redirect("/desk#briefing", 303)

    @app.post("/desk/drafts/<slug>/delete")
    def remove_draft(slug):
        with g.db:
            draft_edition.delete_draft(g.db, slug)
        return redirect("/desk#briefing", 303)

    @app.post("/desk/briefing")
    def generate_briefing():
        path = ROOT / "data/scout.db"
        if path.exists():
            db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
            try:
                briefing = confrontation.build_daily_briefing(db, int(time.time()))
                reports = ROOT / "reports"
                reports.mkdir(exist_ok=True)
                (reports / f"daily-{briefing['date']}.md").write_text(
                    confrontation.render_briefing_markdown(briefing, lang="en")
                )
                (reports / "latest-briefing.json").write_text(
                    json.dumps(briefing, indent=2, ensure_ascii=False)
                )
            finally:
                db.close()
        return redirect("/desk#briefing", 303)
