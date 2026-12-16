# Slop Letter

[Open the running site](http://127.0.0.1:8765/) or see [website operations](RUN.md).

## Discovery pilot

Read [the latest private shortlist](reports/latest.md). Each UTC-stamped report includes per-pass feed health and a selection from the rolling seven-day pool. Source descriptions are untrusted claims. Verify licenses, release dates and results before quoting or recommending anything. No email, website or public post is generated.

## Run locally

Use Python 3.11+ with SQLite 3.30+, Git, and an authenticated Monid CLI on PATH. The current Mac already has the [Last30days](https://github.com/mvanhorn/last30days-skill) checkout in the ignored .vendor directory. On a new machine, restore it with the first two commands.

```sh
git clone https://github.com/mvanhorn/last30days-skill.git .vendor/last30days
git -C .vendor/last30days checkout --detach 736e2ea715d52645f14542f448980166d49d5a05
python3 -m unittest
python3 scout.py
```

The collector reads GitHub repository creation dates for llm and ai-agents topics, trending Hugging Face model uploads, Show HN, cs.CL papers, r/LocalLLaMA, r/ClaudeCode and indexed X posts. X uses Google indexing and may lag. Only Monid's two allowlisted free endpoints are used. Every request checks the live price, reserves a call locally and verifies billing afterward. A failed social call pauses the remaining social requests in that pass. There is no paid fallback. The local cap is 20 per rolling hour and 40 per rolling day, independent of other workspace users.

SQLite in data/scout.db retains public excerpts, URLs and first-seen dates across runs. Repeated links collapse by canonical URL. Explicit repository or model links group discussions together. Same names with different owners stay separate. Short links and text-only mentions can escape grouping. The heuristic favors multiple sources, recency, direct project links and release cues. It cannot verify claims or assess usefulness by itself.

Last30days follows one model per UTC day with a dedicated home directory, no inherited keys or browser cookies and a public Reddit, HN and GitHub source list. Available results depend on upstream access. The first day's topic was seeded from a Reddit discovery. Future runs choose the highest-ranked eligible model. The context file is cached in data. Nothing runs code from collected leads.

## Four-day macOS pilot

The temporary launchd job uses 08:00 and 18:00 local time on December 17–20, 2026. A date guard prevents collection afterward. It lasts for the current login session. Power-off, logout or reboot can interrupt it. Check data/pilot.log and data/pilot.err. To inspect or stop the job, respectively, use

```sh
launchctl print "gui/$(id -u)/local.slopletter.discovery"
launchctl bootout "gui/$(id -u)/local.slopletter.discovery"
```

To resume the same dates after login, use the existing plist with the last command below. To start another four-day window after stopping the job, regenerate the plist first.

```sh
python3 pilot.py
launchctl bootstrap "gui/$(id -u)" "$PWD/data/pilot.plist"
```

At the end, compare first-seen times, repeated links, missed launches, source outages and the number of leads that warranted a real test. A lead count alone cannot show whether we beat a weekly digest.
