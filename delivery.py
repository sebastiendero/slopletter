"""Render the queue for the local inbox or send explicitly through STARTTLS SMTP."""

import os, ssl, smtplib, time, fcntl
from email.message import EmailMessage
from html import escape
from pathlib import Path
from urllib.parse import urlsplit
from website import connect, DATABASE, stories
import email_ops
import sponsors


def render(db, mid, origin):
    m = db.execute(
        "select * from mail join readers using(email) where mail.id=? and mail.sent is null",
        (mid,),
    ).fetchone()
    if not m:
        return
    lang = m["lang"]
    en = lang == "en"
    base = origin.rstrip("/") + "/" + lang
    token = m["token"]
    chunks = []

    def add(text, url=None):
        chunks.append((text, url))

    if m["issue"]:
        if not m["active"]:
            return
        issue = db.execute("select * from issues where id=?", (m["issue"],)).fetchone()
        subject = issue[lang]
        rows = stories(db, lang)
        add(
            "Read online" if en else "Lire en ligne",
            base + "/issues/" + str(m["issue"]),
        )
        sponsor = sponsors.active_sponsor(db, m["issue"], lang)
        if sponsor:
            label = "Partner · " if en else "Partenaire · "
            add(label + sponsor["name"] + " — " + sponsor["tagline"])
            add(sponsor["body"])
            add(sponsor["cta"], origin.rstrip("/") + "/r/" + str(sponsor["id"]) + "?c=email")
        for slug in issue["slugs"].split(","):
            r = rows[slug]
            add(r["title"], base + "/stories/" + slug)
            add(r["summary"])
            add(r["body"])
            add(("What to test — " if en else "Le test à faire — ") + r["test"])
            add(r["project"], r["url"])
    else:
        subject = "Confirm your subscription" if en else "Confirmez votre inscription"
        add(
            "Every morning at 6:00 AM: the AI tools, startups, and OSINT signals worth knowing. Confirm below to join."
            if en
            else "Chaque matin à 6h00 : les outils IA, startups et signaux OSINT qui comptent. Confirmez votre adresse pour vous inscrire."
        )
        add(subject, base + "/confirm/" + token)
    remove = base + "/unsubscribe/" + token
    add("Unsubscribe" if en else "Se désinscrire", remove)
    message = EmailMessage()
    message["Subject"] = "Slop Letter · " + subject
    message["To"] = m["email"]
    for k, v in email_ops.one_click_headers(remove).items():
        message[k] = v
    message.set_content(
        "\n\n".join(text + (" " + url if url else "") for text, url in chunks)
    )
    if m["issue"]:
        issue_stories = [
            dict(rows[slug], permalink=base + "/stories/" + slug)
            for slug in issue["slugs"].split(",")
            if slug in rows
        ]
        sponsor_for_html = None
        if sponsor:
            sponsor_for_html = dict(
                sponsor,
                url=origin.rstrip("/") + "/r/" + str(sponsor["id"]) + "?c=email",
            )
        html_body = email_ops.render_issue_html(
            lang,
            subject,
            base + "/issues/" + str(m["issue"]),
            issue_stories,
            sponsor_for_html,
            remove,
        )
    else:
        html_body = email_ops.render_confirm_html(
            lang, base + "/confirm/" + token, remove
        )
    message.add_alternative(html_body, subtype="html")
    return message


def send(db, smtp, origin, sender):
    for (mid,) in db.execute(
        "select id from mail where sent is null order by id"
    ).fetchall():
        with db:
            db.execute("begin immediate")
            msg = render(db, mid, origin)
            if not msg:
                continue
            msg["From"] = sender
            smtp.send_message(msg)
            db.execute("update mail set sent=? where id=?", (int(time.time()), mid))


if __name__ == "__main__":
    import sys

    if sys.argv[1:] != ["--send"]:
        raise SystemExit("Explicit --send required")
    env = os.environ
    origin = env["SITE_URL"]
    url = urlsplit(origin)
    if url.scheme != "https" or url.hostname in ("localhost", "127.0.0.1", None):
        raise SystemExit("Public HTTPS SITE_URL required")
    with DATABASE.with_suffix(".lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with smtplib.SMTP(
            env["SMTP_HOST"], int(env.get("SMTP_PORT", "587")), timeout=25
        ) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            smtp.login(env["SMTP_USER"], env["SMTP_PASSWORD"])
            send(connect(DATABASE), smtp, origin, env["SMTP_FROM"])
