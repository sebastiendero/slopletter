"""Render the daily Slop Letter for Resend. Only --send submits emails."""

import argparse
import hashlib
import hmac
import json
import os
from pathlib import Path
from urllib.parse import quote

import email_ops
import geo
import public_snapshot

ROOT = Path(__file__).resolve().parent


def load_latest_edition(daily_json_path=None, letter_db_path=None):
    snapshot = Path(daily_json_path or ROOT / "public_data/daily_issue.json")
    if snapshot.is_file():
        try:
            edition = json.loads(snapshot.read_text(encoding="utf-8"))
            if public_snapshot._valid_issue(edition):
                # A fresh Vercel database has the seed issue (#1) and the snapshot (#2).
                edition.setdefault("issue_id", 2)
                return edition
        except ValueError:
            pass

    default_db = Path("/tmp/letter.db") if os.getenv("VERCEL") else ROOT / "data/letter.db"
    with geo.readonly(letter_db_path or default_db) as db:
        issue = db.execute("SELECT * FROM issues ORDER BY published DESC, id DESC LIMIT 1").fetchone()
        if not issue:
            raise ValueError("No published edition available")
        stories = []
        for slug in issue["slugs"].split(","):
            row = db.execute(
                "SELECT slug, project, section, url, fr, en FROM stories WHERE slug=?",
                (slug.strip(),),
            ).fetchone()
            if not row:
                raise ValueError(f"Missing story for issue {issue['id']}")
            stories.append(dict(row, fr=json.loads(row["fr"]), en=json.loads(row["en"]),
                                level=geo.classify(row["project"], row["section"], row["en"])))
        return dict(date=issue["published"], title_fr=issue["fr"], title_en=issue["en"],
                    issue_id=issue["id"], stories=stories)


def _content(edition, lang, base, sponsor):
    en = lang == "en"
    subject = edition["title_" + lang]
    issue_url = f"{base}/issues/{edition['issue_id']}"
    parts = [subject, ("Read online" if en else "Lire en ligne") + " — " + issue_url]
    if sponsor:
        label = "Partner" if en else "Partenaire"
        target = sponsor.get("click_url") or sponsor["url"]
        parts.extend([f"{label} · {sponsor['name']} — {sponsor['tagline']}",
                      sponsor["body"], f"{sponsor['cta']} — {target}"])

    stories = []
    for story in edition["stories"]:
        title, summary, body, test = story[lang]
        url = f"{base}/stories/{quote(story['slug'], safe='')}"
        stories.append(dict(story, title=title, summary=summary, body=body, test=test,
                            story_url=url))
        parts.extend([f"{title}\n{url}", summary, body,
                      ("What to test" if en else "Le test à faire") + " — " + test,
                      f"{story['project']} — {story['url']}"])
    return subject, issue_url, stories, "\n\n".join(parts)


def build_messages(edition, contacts, site_url, signing_secret, sponsor_by_lang=None):
    from resend_client import sign_token

    if not signing_secret:
        raise ValueError("EMAIL_SIGNING_SECRET not configured")
    messages = []
    content = {}
    for contact in contacts:
        email = contact["email"]
        lang = contact.get("lang") or "en"
        if lang not in geo.LANGS:
            raise ValueError("Unsupported contact language")
        base = f"{site_url.rstrip('/')}/{lang}"
        sponsor = (sponsor_by_lang or {}).get(lang)
        if lang not in content:
            content[lang] = _content(edition, lang, base, sponsor)
        subject, issue_url, stories, text = content[lang]
        token = sign_token(email, lang, contact.get("level") or "all", signing_secret,
                           action="unsubscribe", ttl_seconds=None)
        unsubscribe = f"{base}/unsubscribe/{quote(token, safe='')}"
        ref_code = hmac.new(
            signing_secret.encode("utf-8"), email.lower().encode("utf-8"), hashlib.sha256
        ).hexdigest()[:8]
        referral_url = f"{base}/?ref={ref_code}"
        label = "Unsubscribe" if lang == "en" else "Se désinscrire"
        share_label = "Share Slop Letter" if lang == "en" else "Partager Slop Letter"
        messages.append({
            "to": [email],
            "subject": "Slop Letter · " + subject,
            "html": email_ops.render_issue_html(
                lang, subject, issue_url, stories, sponsor, unsubscribe, referral_url=referral_url
            ),
            "text": f"{text}\n\n{share_label} — {referral_url}\n\n{label} — {unsubscribe}",
            "headers": email_ops.one_click_headers(unsubscribe),
        })
    return messages


def run_broadcast(dry_run=True, client=None, site_url=None, signing_secret=None, daily_json_path=None):
    if client is None:
        from resend_client import ResendClient

        client = ResendClient.from_env()
    if client is None:
        return {"status": "skipped", "reason": "RESEND_API_KEY not configured", "count": 0}

    edition = load_latest_edition(daily_json_path)
    messages = build_messages(
        edition, client.list_active_contacts(),
        site_url or geo.origin("https://slopletter.com"),
        signing_secret or os.getenv("EMAIL_SIGNING_SECRET"),
    )
    sent = 0
    if not dry_run and messages:
        client.send_batch(messages)
        sent = len(messages)
    return dict(status="dry_run" if dry_run else "sent", date=edition["date"],
                recipients=len(messages), sent=sent, dry_run=dry_run)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Render without sending (default)")
    mode.add_argument("--send", action="store_true", help="Send to all active contacts")
    print(json.dumps(run_broadcast(dry_run=not parser.parse_args().send)))
