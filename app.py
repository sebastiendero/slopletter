"""Vercel Flask entrypoint for slopletter.com."""

import os

os.environ.setdefault("SITE_URL", "https://slopletter.com")

from website import create  # noqa: E402

app = create(editor=False)
