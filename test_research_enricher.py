import base64
import io
import json
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch
from urllib.error import HTTPError

from research_enricher import (
    clean_readme, enrich_candidate, extract_github_slug, fetch_github_dossier,
)


SLUG = "org/tool.js"
URL = "https://github.com/" + SLUG
API = "https://api.github.com/repos/" + SLUG
REPO = dict(description="A tool", license={"spdx_id": "MIT"}, language="Python",
            homepage="https://example.org", topics=["cli"], stargazers_count=42,
            forks_count=5, open_issues_count=0)
README = {"content": base64.encodebytes("# Tool\nCafé".encode()).decode()}
RELEASE = {"tag_name": "v1", "body": "<b>Fixed</b> " + "x" * 1500}


def responses(*items):
    return Mock(side_effect=[
        item if isinstance(item, Exception) else io.BytesIO(json.dumps(item).encode())
        for item in items
    ])


class ResearchTests(unittest.TestCase):
    def test_clean_readme(self):
        raw = """# Tool
[![build](https://img.shields.io/build)](https://example.org)
<img src="logo">
<p>Works <b>locally</b> &amp; offline.</p>


- [Export](https://example.org) data
```sh
noisy command
```
More prose."""
        self.assertEqual(clean_readme(raw),
                         "# Tool\n\nWorks locally & offline.\n\n- Export data\nMore prose.")
        self.assertEqual(clean_readme(raw, 6), "# Tool")
        self.assertEqual(len(clean_readme("x" * 4000)), 3500)

    def test_slug(self):
        for suffix in ("", ".git", "/releases/tag/v1", ".git?x=3#foo", "#intro"):
            self.assertEqual(extract_github_slug(URL + suffix), SLUG)
        for url in (None, "https://github.com/org", "https://github.com.evil/org/tool",
                    "https://github.com/org/../other", "https://example.org/" + URL):
            self.assertIsNone(extract_github_slug(url))

    @patch.dict(os.environ, GITHUB_TOKEN=" test-token ")
    def test_full_dossier(self):
        issues = [
            {"title": "Crash on Apple Silicon", "comments": 14, "labels": [{"name": "bug"}]},
            {"title": "Bump deps", "comments": 20, "pull_request": {"url": "x"}},
        ]
        contents = [{"name": "tests"}, {"name": "Dockerfile"}, {"name": ".github"}, {"name": "app.py"}]
        opener = responses(REPO, README, RELEASE, issues, contents)
        result = fetch_github_dossier(SLUG, opener)
        self.assertEqual(
            result,
            dict(
                REPO,
                license="MIT",
                readme_excerpt="# Tool\nCafé",
                release_tag="v1",
                release_notes="Fixed " + "x" * 994,
                top_issues=[{"title": "Crash on Apple Silicon", "comments": 14, "labels": ["bug"]}],
                repo_signals={
                    "has_tests": True,
                    "has_dockerfile": True,
                    "has_ci": True,
                    "root_files": ["tests", "Dockerfile", ".github", "app.py"],
                },
            ),
        )
        self.assertEqual(
            [c.args[0].full_url for c in opener.call_args_list],
            [
                API,
                API + "/readme",
                API + "/releases/latest",
                API + "/issues?state=open&sort=comments&direction=desc&per_page=8",
                API + "/contents",
            ],
        )
        for call in opener.call_args_list:
            req = call.args[0]
            self.assertEqual(call.kwargs["timeout"], 10)
            self.assertEqual(req.get_header("Authorization"), "Bearer test-token")
            self.assertNotIn("Authorization", req.headers)

    def test_independent_404s(self):
        missing = HTTPError(API, 404, "missing", {}, None)
        for readme, release in ((missing, RELEASE), (README, missing), (missing, missing)):
            result = fetch_github_dossier(SLUG, responses(REPO, readme, release))
            self.assertEqual(result["license"], "MIT")
            self.assertEqual(result["release_tag"], "" if release is missing else "v1")
            self.assertEqual(result["readme_excerpt"], "" if readme is missing else "# Tool\nCafé")

    @patch.dict(os.environ, GITHUB_TOKEN="")
    def test_timeout_and_bad_content(self):
        opener = responses(TimeoutError(), {"content": "!!bad"}, RELEASE)
        result = fetch_github_dossier(SLUG, opener)
        self.assertEqual(result["license"], "")
        self.assertIsNone(result["stargazers_count"])
        self.assertEqual(result["readme_excerpt"], "")
        self.assertEqual(result["release_tag"], "v1")
        self.assertIsNone(opener.call_args.args[0].get_header("Authorization"))

    def test_candidate_with_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scout.db"
            db = sqlite3.connect(path)
            try:
                lead = {"topic": "tool", "url": "https://example.org",
                        "links": {"github": URL + "/releases/latest"}}
                self.assertEqual(enrich_candidate(lead, db, False)["community_quotes"], [])
                db.execute("""CREATE TABLE community_notes(
                    topic text, source text, author text, quote text, url text, at integer,
                    primary key(topic, url))""")
                db.executemany("INSERT INTO community_notes VALUES (?,?,?,?,?,?)", [
                    ("tool" if i < 4 else "other", "hn", "Ada", str(i), f"https://hn/{i}", i)
                    for i in range(5)])
                db.commit()
                for source in (db, path):
                    result = enrich_candidate(lead, source, opener=responses(REPO, README, RELEASE))
                    self.assertEqual(result["project_name"], "tool.js")
                    self.assertEqual(result["repo_slug"], SLUG)
                    self.assertEqual(result["url"], URL)
                    self.assertEqual(result["license"], "MIT")
                    quotes = result["community_quotes"]
                    self.assertEqual([q["quote"] for q in quotes], ["3", "2", "1"])
                    self.assertEqual(quotes[0]["author"], "Ada")
            finally:
                db.close()

    @patch("monid_osint.fetch_pages_markdown")
    def test_page_evidence(self, fetch):
        url = "https://example.org"
        fetch.return_value = {url: "<b>MIT</b> " + "x" * 4000}
        for target in ("http://example.org", "https://github.com/org"):
            enrich_candidate({"url": target})
        enrich_candidate({"url": url}, fetch_live=False)
        fetch.assert_not_called()
        result = enrich_candidate({"url": url})
        fetch.assert_called_once_with([url])
        self.assertEqual(result["readme_excerpt"], "MIT " + "x" * 3496)
        fetch.side_effect = TimeoutError()
        self.assertEqual(enrich_candidate({"url": url})["readme_excerpt"], "")

    @patch("monid_osint.fetch_pages_markdown", return_value={})
    def test_offline_and_non_github(self, fetch):
        opener = Mock()
        for key in ("url", "repo_url", "topic", "links"):
            result = enrich_candidate({key: [URL] if key == "links" else URL},
                                      fetch_live=False, opener=opener)
            self.assertEqual(result["repo_slug"], SLUG)
            self.assertEqual(result["readme_excerpt"], "")
        result = enrich_candidate({"title": "Elsewhere", "url": "https://example.org"}, opener=opener)
        self.assertEqual(result["project_name"], "Elsewhere")
        self.assertIsNone(result["repo_slug"])
        opener.assert_not_called()


if __name__ == "__main__":
    unittest.main()
