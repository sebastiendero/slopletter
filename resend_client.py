"""Signed newsletter links and a small synchronous Resend client."""

import base64
import hashlib
import hmac
import json
import math
import os
import time
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from subscribers import LEVELS

DEFAULT_FROM = "Slop Letter <hello@slopletter.com>"


def _encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _signature(payload, secret):
    if not secret:
        raise ValueError("A signing secret is required")
    key = secret.encode() if isinstance(secret, str) else secret
    return _encode(hmac.new(key, payload.encode("ascii"), hashlib.sha256).digest())


def sign_token(email, lang, level, secret, action="confirm", ttl_seconds=172800, now=None):
    """Sign the encoded payload. Link contents are readable by the recipient."""
    now = int(time.time()) if now is None else now
    expiry = 0 if ttl_seconds is None else now + ttl_seconds
    claims = {"e": email, "l": lang, "v": level, "a": action, "x": expiry}
    payload = _encode(json.dumps(claims, separators=(",", ":")).encode())
    return payload + "." + _signature(payload, secret)


def verify_token(token, secret, expected_action=None, now=None):
    if not isinstance(token, str) or not secret:
        return None
    try:
        payload, signature = token.split(".")
        if not hmac.compare_digest(_signature(payload, secret), signature):
            return None
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        expiry = claims["x"]
        if type(expiry) not in (int, float) or expiry < 0 or not math.isfinite(expiry):
            return None
        now = int(time.time()) if now is None else now
        if expiry > 0 and now > expiry:
            return None
        if expected_action is not None and claims["a"] != expected_action:
            return None
        if not all(isinstance(claims[k], str) for k in ("e", "l", "v", "a")):
            return None
        return {"email": claims["e"], "lang": claims["l"],
                "level": claims["v"], "action": claims["a"]}
    except (ValueError, KeyError, TypeError):
        return None


class ResendClient:
    def __init__(self, api_key, from_email=DEFAULT_FROM, audience_id=None, opener=None):
        self.api_key = api_key
        self.from_email = from_email
        self.audience_id = audience_id
        self.opener = opener or urlopen

    @classmethod
    def from_env(cls):
        key = os.getenv("RESEND_API_KEY", "").strip()
        if not key:
            return None
        sender = (
            os.getenv("RESEND_FROM_EMAIL")
            or os.getenv("RESEND_FROM")
            or DEFAULT_FROM
        )
        return cls(key, sender, os.getenv("RESEND_AUDIENCE_ID"))

    def _request(self, method, path, body=None):
        request = Request(
            "https://api.resend.com" + path,
            method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={
                "Authorization": "Bearer " + self.api_key,
                "Content-Type": "application/json",
                "User-Agent": "SlopLetter/1.0",
            },
        )
        with self.opener(request, timeout=10) as response:
            return json.load(response)

    def send_email(self, to, subject, html, text, headers=None):
        message = {"from": self.from_email, "to": [to] if isinstance(to, str) else to,
                   "subject": subject, "html": html, "text": text}
        if headers:
            message["headers"] = headers
        return self._request("POST", "/emails", message)

    def send_batch(self, messages):
        """Return one API response per chunk, in submission order."""
        responses = []
        batch = []
        for message in messages:
            batch.append({"from": self.from_email, **message})
            if len(batch) == 100:
                responses.append(self._request("POST", "/emails/batch", batch))
                batch = []
        if batch:
            responses.append(self._request("POST", "/emails/batch", batch))
        return responses

    def _contacts_path(self):
        if not self.audience_id:
            raise ValueError("RESEND_AUDIENCE_ID is required for contacts")
        return f"/audiences/{quote(self.audience_id, safe='')}/contacts"

    def upsert_contact(self, email, lang="en", level="all", unsubscribed=False):
        return self._request("POST", self._contacts_path(), {
            "email": email, "first_name": lang, "last_name": level,
            "unsubscribed": bool(unsubscribed),
        })

    def unsubscribe_contact(self, email):
        # Only change the suppression flag, preserving language and level.
        path = self._contacts_path() + "/" + quote(email, safe="")
        return self._request("PATCH", path, {"unsubscribed": True})

    def list_active_contacts(self):
        path = self._contacts_path()
        result = []
        url = path
        while True:
            page = self._request("GET", url)
            for contact in page["data"]:
                if contact.get("unsubscribed"):
                    continue
                lang = (contact.get("first_name") or "").strip().lower()
                level = (contact.get("last_name") or "").strip().lower()
                result.append({
                    "email": contact["email"].strip().lower(),
                    "lang": lang if lang in ("fr", "en") else "en",
                    "level": level if level in LEVELS else "all",
                })
            if not page.get("has_more"):
                return result
            url = path + "?" + urlencode({"after": page["data"][-1]["id"]})
