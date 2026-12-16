"""Prepare the morning desk's bilingual drafts without publishing anything."""

import hashlib
import json
import re
import time
import unicodedata
from urllib.parse import urlsplit

import confrontation
import scout


def setup(db):
    db.execute("""
        CREATE TABLE IF NOT EXISTS drafts(
            slug text primary key, project text not null, section text not null,
            url text not null, level text not null, fr text not null, en text not null,
            topic text, source_note text, created integer not null,
            status text not null default 'draft')
    """)


def slugify(text):
    ascii_text = unicodedata.normalize("NFKD", text.casefold()).encode("ascii", "ignore")
    slug = re.sub("[^a-z0-9]+", "-", ascii_text.decode()).strip("-")
    return slug[:60].rstrip("-") or "lead-" + hashlib.sha256(text.encode()).hexdigest()[:10]


def infer_section(lead):
    text = " ".join(lead.get(k) or "" for k in ("title", "body", "snippet", "source"))
    text = text.casefold().replace("_", " ")
    if re.search(r"\b(voice|speech|audio|tts|stt|asr|whisper|transcription|voix|vocal\w*)\b", text):
        return "voice"
    if re.search(r"\b(agents?|agentic|mcp|multiagent|orchestration|autonomous)\b", text):
        return "agents"
    if re.search(r"\b(apps?|desktop|mobile|gui|web[ -]?ui|ios|android)\b", text):
        return "apps"
    sources = set(lead.get("source_families") or lead.get("links") or ())
    if sources & {"hf", "huggingface", "arxiv"} or re.search(
        r"\b(models?|modèles?|llms?|weights|embeddings?|quantiz\w*|fine[ -]?tun\w*|"
        r"transformers?|diffusion|hugging[ -]?face|hf|arxiv)\b", text
    ):
        return "models"
    return "apps"


# Each pair is an editorial question and a proposed check, never a result.
_PROMPTS = {
    "voice": (
        ("Que reste-t-il de la voix dans le bruit ?",
         "Comparer le même extrait avec et sans bruit de fond. Relever les mots perdus ou déformés."),
        ("What happens to speech in noise?",
         "Compare the same clip with and without background noise. Log missing or distorted words."),
    ),
    "apps": (
        ("Peut-on reproduire la démo ?",
         "Reprendre la démo sur un profil vierge, puis changer une entrée. Noter les étapes manquantes et les écarts."),
        ("Can you reproduce the demo?",
         "Repeat the demo with a fresh profile, then change one input. Record missing steps and discrepancies."),
    ),
    "models": (
        ("Le résultat annoncé est-il reproductible ?",
         "Rejouer un exemple documenté avec les mêmes paramètres. Comparer la sortie à la référence et noter le matériel utilisé."),
        ("Is the reported result reproducible?",
         "Rerun a documented example with matching settings. Compare output with the reference and record the hardware used."),
    ),
    "agents": (
        ("Quand faut-il intervenir ?",
         "Dans un environnement isolé, confier une tâche documentée puis retirer un outil. Noter les blocages et les demandes d’aide."),
        ("When does it need help?",
         "In a sandbox, assign a documented task, then remove one tool. Record failures and requests for help."),
    ),
}

_SIGNALS = {
    "breakout_plus_buzz": ("percée et discussions", "breakout and discussion"),
    "release_plus_buzz": ("sortie et discussions", "release and discussion"),
    "paper_to_code": ("article et code", "paper and code"),
    "switching_chatter": ("migration évoquée", "switching discussed"),
    "startup_with_traction": ("startup avec signes d’activité", "startup showing activity"),
}


