"""Local editorial evidence and self-contained Slop Letter artwork."""

import hashlib
import html
import re
import sqlite3
import textwrap
import unicodedata
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit


_LICENSES = {
    "MIT": r"(?-i:MIT)|mit(?= licensed?\b)",
    "Apache-2.0": r"Apache[- ](?:v(?:ersion)?\s*)?2(?:\.0)?",
    "BSD-3-Clause": r"BSD[- ]3[- ]Clause",
    "AGPL-3.0": r"AGPL[- ]?v?3(?:\.0)?",
    "GPL-3.0": r"GPL[- ]?v?3(?:\.0)?",
}
_VERDICTS = {
    "early": ("Très précoce", "Early stage"),
    "established": ("Valeur sûre", "Established"),
    "test_now": ("À tester", "Worth testing"),
    "watch": ("À surveiller", "Watchlist"),
}


def _key(url):
    return url.strip().rstrip("/").lower()


def _rows(db, query, key):
    # Partial public snapshots can lack individual tables or columns.
    try:
        yield from db.execute(query, (key,))
    except sqlite3.Error:
        return


def _host(url):
    try:
        parts = urlsplit(url)
        if parts.scheme in ("https", "http"):
            return parts.hostname or ""
    except ValueError:
        pass
    return ""


def _enrich(db, meta, key, fr):
    match = "lower(rtrim(trim(topic), '/')) = ?"
    for stars, forks in _rows(db, f"""SELECT stars, forks FROM repo_stats
            WHERE {match} ORDER BY at DESC LIMIT 1""", key):
        for name, count in (("stars", stars), ("forks", forks)):
            if isinstance(count, int) and count >= 0:
                meta[name] = count

    seen = {key}
    for tag, link in _rows(db, f"SELECT tag, link FROM repo_events WHERE {match}", key):
        meta["release_tag"] = tag or ""
        if link and _host(link) and _key(link) not in seen:
            meta["sources"].append(("Notes de version" if fr else "Release notes", link))
            seen.add(_key(link))

    for column in ("repo_url", "url"):
        for (batch,) in _rows(db, f"""SELECT batch FROM startups
                WHERE lower(rtrim(trim({column}), '/')) = ? AND batch <> '' LIMIT 1""", key):
            meta["batch"] = batch
        if meta["batch"]:
            break

    for table in ("items", "osint_items"):
        for (link,) in _rows(db, f"SELECT url FROM {table} WHERE {match} ORDER BY url", key):
            if not link or _key(link) in seen:
                continue
            host = _host(link)
            for domain, label in (("news.ycombinator.com", "Hacker News"),
                                  ("reddit.com", "Reddit"), ("arxiv.org", "arXiv")):
                if host == domain or host.endswith("." + domain):
                    meta["sources"].append((label, link))
                    seen.add(_key(link))
                    break


def extract_story_card_meta(story, scout_db_path=None, lang="fr"):
    fr = lang == "fr"
    title, summary, body, test = (story.get(k) or "" for k in ("title", "summary", "body", "test"))
    text = " ".join((title, summary, body, test))
    evidence = summary + " " + body
    licenses = [name for name, pattern in _LICENSES.items()
                if re.search(rf"\b(?:{pattern})\b", evidence, re.I)]
    # Don't choose a preferred license when the article mentions several.
    license_name = licenses[0] if len(licenses) == 1 else ("À vérifier" if fr else "Unverified")
    url = story["url"]
    meta = dict(read_minutes=max(1, round(len(text.split()) / 180)),
                license=license_name, stars=None, forks=None, release_tag="", batch="",
                sources=[(story["project"], url)])
    if scout_db_path and _key(url):
        try:
            uri = Path(scout_db_path).absolute().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True, timeout=0.2)) as db:
                _enrich(db, meta, _key(url), fr)
        except (OSError, sqlite3.Error):
            pass

    stars = meta["stars"]
    if re.search(r"\b(?:immaturité|très\s+précoce|unproven|early)\b", text, re.I) or (
        stars is not None and stars < 200
    ):
        code = "early"
    elif stars is not None and stars >= 5000:
        code = "established"
    elif license_name in ("MIT", "Apache-2.0", "BSD-3-Clause"):
        code = "test_now"
    else:
        code = "watch"
    meta.update(verdict_code=code, verdict_label=_VERDICTS[code][not fr])
    return meta


def _escape(value):
    clean = re.sub(r"[^\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", " ", str(value))
    return html.escape(clean, quote=True)


def _line(value, limit):
    value = " ".join(value.split())
    return value if len(value) <= limit else value[:limit - 1].rstrip() + "…"


