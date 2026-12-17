"""Vercel Python WSGI entry point for slopletter.com."""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("SITE_URL", "https://slopletter.com")

from website import create  # noqa: E402

app = create(editor=False)
