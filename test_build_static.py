import json
import tempfile
import unittest
from pathlib import Path

import build_static


class StaticBuildTests(unittest.TestCase):
    def test_build_site_with_base_path_and_geo(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "_site"
            summary = build_static.build_site(
                out_dir=out,
                site_url="https://example.github.io/slopletter",
                base_path="/slopletter",
                auto_issue=False,
            )
            self.assertGreaterEqual(summary["stories"], 6)
            self.assertGreaterEqual(summary["issues"], 1)
            self.assertTrue((out / "index.html").is_file())
            self.assertTrue((out / ".nojekyll").is_file())
            self.assertTrue((out / "fr" / "index.html").is_file())
            self.assertTrue((out / "en" / "index.html").is_file())
            self.assertTrue((out / "en" / "agents" / "index.html").is_file())
            self.assertTrue((out / "en" / "sponsor" / "index.html").is_file())
            self.assertTrue((out / "llms.txt").is_file())
            self.assertTrue((out / "llms-full.txt").is_file())
            self.assertTrue((out / "robots.txt").is_file())
            self.assertTrue((out / "sitemap.xml").is_file())
            self.assertTrue((out / "static" / "site.css").is_file())

            # Base path rewriting applied to HTML links
            en_home = (out / "en" / "index.html").read_text(encoding="utf-8")
            self.assertIn('href="/slopletter/static/site.css?v=', en_home)
            self.assertIn('href="/slopletter/en/agents"', en_home)

            # JSON APIs exported cleanly
            latest = json.loads((out / "api" / "v1" / "latest.json").read_text(encoding="utf-8"))
            self.assertIn("issue", latest)
            self.assertIn("stories", latest)


if __name__ == "__main__":
    unittest.main()
