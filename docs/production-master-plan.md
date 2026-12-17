# Slop Letter (`slopletter.com`) — Production Master Plan

> **Goal:** Turn `slopletter.com` from a working prototype into an **Aktionnaire-grade, daily 06:00 AM AI intelligence publication & agent-first MCP platform** — running on a **$0/month production stack** until revenue justifies scaling.

---

## The $0/Month Production Architecture

Before diving into each feature, the single biggest architectural constraint on Vercel is that **local disk (`/tmp`) is ephemeral**. Every production feature below relies on one clean, free-tier stack:

| Layer | Service (Free Tier) | Role |
|---|---|---|
| **Web, API & Hosted MCP** | **Vercel Hobby** (`slopletter.com`) | Serves FR/EN site, `/llms.txt`, `/api/v1/*`, `/mcp`, `/r/<id>`, `/webhooks/email`, `/healthz` |
| **DNS & SSL** | **Vercel DNS** (already active) | Hosts `slopletter.com`, `www`, plus Resend SPF/DKIM/DMARC records |
| **Persistent Database** | **Turso (libSQL/SQLite)** or **Neon Postgres** (Free) | Stores confirmed subscribers, GDPR timestamps, referrals, published issues, and sponsor click/impression metrics permanently |
| **Daily 06:00 AM Automation** | **GitHub Actions** (Public repo = unlimited free) | Runs OSINT scan, confrontation, drafting, and triggers Vercel + 06:00 AM email send |
| **Email Delivery** | **Resend Free Tier** (3,000 emails/mo) | Double opt-in, Welcome email, daily 06:00 AM broadcast from `hello@slopletter.com`, bounce webhooks |
| **Monitoring** | **BetterStack / UptimeRobot Free** + Webhook | Pings `https://slopletter.com/healthz` every 5 min + alerts if 06:00 AM cron fails |

---

## Part 1 — Global OSINT & Signal Engine

### How it works today
- `scout.py`, `osint_sources.py`, `signals_repo.py`, and `confrontation.py` scan GitHub, Hugging Face, HN, ArXiv (`cs.CL`/`cs.AI`/`cs.LG`), and YC AI startups.
- **Gaps:**
  1. On Vercel, `data/scout.db` is ignored (`.vercelignore`), so `slopletter.com/mcp` and `/api/v1/signals` currently have **no live OSINT data** (`"scout_db_ok": false`).
  2. Unauthenticated social feeds (Monid) pause easily, and we do not yet read **actual HN comment threads** or **README/release notes** for deeper evidence.
  3. No **30-day deduplication memory** (the same repo can resurface multiple days in a row without new news).

### How it SHOULD work
1. **Sync daily OSINT snapshot to Vercel ($0/mo):**
   - At 05:00 UTC (06:00 Paris), GitHub Actions runs `scheduler_daily.py --run-now` using `GITHUB_TOKEN` (5,000 req/hr) and commits a compact, public-only `public_data/osint_snapshot.json` (zero PII) to `main` — Vercel automatically redeploys `slopletter.com` in 10 seconds with fresh YC startups, breakouts, and `/mcp` data.
2. **Higher-Signal Free Sources:**
   - **HN Comment Mining (Algolia HN Item API — free, no key):** For every top HN/Launch HN story, pull the top 8 comments to capture real developer skepticism, benchmarks, and *"we switched from X to Y"* quotes.
   - **Release Notes Diffing:** Fetch the actual GitHub release body for major moves (`ollama`, `vllm`, `llama.cpp`, `transformers`, `open-webui`, `langchain`, `claude-code`, etc.) so we report *what actually changed for users*, not just `v0.14.1`.
   - **Research-to-Code Radar:** Combine ArXiv + Hugging Face Daily Papers and prioritize papers with working GitHub code or weights released within 72 hours.
3. **Deduplication & 30-Day Follow-Up:**
   - Track `covered_topics(topic, first_covered_at, stars_then)` so a project is only featured again if it hits a **new milestone** (major release, 5× growth, or a *"30 days later: did it stick?"* verdict).

---

## Part 2 — Editorial Engine (The "Aktionnaire" Voice)

