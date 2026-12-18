"""Slop Letter HTML mail and recipient suppression. The caller owns the transaction."""

import hmac
import re
import time
from html import escape
from urllib.parse import quote, urlsplit


def setup(db):
    db.execute("""create table if not exists email_bounces(
        email text primary key, reason text not null,
        event_type text not null, at integer not null)""")


def one_click_headers(unsubscribe_url):
    if any(c in unsubscribe_url for c in "\r\n<>"):
        raise ValueError("Invalid unsubscribe URL")
    return {
        "List-Unsubscribe": f"<{unsubscribe_url}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    }


def _link(url, label):
    if not url or not url.lower().startswith(("https://", "http://")):
        return escape(label)
    return (f'<a href="{escape(url)}" style="color:#1749cf;text-decoration:underline">'
            f'{escape(label)}</a>')


def _paragraphs(text):
    chunks = []
    for block in (text or "").split("\n\n"):
        lines = [ln.strip() for ln in block.splitlines() if ln.strip()]
        if not lines:
            continue
        if len(lines) == 1 and re.match(r"^#{2,3}\s+", lines[0]):
            heading = re.sub(r"^#{2,3}\s+", "", lines[0])
            chunks.append(f'<h3 style="font:bold 18px/24px Georgia,serif;margin:18px 0 8px">{escape(heading)}</h3>')
        elif all(re.match(r"^[-*•]\s+", ln) for ln in lines):
            items = "".join(
                f'<li style="margin:0 0 6px">{escape(re.sub(r"^[-*•]\\s+", "", ln))}</li>'
                for ln in lines
            )
            chunks.append(f'<ul style="margin:0 0 14px;padding-left:20px">{items}</ul>')
        else:
            chunks.append(f'<p style="margin:0 0 14px">{escape(" ".join(lines))}</p>')
    return "".join(chunks)


_TABLE = 'role="presentation" width="100%" border="0" cellspacing="0" cellpadding="0"'
_FONT = 'font:16px/25px Arial,sans-serif;color:#092c3c'


def _panel(content, color):
    return f"""<table {_TABLE}><tr><td bgcolor="{color}"
        style="{_FONT};padding:16px">{content}</td></tr></table>"""


def _message(lang, title, content, unsubscribe_url):
    remove = _link(unsubscribe_url, "Unsubscribe" if lang == "en" else "Se désinscrire")
    return f"""<!doctype html>
<html lang="{escape(lang)}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title></head>
<body style="margin:0;padding:0;background:#ffffff">
<table {_TABLE}><tr><td align="center">
<!--[if mso]><table role="presentation" width="600"><tr><td><![endif]-->
<table {_TABLE} style="max-width:600px">
<tr><td style="{_FONT};padding:28px 20px 16px;border-bottom:3px solid #092c3c">
<strong>Slop Letter · 06:00</strong></td></tr>
<tr><td style="{_FONT};padding:22px 20px;overflow-wrap:anywhere">
<h1 style="font:bold 30px/36px Georgia,serif;margin:0 0 16px">{escape(title)}</h1>
{content}</td></tr>
<tr><td style="border-top:1px solid #d4dad9;font:14px/22px Arial,sans-serif;padding:20px">
Slop Letter &nbsp;·&nbsp; {remove}</td></tr></table>
<!--[if mso]></td></tr></table><![endif]-->
</td></tr></table></body></html>"""


def render_issue_html(lang, subject, issue_url, stories, sponsor, unsubscribe_url,
                      referral_url=None):
    en = lang == "en"
    url = urlsplit(issue_url)
    origin = f"{url.scheme}://{url.netloc}"
    online = _link(issue_url, "Read online" if en else "Lire en ligne")
    parts = [f'<p style="margin:0 0 22px">{online}</p>']
    if sponsor:
        label = "Partner" if en else "Partenaire"
        target = sponsor.get("click_url") or sponsor["url"]
        card = f"""<strong>{label} · {escape(sponsor['name'])}</strong><br>
            {escape(sponsor['tagline'])}
            {_paragraphs(sponsor['body'])}
            {_link(target, sponsor['cta'])}"""
        parts.append(_panel(card, "#f6f1e4"))

    test_label = "What to test" if en else "Le test à faire"
    for story in stories:
        target = story.get("story_url") or (
            f"{origin}/{quote(lang, safe='')}/stories/{quote(story['slug'], safe='')}"
        )
        level = story.get("level_label") or story.get("level")
        badge = " · ".join(filter(None, (story.get("category"), level)))
        callout = f"<strong>{test_label}</strong><br>{escape(story['test'])}"
        parts.append(f"""
            <p style="border-top:1px solid #d4dad9;padding-top:22px;margin:26px 0 8px">
            <span style="font:bold 13px/20px Arial,sans-serif;background:#f6f1e4;padding:4px 8px">{escape(badge)}</span></p>
            <h2 style="font:bold 24px/30px Georgia,serif;margin:10px 0">{_link(target, story['title'])}</h2>
            <p style="margin:0 0 14px"><strong>{escape(story['summary'])}</strong></p>
            {_paragraphs(story['body'])}
            {_panel(callout, '#edf3ff')}
            <p style="margin:14px 0">{_link(story['url'], story['project'])} &rarr;</p>""")
    if referral_url:
        share = "Share Slop Letter with a friend" if en else "Partager Slop Letter avec un proche"
        parts.append(f'<p style="margin:26px 0 0">{_link(referral_url, share)}</p>')
    return _message(lang, subject, "".join(parts), unsubscribe_url)


def render_confirm_html(lang, confirm_url, unsubscribe_url):
    if lang == "en":
        title = "Confirm your subscription"
        intro = "Get AI tools, startups and OSINT news every morning at 6. Confirm your email to join."
        action = "Confirm my email"
        note = "If you didn’t sign up, you can ignore this email."
    else:
        title = "Confirmez votre inscription"
        intro = "Chaque matin à 6 h, retrouvez les outils IA, les startups et les actualités OSINT. Confirmez votre adresse pour recevoir la lettre."
        action = "Confirmer mon adresse"
        note = "Si vous n’avez pas demandé cette inscription, ignorez ce message."
    content = _paragraphs(intro) + _panel(_link(confirm_url, action), "#edf3ff")
    return _message(lang, title, content + f"<p>{note}</p>", unsubscribe_url)


def render_welcome_html(lang, latest_url, agents_url, unsubscribe_url):
    if lang == "en":
        title = "Welcome to Slop Letter"
        intro = "Your subscription is confirmed. Look for Slop Letter in your inbox every morning at 6."
        latest, agents = "Read the latest issue", "Explore the guide for AI agents"
    else:
        title = "Bienvenue dans Slop Letter"
        intro = "Votre inscription est confirmée. Rendez-vous chaque matin à 6 h dans votre boîte mail."
        latest, agents = "Lire la dernière édition", "Découvrir le guide des agents IA"
    content = _paragraphs(intro) + _panel(_link(latest_url, latest), "#edf3ff")
    return _message(lang, title, content + f"<p>{_link(agents_url, agents)}</p>", unsubscribe_url)


def _event(payload):
    """Normalize provider names and retain the bounce classification when supplied."""
    if not isinstance(payload, dict):
        return None
    if "RecordType" in payload:
        if not isinstance(payload["RecordType"], str):
            return None
        kind = {"Bounce": "bounce", "SpamComplaint": "complaint"}.get(payload["RecordType"])
        return (kind, payload.get("Email"), payload.get("Type"),
                payload.get("Description") or payload.get("Details"))
    if "event" in payload:
        return (payload["event"], payload.get("email"), payload.get("bounce_type", payload.get("type")),
                payload.get("reason"))
    if not isinstance(payload.get("type"), str):
        return None
    kind = {"email.bounced": "bounce", "email.complained": "complaint"}.get(payload.get("type"))
    data = payload.get("data")
    if not kind or not isinstance(data, dict):
        return None
    bounce = data.get("bounce", {})
    if not isinstance(bounce, dict):
        return None
    recipient = data.get("to")
    if isinstance(recipient, list):
        # A multi-recipient envelope alone cannot identify the failed address.
        recipient = recipient[0] if len(recipient) == 1 else None
    return kind, recipient, bounce.get("type"), bounce.get("message") or data.get("reason")


def process_bounce_webhook(db, payload, expected_secret=None, provided_secret=None):
    if expected_secret is not None:
        if isinstance(expected_secret, str):
            expected_secret = expected_secret.encode()
        if isinstance(provided_secret, str):
            provided_secret = provided_secret.encode()
        if not isinstance(provided_secret, bytes) or not hmac.compare_digest(
            expected_secret, provided_secret
        ):
            raise PermissionError("Invalid webhook secret")

    event = _event(payload)
    if not event:
        return {"handled": False}
    kind, email, classification, reason = event
    if kind not in ("bounce", "complaint") or not isinstance(email, str):
        return {"handled": False}
    if kind == "bounce" and classification and str(classification).lower() not in (
        "hard", "hardbounce", "hard_bounce", "permanent",
    ):
        return {"handled": False}
    email = email.strip().lower()
    if len(email) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return {"handled": False}
    db.execute(
        """insert into email_bounces(email,reason,event_type,at) values (?,?,?,?)
           on conflict(email) do update set
           reason=excluded.reason,event_type=excluded.event_type,at=excluded.at""",
        (email, str(reason or classification or kind), kind, int(time.time())),
    )
    db.execute("delete from readers where email=?", (email,))
    return {"handled": True, "email": email, "event_type": kind}
