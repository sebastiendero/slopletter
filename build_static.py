"""Build a static, CDN-ready Slop Letter site (HTML, RSS, GEO, and JSON APIs)."""

import argparse
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

import draft_edition
import website

ROOT = Path(__file__).resolve().parent
ATTR_RE = re.compile(r'(?P<attr>\b(?:href|src|action)=["\'])/(?!/)')


def _rewrite_base_path(html_text, base_path):
    if not base_path:
        return html_text
    prefix = "/" + base_path.strip("/") + "/"
    return ATTR_RE.sub(lambda m: f"{m.group('attr')}{prefix}", html_text)


def _auto_publish_today(letter_db, scout_db_path, now=None):
    """Auto-publish today's OSINT drafts into the build DB as a fresh daily edition."""
    if not scout_db_path or not Path(scout_db_path).exists():
        return None
    now = int(now or time.time())
    scout_db = sqlite3.connect(Path(scout_db_path).resolve().as_uri() + "?mode=ro", uri=True)
    try:
        with letter_db:
            res = draft_edition.generate_daily_drafts(letter_db, scout_db, now=now, limit=4)
            drafts = draft_edition.list_drafts(letter_db)
            if not drafts:
                return None
            today_str = website.today()
            published_slugs = []
            for d in drafts[:4]:
                slug = d["slug"]
                section = d["section"] if d["section"] in website.CATEGORIES else "apps"
                art = list(website.CATEGORIES).index(section)
                letter_db.execute(
                    """insert or replace into stories
                       (slug, project, section, url, art, fr, en, published)
                       values (?,?,?,?,?,?,?,?)""",
                    (
                        slug,
                        d["project"],
                        section,
                        d["url"],
                        art,
                        json.dumps(d["fr"]),
                        json.dumps(d["en"]),
                        today_str,
                    ),
                )
                published_slugs.append(slug)
            if published_slugs:
                title_fr = res.get("suggested_issue_fr") or f"Briefing IA du {today_str}"
                title_en = res.get("suggested_issue_en") or f"AI Morning Briefing · {today_str}"
                existing = letter_db.execute(
                    "select id from issues where published=? and id > 1", (today_str,)
                ).fetchone()
                if existing:
                    letter_db.execute(
                        "update issues set fr=?, en=?, slugs=? where id=?",
                        (title_fr, title_en, ",".join(published_slugs), existing["id"]),
                    )
                else:
                    letter_db.execute(
                        "insert into issues(fr, en, slugs, published) values (?,?,?,?)",
                        (title_fr, title_en, ",".join(published_slugs), today_str),
                    )
            return published_slugs
    finally:
        scout_db.close()


def _write_route(client, route, dest_path, base_path="", is_html=True):
    resp = client.get(route)
    if resp.status_code != 200:
        raise RuntimeError(f"Failed to render {route}: HTTP {resp.status_code}")
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    if is_html:
        text = _rewrite_base_path(resp.get_data(as_text=True), base_path)
        dest_path.write_text(text, encoding="utf-8")
    else:
        dest_path.write_bytes(resp.get_data())