### How it works today
- `draft_edition.py` produces honest, deterministic structural drafts — safe and accurate, but too dry/robotic to make readers addicted to opening at 06:00 AM.

### How it SHOULD work
1. **The Consistent 5-Minute Morning Format (Every Single Day at 06:00 AM):**
   - **1. Le Signal du Matin / Morning Signal:** One deep, opinionated lead story — *what launched, why it matters beyond the hype, what practitioners say, and a concrete 5-minute test*.
   - **2. Radar YC & Pépites / Breakouts & Startups (3–4 rapid hits):** 2 crisp lines each (what it does, why it's moving, link).
   - **3. Confrontation OSINT / Hype vs. Reality:** 1 side-by-side cross-check confronting a viral claim against real contributor activity, licenses, or competing tools.
   - **4. Par Niveau / By Level:** 1 curated pick each for **Beginner** (ready-to-use app), **Builder** (SDK/MCP/agent tool), and **Expert** (inference/training/paper).
   - **5. Partenaire / Sponsor Slot:** 1 native, clearly labeled partner card.
2. **Grounded AI Synthesis + 10-Minute Human Gate:**
   - Feed the raw README + release notes + top HN comments into a strict grounded prompt (rule: *every claim must come from fetched text; never fabricate benchmarks; write in punchy Aktionnaire style in both FR & EN*).
   - **Editorial Workflow:** Run at **05:00 AM** (or **21:00** the evening before), notify you via Telegram/Discord webhook with a draft link, and let you polish/approve in 10 minutes before the **06:00 AM** send.

---

## Part 3 — Website & Reader Experience (`slopletter.com`)

### How it works today
- Clean FR/EN reader site, articles with level tags, archives, `/agents`, `/sponsor`, `/llms.txt`, `/mcp`, `/healthz`.
- **Gaps:**
  1. `POST /<lang>/subscribe` currently writes to ephemeral `/tmp/letter.db` on Vercel (subscribers vanish on cold starts!).
  2. No live public **OSINT Radar** page or shareable **Compare** page for SEO/GEO traffic.
  3. No experience-level selector on signup, and no dynamic Open Graph preview images for X/LinkedIn sharing.

### How it SHOULD work
1. **Persistent Signup + Level Selector:**
   - Add 3 subtle level pills (`Débutant` / `Builder` / `Expert`) and optional `?ref=<code>` capture directly in the hero signup form.
   - Store subscribers in **Turso / Resend Audiences** (persistent across Vercel cold starts) + add **Cloudflare Turnstile** (free) to stop bot signups.
2. **Live `/radar` Page (Daily SEO & Bookmark Magnet):**
   - Public, filterable daily board of Breakout Repos, YC AI Startups, and OSINT Confrontations updated every morning at 06:00 AM.
3. **Shareable `/compare` Pages (GEO Long-Tail Engine):**
   - Clean comparison URLs (e.g., `/en/compare?a=ollama&b=llama-cpp`) showing stars, velocity, license, level, and OSINT verdict — built for both humans and AI search engines to cite.
4. **Dynamic Social Cards (OG Images):**
   - Serve clean SVG/PNG Open Graph cards per story/issue so every link shared on X, LinkedIn, or Reddit looks sharp and drives clicks.

---

## Part 4 — Email Delivery, Deliverability & Lifecycle

### How it works today
- `delivery.py` and `email_ops.py` have responsive table-based HTML templates, RFC 8058 one-click unsubscribe headers, and a bounce/complaint webhook at `POST /webhooks/email`.
- **Gaps:** Not yet wired to a live ESP (Resend) or automated 06:00 AM broadcast.

### How it SHOULD work
1. **DNS Auth on Vercel DNS (2 minutes):**
   - Add Resend's **SPF**, **DKIM**, and **DMARC** (`v=DMARC1; p=quarantine`) TXT records directly in Vercel DNS for `slopletter.com`.
2. **Automated Email Lifecycle (via Resend API — Free up to 3,000/mo):**
   - **Signup → Instant Confirmation Email** (`hello@slopletter.com`, FR or EN).
   - **Confirm → Instant Welcome Email** (delivers today's latest issue + the reader's personal referral link + `https://slopletter.com/mcp` setup link).
   - **06:00 AM Daily Send:** GitHub Actions calls a protected broadcast script/endpoint that sends the approved issue to all active subscribers segmented by language (`fr`/`en`), records delivery IDs, and logs stats.
   - **Live Bounce Webhook:** Point Resend webhooks to `https://slopletter.com/webhooks/email` with `EMAIL_WEBHOOK_SECRET` so hard bounces & spam complaints auto-suppress immediately.

---

## Part 5 — Agent-First Distribution (MCP & GEO Moat)

### How it works today
- `https://slopletter.com/mcp` (Streamable HTTP MCP) is live! `/llms.txt`, `/llms-full.txt`, `/sitemap.xml`, and `mcp_remote.py` (`pyproject.toml`) are built.
- **Gaps:**
  1. `slopletter.com/mcp` needs the live daily OSINT snapshot so agents get real daily breakouts & YC startups.
  2. `slopletter-mcp` is not yet published to PyPI or listed in MCP registries.

### How it SHOULD work
1. **Live Data in `https://slopletter.com/mcp`:** Every morning at 06:00 AM, agents calling `get_latest_briefing`, `get_osint_signals`, `get_yc_startups`, or `compare_projects` get today's live verified dataset.
2. **Publish & List Everywhere:**
   - Publish `slopletter-mcp` to **PyPI** (`uvx slopletter-mcp --url https://slopletter.com`).
   - Submit `https://slopletter.com/mcp` to **Smithery, Glama, PulseMCP**, and Claude/Cursor MCP directories.
   - Submit `https://slopletter.com/sitemap.xml` to **Google Search Console** & **Bing Webmaster Tools** so ChatGPT Search, Perplexity, and Google AI Overviews cite `slopletter.com`.

---

## Part 6 — Monetization & Sponsor Flywheel (Aktionnaire Model)

### How it works today
- `sponsors.py`, `sponsor_metrics.py`, `/r/<id>` click tracking, and `/sponsor` media kit are built.
- **Gaps:** Clicks/impressions on Vercel currently hit `/tmp` (ephemeral), and sponsor booking is manual.

### How it SHOULD work
1. **Persistent Sponsor Analytics:** Store `/r/<id>` clicks & impressions in Turso/Neon so every sponsor gets a verified, persistent CTR report.
2. **Self-Serve Booking on `slopletter.com/sponsor`:**
   - Clear 3-tier rate card (**Primary 06:00 AM Slot**, **Classified**, **Weekly Takeover**) + **Cal.com / Stripe Payment Link** for 2-minute booking.
3. **Built-In Outbound Prospecting:**
   - Your own OSINT engine discovers **40+ YC AI startups and breakout dev tools every week**. Export a weekly "Top 10 Newly Funded / Breakout Prospects" list in `/desk` — these are your highest-converting first sponsors.

---

## Execution Roadmap (Step-by-Step)

| Phase | Focus | Key Deliverables | Cost |
|---|---|---|---|
| **Phase A** *(Next)* | **Make `slopletter.com` 100% Live & Fresh Daily** | Bundle daily OSINT snapshot from GitHub Actions → Vercel auto-deploy, add public `/radar` + `/compare` pages, feed live signals into `https://slopletter.com/mcp` | **$0/mo** |
| **Phase B** | **Real Persistent Subscribers & Live Email** | Wire **Turso** (or **Resend Audiences**) + **Resend API** for double opt-in, Welcome email, 06:00 AM broadcast, SPF/DKIM/DMARC on Vercel DNS, and Cloudflare Turnstile | **$0/mo** |
| **Phase C** | **Aktionnaire-Grade Editorial Quality** | HN comment mining + release-notes diffing + 30-day deduplication + grounded FR/EN AI editorial synthesis with 10-min Telegram/Slack approval gate | **$0–5/mo** *(API tokens)* |
| **Phase D** | **Growth, MCP Directories & First Revenue** | Publish `slopletter-mcp` to PyPI, submit to MCP directories & Search Console, dynamic OG cards, referral rewards, and Stripe/Cal.com sponsor booking on `/sponsor` | **$0/mo** |
