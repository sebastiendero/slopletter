"""Bilingual reading paths through the published archive and Scout radar."""

import sqlite3
from contextlib import closing

from flask import Blueprint, g, render_template, request

import confrontation
from radar_ui import LEVELS, _snapshot


def _fresh_picks(path):
    db = _snapshot(path)
    if db is None:
        return []
    with closing(db):
        try:
            leads = confrontation.confront_leads(db)
        except sqlite3.DatabaseError:
            return []
    # Keep Radar's evidence ranking and require independent corroboration.
    return [
        lead for lead in leads
        if lead["verdict"] == "high_conviction"
        and (lead["maturity"] == "emerging" or lead["signal"] == "Breakout")
    ][:3]


def register_start_guide(app, stories_getter, scout_db_path_getter):
    bp = Blueprint("start_guide", __name__)

    @bp.get("/<any(fr,en):lang>/start")
    def start(lang):
        tracks = {level: [] for level in LEVELS}
        # Published stories arrive newest first. Show each project once per path.
        for story in stories_getter(g.db, lang).values():
            track = tracks.get(story["level"])
            if track is None or len(track) >= 3:
                continue
            project = story.get("project") or story["slug"]
            if all((s.get("project") or s["slug"]) != project for s in track):
                track.append(story)

        jsonld = {
            "@context": "https://schema.org",
            "@type": "CollectionPage",
            "name": "Par où commencer en IA" if lang == "fr" else "Where to start in AI",
            "inLanguage": lang,
            "url": request.base_url,
            "hasPart": [
                {
                    "@type": "Article",
                    "name": story["title"],
                    "url": f"{request.url_root}{lang}/stories/{story['slug']}",
                }
                for track in tracks.values() for story in track
            ],
        }
        return render_template(
            "start.html", page="start", tracks=tracks,
            fresh_picks=_fresh_picks(scout_db_path_getter()), jsonld=jsonld,
        )

    app.register_blueprint(bp)