def draft_from_lead(lead):
    """Return a story mapping with decoded [title, summary, body, test] lists."""
    links = lead.get("links") or {}
    topic = lead.get("topic") or ""
    urls = (topic, lead.get("url"), *links.values())
    url = next((u for raw in urls if raw and (u := scout.canonical(raw))), "")
    parts = urlsplit(url)
    path = parts.path.strip("/").split("/")
    title = " ".join((lead.get("title") or "").split())
    if parts.hostname in ("github.com", "huggingface.co") and len(path) >= 2:
        project = path[1]
        if title.split("/")[-1].casefold() == project.casefold():
            project = title.split("/")[-1]
    else:
        project = title[:90] or parts.hostname or topic or "OSINT"
    section = infer_section(lead)
    families = lead.get("source_families") or list(links)
    if not families and lead.get("source"):
        families = [lead["source"]]
    facts = [", ".join(confrontation.LABELS.get(s, s) for s in families)]
    if lead.get("stars") is not None:
        facts.append(f"{lead['stars']}★")
    evidence = " · ".join(filter(None, facts))
    note = lead.get("confrontation_note") or ""
    signals = lead.get("compound_signals") or []

    def copy(index):
        question, test = _PROMPTS[section][index]
        facts, assessment = evidence, note
        # The briefing's own notes already contain a localized list of facts.
        fields = {"source_families", "stars", "compound_signals", "release_url",
                  "contributors", "verdict"}
        if (note and fields <= lead.keys()
                and set(families) <= confrontation.LABELS.keys()
                and note == confrontation._note(lead)):
            localized = confrontation._note(lead, fr=index == 0)
            facts, _, assessment = localized.partition(". ")
        summary = ("Veille OSINT", "OSINT watch")[index]
        if facts:
            summary += " · " + facts
        body = [("Aucun essai effectué par la rédaction.", "No editorial testing yet.")[index]]
        if assessment:
            body.append(assessment)
        if signals:
            labels = ", ".join(_SIGNALS.get(tag, (tag, tag))[index] for tag in signals)
            body.append(("Signaux croisés — ", "Combined signals — ")[index] + labels + ".")
        return [f"{project} — {question}", summary, " ".join(body), test]

    return dict(slug=slugify(project), project=project, section=section, url=url,
                level=lead.get("level") or confrontation.classify_level(lead)["level"],
                fr=copy(0), en=copy(1), topic=topic or url, source_note=note)


def _ranked(briefing):
    if briefing.get("morning_signal"):
        yield briefing["morning_signal"]
    yield from briefing.get("osint_confrontation", ())
    yield from briefing.get("breakouts_and_startups", ())
    for group in briefing.get("by_level", {}).values():
        yield from group


def generate_daily_drafts(letter_db, scout_db, now=None, limit=5):
    """Return created/skipped slugs and suggested issue titles. Never edit live issues."""
    now = int(time.time()) if now is None else int(now)
    briefing = confrontation.build_daily_briefing(scout_db, now)
    setup(letter_db)
    created, skipped, projects = [], [], []
    seen = set()
    with letter_db:
        for lead in _ranked(briefing):
            if len(created) >= limit:
                break
            draft = draft_from_lead(lead)
            slug = draft["slug"]
            if slug in seen:
                continue
            seen.add(slug)
            if not draft["url"]:
                skipped.append(slug)
                continue
            for lang in ("fr", "en"):
                draft[lang] = json.dumps(draft[lang], ensure_ascii=False)
            inserted = letter_db.execute("""
                INSERT INTO drafts(slug,project,section,url,level,fr,en,topic,source_note,created)
                SELECT :slug,:project,:section,:url,:level,:fr,:en,:topic,:source_note,:created
                WHERE NOT EXISTS (SELECT 1 FROM stories WHERE slug=:slug)
                ON CONFLICT(slug) DO NOTHING
            """, dict(draft, created=now))
            if inserted.rowcount:
                created.append(slug)
                projects.append(draft["project"])
            else:
                skipped.append(slug)
    names = ", ".join(projects)
    return dict(created=created, skipped=skipped,
                suggested_issue_fr=f"À vérifier ce matin — {names}" if names else "",
                suggested_issue_en=f"On the watchlist — {names}" if names else "")


def _read(cursor):
    columns = [c[0] for c in cursor.description]
    for row in cursor:
        draft = dict(zip(columns, row))
        for lang in ("fr", "en"):
            draft[lang] = json.loads(draft[lang])
        yield draft


def list_drafts(letter_db):
    setup(letter_db)
    return list(_read(letter_db.execute("SELECT * FROM drafts ORDER BY created DESC, rowid")))


def get_draft(letter_db, slug):
    setup(letter_db)
    return next(_read(letter_db.execute("SELECT * FROM drafts WHERE slug=?", (slug,))), None)


def delete_draft(letter_db, slug):
    setup(letter_db)
    with letter_db:
        return bool(letter_db.execute("DELETE FROM drafts WHERE slug=?", (slug,)).rowcount)
