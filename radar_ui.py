"""Public, read-only views of the latest Scout snapshot."""

import sqlite3
import time
from contextlib import closing
from pathlib import Path

from flask import Blueprint, render_template, request

import confrontation
import osint_sources


PRESETS = (("ollama", "llama.cpp"), ("vllm", "ollama"), ("transformers", "langchain"))
LEVELS = ("beginner", "practitioner", "advanced")
LABELS = {
    "beginner": ("Débutant", "Beginner"),
    "practitioner": ("Intermédiaire", "Practitioner"),
    "advanced": ("Avancé", "Advanced"),
    "emerging": ("Émergent", "Emerging"),
    "established": ("Établi", "Established"),
    "high_conviction": ("Signal solide", "High conviction"),
    "established_mover": ("Projet établi en mouvement", "Established mover"),
    "hype_watch": ("Engouement à vérifier", "Hype watch"),
    "under_the_radar": ("Sous le radar", "Under the radar"),
    "breakout_plus_buzz": ("Percée et discussions", "Breakout and buzz"),
    "release_plus_buzz": ("Version et discussions", "Release and buzz"),
    "paper_to_code": ("De la recherche au code", "Paper to code"),
    "switching_chatter": ("Migration évoquée", "Switching discussed"),
    "startup_with_traction": ("Startup en progression", "Startup gaining traction"),
    "hidden_gem": ("Pépite émergente", "Hidden gem"),
    "cross_world_buzz": ("Convergence multi-sources", "Cross-world convergence"),
}


def _snapshot(path):
    if not path or not Path(path).is_file():
        return None
    try:
        return sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    except sqlite3.OperationalError:
        return None


def _notes(db):
    notes = {}
    cursor = db.cursor()
    cursor.row_factory = sqlite3.Row
    columns = {row[1] for row in db.execute("PRAGMA table_info(community_notes)")}
    order = " ORDER BY at DESC" if "at" in columns else ""
    for row in cursor.execute("SELECT * FROM community_notes" + order):
        note = dict(row)
        topic_notes = notes.setdefault(note["topic"], [])
        if len(topic_notes) < 3:
            topic_notes.append(note)
    return notes


def register_radar(app, scout_db_path_getter):
    bp = Blueprint("radar", __name__)

    @bp.context_processor
    def labels():
        return dict(radar_labels=LABELS, source_labels=confrontation.LABELS)

    @bp.get("/<any(fr,en):lang>/radar")
    def radar(lang):
        active_filter = request.args.get("filter", "all")
        if active_filter not in ("breakout", "compound", "startups"):
            active_filter = "all"
        level = request.args.get("level", "all")
        if level not in LEVELS:
            level = "all"

        leads, startups, notes = [], [], {}
        db = _snapshot(scout_db_path_getter())
        if db is not None:
            with closing(db):
                tables = {
                    r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
                }
                leads = confrontation.confront_leads(db, int(time.time()))
                if "startups" in tables:
                    startups = osint_sources.list_startups(db, limit=30)
                if "community_notes" in tables:
                    notes = _notes(db)

        if level != "all":
            leads = [lead for lead in leads if lead["level"] == level]
            startups = [
                s for s in startups
                if confrontation.classify_level({
                    "title": s["name"] or "", "body": s["one_liner"] or "", "links": {}
                })["level"] == level
            ]
        groups = {
            "all": leads,
            "breakout": [lead for lead in leads if lead["signal"] == "Breakout"],
            "compound": [lead for lead in leads if lead["compound_signals"]],
            "startups": startups,
        }
        visible = [] if active_filter == "startups" else groups[active_filter]
        if lang == "fr":
            for lead in visible:
                lead["confrontation_note"] = confrontation._note(lead, fr=True)
        return render_template(
            "radar.html",
            page="radar",
            leads=visible,
            startups=startups,
            notes_by_topic=notes,
            active_filter=active_filter,
            active_level=level,
            stats={key: len(rows) for key, rows in groups.items()},
        )

    @bp.get("/<any(fr,en):lang>/compare")
    def compare(lang):
        a, b = (request.args.get(key, "").strip() for key in ("a", "b"))
        result = None
        if a and b:
            db = _snapshot(scout_db_path_getter())
            if db is not None:
                with closing(db):
                    result = confrontation.compare_topics(db, a, b, int(time.time()))
        return render_template(
            "compare.html", page="compare", a=a, b=b, result=result, presets=PRESETS
        )

    app.register_blueprint(bp)