def _font_size(text, preferred, width):
    # Reserve extra space for broad capitals, emoji and full-width glyphs.
    units = sum(1.1 if c in "MWmw@%" or unicodedata.east_asian_width(c) in "WF"
                else 0.81 if c.isupper() else 0.35 if c.isspace() else 0.65
                for c in text)
    return min(preferred, int(width / max(1, units)))


def _emblem(url):
    """A repeatable folded-paper pattern keyed to the project's URL."""
    seed = hashlib.sha256(url.encode()).digest()
    folds = []
    for i in range(14):
        y = 16 + i * 14
        folds.append(f'<path d="M0 {y} l76 {-(seed[0] % 56) - 16} '
                     f'l80 {40 + seed[1] % 54} L244 {y - 30 - seed[2] % 64}"/>')
    return "".join(folds)


def render_story_svg(story, meta, lang="fr"):
    fr = lang == "fr"
    project = story["project"]
    title = " ".join((story.get("title") or project).split())
    lines = textwrap.wrap(title, width=25, max_lines=3, placeholder="…", break_on_hyphens=False)
    size = 68 if len(lines) == 1 else 56
    size = min((_font_size(line, size, 752) for line in lines), default=size)
    project_line = _line(project, 38)
    summary = _line(story.get("summary") or "", 56)
    headline = "".join(
        f'<text x="64" y="{245 + i * 62}" font-size="{size}" font-weight="800" '
        f'letter-spacing="{-size * 0.035:.1f}">{_escape(line)}</text>' for i, line in enumerate(lines)
    )
    section = " · ".join(filter(None, (story.get("category"), story.get("level_label") or story.get("level"))))
    section = _line(section, 29)
    badge = ""
    if section:
        badge = f'''<rect x="788" y="46" width="348" height="46" rx="23" fill="none" stroke="#092c3c"/>
        <text x="962" y="76" text-anchor="middle" font-size="{_font_size(section, 19, 310)}">{_escape(section)}</text>'''
    facts = []
    if meta.get("license") and meta["license"] not in ("À vérifier", "Unverified"):
        facts.append(("Licence " if fr else "License ") + meta["license"])
    if meta.get("stars") is not None:
        facts.append(f'{meta["stars"]:,} ' + ("étoiles" if fr else "stars"))
    if meta.get("read_minutes"):
        facts.append(f'{meta["read_minutes"]} min ' + ("de lecture" if fr else "read"))
    verdict = meta["verdict_label"]
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" viewBox="0 0 1200 630"
        font-family="Helvetica Neue, Arial, sans-serif" fill="#092c3c">
    <title>{_escape(project)} — {_escape(title)}</title>
    <defs>
      <pattern id="grid" width="24" height="24" patternUnits="userSpaceOnUse">
        <path d="M24 0H0V24" fill="none" stroke="#d4dad9"/>
      </pattern>
      <clipPath id="copy"><rect x="60" y="120" width="770" height="345"/></clipPath>
    </defs>
    <rect width="1200" height="630" fill="#f6f1e4"/>
    <path d="M24 24H1176V606H24Z M24 112H1176 M24 490H1176 M850 112V490" stroke="#d4dad9" fill="none"/>
    <g transform="translate(64 49)">
      <path d="M1 8Q1 3 6 3H36Q41 3 41 8V24Q41 30 35 30H30V34Q30 38 26 38Q22 38 22 34V30H15V32Q15 35 12 35Q9 35 9 32V30H6Q1 30 1 25Z"/>
      <path d="M5 8L21 19 37 8" fill="none" stroke="#f6f1e4" stroke-width="3.5"/>
    </g>
    <text x="118" y="80" font-size="33" font-weight="900" letter-spacing="-1.6">SLOP LETTER</text>
    {badge}
    <rect x="851" y="113" width="324" height="376" fill="url(#grid)"/>
    <g transform="translate(891 233)" fill="none" stroke="#1749cf" stroke-width="7" stroke-linejoin="round">
      {_emblem(story["url"])}
    </g>
    <g clip-path="url(#copy)">
      <text x="64" y="164" fill="#1749cf" font-size="{_font_size(project_line, 30, 750)}" font-style="italic" font-family="Georgia, serif">{_escape(project_line)}</text>
      {headline}
      <text x="64" y="437" font-size="{_font_size(summary, 23, 750)}">{_escape(summary)}</text>
    </g>
    <rect x="64" y="519" width="254" height="58" rx="29" fill="#1749cf"/>
    <text x="191" y="556" text-anchor="middle" font-size="24" font-weight="700" fill="#fff">{_escape(verdict)}</text>
    <text x="1136" y="556" text-anchor="end" font-size="23">{_escape("   ·   ".join(facts))}</text>
    </svg>'''
