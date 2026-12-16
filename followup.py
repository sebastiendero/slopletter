"""One public-source check per UTC day on a model identifier."""

import json
import re
import subprocess
import sys
from pathlib import Path

REVISION = "736e2ea715d52645f14542f448980166d49d5a05"


def topic_name(name):
    if re.fullmatch(r"[\w.-]+/[A-Za-z0-9][A-Za-z0-9_.-]{1,95}", name):
        return name.split("/")[1].replace("-", " ").replace("_", " ")
    return ""


def research(data, day, picks):
    path = data / f"context-{day}.json"
    if path.exists():
        return json.loads(path.read_text())
    topics = [topic_name(g["title"]) for g in picks if "huggingface" in g["links"]]
    topic = next((x for x in topics if x), None)
    if not topic:
        return {}
    repo = data.parent / ".vendor/last30days"
    rev = subprocess.check_output(
        ["git", "-C", repo, "rev-parse", "HEAD"], text=True
    ).strip()
    if rev != REVISION:
        raise RuntimeError("unreviewed revision")
    home = data / "home"
    home.mkdir(exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with (data / "research.log").open("w") as log:
        subprocess.run(
            [
                sys.executable,
                repo / "skills/last30days/scripts/last30days.py",
                topic,
                "--quick",
                "--no-browser-cookies",
                "--web-backend",
                "none",
                "--search",
                "reddit,hn,github",
                "--save-dir",
                data / "research",
                "--emit",
                "json",
                "--output",
                tmp,
            ],
            env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
            cwd=home,
            timeout=180,
            stdout=log,
            stderr=log,
            check=True,
        )
    result = json.loads(tmp.read_text())
    tmp.replace(path)
    return result
