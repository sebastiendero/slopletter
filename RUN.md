# Slop Letter on this Mac

Open [the French edition](http://127.0.0.1:8765/fr/), [English edition](http://127.0.0.1:8765/en/) or [editorial desk](http://127.0.0.1:8766/desk). The reader site and desk listen on loopback only. They run in this login session. To restart after logging in, run the start command from the project folder.

```sh
.venv/bin/python local.py start
.venv/bin/python local.py stop
```

On a fresh machine install Python 3.13, create a virtual environment and install requirements.txt. To run without macOS launchd, use two terminals with `.venv/bin/python website.py` and `.venv/bin/python website.py --editor`.

## Prepare an edition

1. Open the desk. Review the rolling seven days of discoveries. Open a source to verify it. Keep, pass or start a story. A kept lead remains in the seven-day view under Kept.
2. Write both versions. Use a unique lowercase slug. Publishing makes the story visible in Articles and RSS. Edits also update issues that reference the story.
3. Choose stories and enter both issue titles. Publishing creates an archive entry and updates the home page. The first three selected stories in list order are featured.
4. Sign up on the reader site. Open the local outbox in the desk to preview the confirmation. Follow the link and confirm. Only confirmed addresses can receive issues.
5. Queue an issue once. Preview each message in the desk. Use the unsubscribe link to remove a reader, their token and their mail records.

## Delivery and privacy

No external mail runs by default. Local previews link to the local reader service. The SMTP command `.venv/bin/python delivery.py --send` is for an authorized mailing after setting up a publicly reachable reader service and sender. It requires SITE_URL (public HTTPS), SMTP_HOST, SMTP_PORT (default 587), SMTP_USER, SMTP_PASSWORD and SMTP_FROM. It processes pending confirmations and queued issues. It uses STARTTLS and records accepted deliveries. If an SMTP transaction is interrupted after acceptance, check the provider before retrying.

Keep data/letter.db private. It contains subscriber emails, tokens and published content. Never expose the editor port through a tunnel or reverse proxy. It trusts local users on this Mac. The reader service currently accepts only localhost and 127.0.0.1. A public deployment needs an approved domain, a persistent volume for SQLite, trusted-host configuration, abuse controls and a verified sender. Keep the editor on a private interface.

## Verification

Run `.venv/bin/python -m unittest`. For browser checks install Playwright in the virtual environment and its Chromium build or set CHROME to a compatible Chromium executable. Run `.venv/bin/python browser_test.py`. The test uses disposable publishing data on ports 18765 and 18766, reads the local discovery database, and never sends mail.

## Repository signals

The local desk opens on Signals. All leads includes raw tips. Watchlist keeps lower-evidence projects separate. Published issues remain unchanged. Review headlines and community links before acting. A GitHub star shows attention and cannot establish usage or purchase intent.

- Trending requires at least 500 current stars and a gain of at least 50 and 1% of the current total between two observations 22–26 hours apart.
- Breakout means 100 stars within seven days of repository creation.
- Release requires 5,000 stars and a stable release published in the past seven days. Check significance in the release notes.
- Observations over 24 hours old become stale. Missing counts cannot qualify. Multiple community feeds indicate coverage, which may all originate from one author.

Each scout pass saves timestamped counts in data/scout.db. The public GitHub lookup also checks six established projects listed in signals_repo.py. Release and contributor sampling covers up to ten leading projects per pass within the API budget. Author counts reflect linked user accounts on at most 100 default-branch commits from the last week. Run `.venv/bin/python signals_repo.py` for a separate refresh. The existing pilot end date is unchanged.
