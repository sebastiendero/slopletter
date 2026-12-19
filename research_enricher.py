"""Collect public project evidence and attributable scout quotes for a draft."""

import base64
from contextlib import closing
from html import unescape
import json
import os
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


_SLUG = r"[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+"
_COUNTS = ("stargazers_count", "forks_count", "open_issues_count")


def clean_readme(markdown_text, max_chars=3500) -> str:
    """Keep Markdown prose, headings and lists, skipping fenced examples."""
    lines = []
    fence = None
    for line in (markdown_text or "").splitlines():
        stripped = line.strip()
        if fence:
            if stripped.startswith(fence) and not stripped.strip(fence[0]):
                fence = None
            continue
        marker = re.match(r"`{3,}|~{3,}", stripped)
        if marker:
            fence = marker.group()
            continue
        lines.append(line)
    text = "\n".join(lines)
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"<br\s*/?>|</(?:p|div|li)>", "\n", text, flags=re.I)
    text = re.sub(r"</?[a-zA-Z][\w-]*(?:\s[^<>]*)?/?>", "", text)
    # Remove linked badges before standalone images so their targets disappear too.
    target = r"(?:\([^\n)]*\)|\[[^\]\n]*\])"
    image = r"!\[[^\]\n]*\]" + target
    text = re.sub(r"\[" + image + r"\]" + target, "", text)
    text = re.sub(image, "", text)
    text = re.sub(r"(?m)^\s*\[[^\]\n]+\]:\s*https?://[^\n]*", "", text)
    text = re.sub(r"\[([^\]\n]+)\]\([^\n)]*\)", r"\1", text)
    text = "\n".join(line.strip() for line in unescape(text).splitlines())
    return re.sub(r"\n{3,}", "\n\n", text).strip()[:max_chars].rstrip()


def extract_github_slug(url) -> str | None:
    if not isinstance(url, str):
        return None
    match = re.match(rf"(?i:https://github\.com/)({_SLUG})(?=[/?#]|$)", url.strip())
    if not match:
        return None
    slug = match.group(1).removesuffix(".git")
    return slug if slug.split("/")[1] not in ("", ".", "..") else None


def _github_raw(slug, suffix, opener):
    try:
        req = Request("https://api.github.com/repos/" + slug + suffix,
                      headers={"User-Agent": "SlopLetterScout/1"})
        token = os.getenv("GITHUB_TOKEN", "").strip()
        if token:
            # urllib must never copy the bearer token to a redirect target.
            req.add_unredirected_header("Authorization", "Bearer " + token)
        with (opener or urlopen)(req, timeout=10) as response:
            return json.load(response)
    except Exception:
        # Each endpoint is optional, including when GitHub rate-limits us.
        return None


def _github_json(slug, suffix, opener):
    data = _github_raw(slug, suffix, opener)
    return data if isinstance(data, dict) else {}


def _github_list(slug, suffix, opener):
    data = _github_raw(slug, suffix, opener)
    return data if isinstance(data, list) else []


def _empty_project():
    return dict(description="", readme_excerpt="", license="", language="",
                homepage="", topics=[], release_tag="", release_notes="",
                top_issues=[], repo_signals={})


def fetch_github_dossier(repo_slug, opener=None) -> dict:
    result = {**_empty_project(), **dict.fromkeys(_COUNTS)}
    if not re.fullmatch(_SLUG, repo_slug or "") or repo_slug.split("/")[1] in (".", ".."):
        return result

    repo = _github_json(repo_slug, "", opener)
    for key in ("description", "language", "homepage"):
        result[key] = repo.get(key) or ""
    if isinstance(repo.get("license"), dict):
        result["license"] = repo["license"].get("spdx_id") or ""
    result["topics"] = repo.get("topics") or []
    for key in _COUNTS:
        result[key] = repo.get(key)

    readme = _github_json(repo_slug, "/readme", opener)
    try:
        content = base64.b64decode("".join(readme.get("content", "").split()), validate=True)
        result["readme_excerpt"] = clean_readme(content.decode("utf-8-sig", "replace"))
    except (ValueError, AttributeError, TypeError):
        pass

    release = _github_json(repo_slug, "/releases/latest", opener)
    result["release_tag"] = release.get("tag_name") or ""
    if isinstance(release.get("body"), str):
        result["release_notes"] = clean_readme(release["body"], max_chars=1000)

    issues_raw = _github_list(
        repo_slug, "/issues?state=open&sort=comments&direction=desc&per_page=8", opener
    )
    top_issues = []
    for item in issues_raw:
        if not isinstance(item, dict) or "pull_request" in item:
            continue
        title = (item.get("title") or "").strip()
        if not title:
            continue
        labels = [
            lbl.get("name", "")
            for lbl in (item.get("labels") or [])
            if isinstance(lbl, dict) and lbl.get("name")
        ]
        top_issues.append(
            {
                "title": title[:140],
                "comments": int(item.get("comments") or 0),
                "labels": labels[:4],
            }
        )
        if len(top_issues) >= 5:
            break
    result["top_issues"] = top_issues

    contents = _github_list(repo_slug, "/contents", opener)
    names = [
        item.get("name", "")
        for item in contents
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    ]
    if names:
        lower = {n.lower() for n in names}
        result["repo_signals"] = {
            "has_tests": any(
                n in ("tests", "test", "__tests__", "spec", "pytest.ini", "vitest.config.ts")
                or n.startswith("test_")
                for n in lower
            ),
            "has_dockerfile": any("docker" in n for n in lower),
            "has_ci": ".github" in lower,
            "root_files": names[:15],
        }
    return result


def _quotes(db, topic):
    if not db or not topic:
        return []
    try:
        if isinstance(db, (str, os.PathLike)):
            uri = Path(db).resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as connection:
                return _quotes(connection, topic)
        cursor = db.cursor()
        cursor.row_factory = sqlite3.Row
        return [dict(row) for row in cursor.execute(
            """SELECT topic, source, author, quote, url, at FROM community_notes
               WHERE topic = ? ORDER BY at DESC, url LIMIT 3""", (topic,)
        )]
    except sqlite3.Error:
        return []


def enrich_candidate(lead, scout_db=None, fetch_live=True, opener=None) -> dict:
    links = lead.get("links") or []
    if isinstance(links, dict):
        links = links.values()
    elif isinstance(links, str):
        links = [links]
    urls = [lead.get("url"), lead.get("repo_url"), lead.get("topic"), *links]
    urls = [item.get("url") if isinstance(item, dict) else item for item in urls]
    slug = next((s for url in urls if (s := extract_github_slug(url))), None)
    url = ("https://github.com/" + slug if slug else
           next((u for u in urls if isinstance(u, str) and u.startswith(("https://", "http://"))), ""))
    project = _empty_project()
    if slug and fetch_live:
        live = fetch_github_dossier(slug, opener)
        project.update({key: live[key] for key in project})
    elif fetch_live and not slug and url.startswith("https://") and not project["readme_excerpt"]:
        try:
            from monid_osint import fetch_pages_markdown
            if urlsplit(url).hostname not in ("github.com", "www.github.com"):
                project["readme_excerpt"] = clean_readme(fetch_pages_markdown([url]).get(url))
        except Exception:
            pass  # Optional page evidence must never prevent drafting.
    if not project["description"]:
        project["description"] = lead.get("description") or ""
    name = lead.get("project_name") or (slug.split("/")[1] if slug else lead.get("title"))
    return dict(project, project_name=name or lead.get("topic") or "", repo_slug=slug,
                url=url, community_quotes=_quotes(scout_db, lead.get("topic") or url))
