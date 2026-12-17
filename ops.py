"""Process-local subscription limits, database health and failure alerts."""
import json
import os
import sqlite3
import time
import urllib.request
from collections import Counter, deque
from datetime import datetime, timezone
from threading import Lock

from geo import DATA, readonly


class RateLimiter:
    def __init__(self, max_requests=5, window_seconds=300):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._lock = Lock()
        self._events = deque()
        self._counts = Counter()

    def allow(self, key, now=None) -> bool:
        with self._lock:
            now = time.monotonic() if now is None else now
            # One chronological queue expires even keys that never return.
            while self._events and self._events[0][0] <= now - self.window_seconds:
                _, expired = self._events.popleft()
                self._counts[expired] -= 1
                if not self._counts[expired]:
                    del self._counts[expired]
            if self._counts[key] >= self.max_requests:
                return False
            self._events.append((now, key))
            self._counts[key] += 1
            return True


def register_ops(app, letter_db_getter, scout_db_path=None):
    @app.get("/healthz")
    def healthz():
        try:
            db = letter_db_getter()
            stories, issues, readers = db.execute("""
                SELECT (SELECT count(*) FROM stories),
                       (SELECT count(*) FROM issues),
                       (SELECT count(*) FROM readers WHERE active = 1)
            """).fetchone()
        except (sqlite3.Error, OSError):
            app.logger.exception("Letter database health check failed")
            return dict(status="error", error="Letter database unavailable"), 503

        try:
            with readonly(scout_db_path or DATA / "scout.db") as scout:
                scout.execute("SELECT count(*) FROM sqlite_master").fetchone()
            scout_ok = True
        except (sqlite3.Error, OSError):
            scout_ok = False
        return dict(status="ok", stories=stories, issues=issues, active_readers=readers,
                    scout_db_ok=scout_ok, timestamp=datetime.now(timezone.utc).isoformat())


def _post(url, payload):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as response:
        return 200 <= response.status < 300


def send_alert(title, details, webhook_url=None, poster=None):
    """An injected poster(url, payload) may raise or return False on failure."""
    url = webhook_url or os.getenv("ALERT_WEBHOOK_URL")
    if not url:
        return False
    message = f"{title}\n{details}"[:2000]
    try:
        return (poster or _post)(url, {"text": message, "content": message}) is not False
    except Exception:
        # A failed alert must never mask the original failure.
        return False