def build_site(
    out_dir,
    site_url="https://slopletter.example",
    base_path="",
    source_db=None,
    scout_db=None,
    auto_issue=False,
):
    out = Path(out_dir)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)

    clean_site_url = site_url.rstrip("/")
    clean_base = base_path.strip("/")
    prev_site_url = os.environ.get("SITE_URL")
    os.environ["SITE_URL"] = clean_site_url
    try:
        with tempfile.TemporaryDirectory() as tmp:
            build_db = Path(tmp) / "letter.db"
            if source_db and Path(source_db).exists():
                shutil.copy2(source_db, build_db)
            website.init(build_db)

            scout_path = Path(scout_db) if scout_db else (ROOT / "data" / "scout.db")
            if auto_issue:
                db = website.connect(build_db)
                try:
                    _auto_publish_today(db, scout_path)
                finally:
                    db.close()

            app = website.create(build_db, editor=False)
            # Ensure trusted host matches test client
            host = urlsplit(clean_site_url).hostname or "localhost"
            if host not in app.config["TRUSTED_HOSTS"]:
                app.config["TRUSTED_HOSTS"].append(host)
            client = app.test_client()

            # Root redirect to /fr/
            target_fr = f"/{clean_base}/fr/" if clean_base else "/fr/"
            (out / "index.html").write_text(
                f'<!doctype html><html lang="fr"><head><meta charset="utf-8">'
                f'<meta http-equiv="refresh" content="0;url={target_fr}">'
                f'<title>Slop Letter</title></head><body>'
                f'<p><a href="{target_fr}">Slop Letter</a></p></body></html>\n',
                encoding="utf-8",
            )
            (out / ".nojekyll").write_text("", encoding="utf-8")

            # Discover stories & issues from build DB
            db = website.connect(build_db)
            try:
                story_slugs = [r["slug"] for r in db.execute("select slug from stories")]
                issue_ids = [r["id"] for r in db.execute("select id from issues")]
            finally:
                db.close()

            # Render HTML pages for FR & EN
            static_pages = ("", "articles", "archives", "radar", "start", "compare", "agents", "sponsor", "about", "privacy")
            for lang in ("fr", "en"):
                for p in static_pages:
                    route = f"/{lang}/{p}"
                    dest = out / lang / (f"{p}/index.html" if p else "index.html")
                    _write_route(client, route, dest, base_path=clean_base, is_html=True)
                for slug in story_slugs:
                    _write_route(
                        client,
                        f"/{lang}/stories/{slug}",
                        out / lang / "stories" / slug / "index.html",
                        base_path=clean_base,
                        is_html=True,
                    )
                    _write_route(
                        client,
                        f"/{lang}/cards/{slug}.svg",
                        out / lang / "cards" / f"{slug}.svg",
                        is_html=False,
                    )
                for iid in issue_ids:
                    _write_route(
                        client,
                        f"/{lang}/issues/{iid}",
                        out / lang / "issues" / str(iid) / "index.html",
                        base_path=clean_base,
                        is_html=True,
                    )
                _write_route(
                    client,
                    f"/{lang}/feed.xml",
                    out / lang / "feed.xml",
                    is_html=False,
                )

            # Render GEO & discovery files
            for fname in ("llms.txt", "llms-full.txt", "robots.txt", "sitemap.xml"):
                _write_route(client, f"/{fname}", out / fname, is_html=False)

            # Render read-only Agent JSON API snapshots
            api_routes = (
                ("latest", "/api/v1/latest?lang=en"),
                ("latest-fr", "/api/v1/latest?lang=fr"),
                ("stories", "/api/v1/stories?lang=en"),
                ("signals", "/api/v1/signals?limit=25"),
                ("startups", "/api/v1/startups?limit=40"),
                ("briefing", "/api/v1/briefing?lang=en"),
                ("briefing-fr", "/api/v1/briefing?lang=fr"),
            )
            for name, route in api_routes:
                _write_route(client, route, out / "api" / "v1" / name, is_html=False)
                _write_route(client, route, out / "api" / "v1" / f"{name}.json", is_html=False)

            # Copy static assets
            shutil.copytree(ROOT / "static", out / "static")
            return {
                "out": str(out),
                "stories": len(story_slugs),
                "issues": len(issue_ids),
                "site_url": clean_site_url,
                "base_path": clean_base,
            }
    finally:
        if prev_site_url is None:
            os.environ.pop("SITE_URL", None)
        else:
            os.environ["SITE_URL"] = prev_site_url


def main():
    parser = argparse.ArgumentParser(description="Export static Slop Letter site")
    parser.add_argument("--out", default=str(ROOT / "_site"))
    parser.add_argument("--site-url", default=os.getenv("SITE_URL", "https://slopletter.example"))
    parser.add_argument("--base-path", default="")
    parser.add_argument("--auto-issue", action="store_true")
    args = parser.parse_args()
    summary = build_site(
        out_dir=args.out,
        site_url=args.site_url,
        base_path=args.base_path,
        auto_issue=args.auto_issue,
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
