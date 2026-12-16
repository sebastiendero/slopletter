# Slop Letter sourcing pilot · 16 December 2026

Use [Monid](https://monid.ai/lp/free-social-api) for social discovery. The local CLI catalog listed provider `sft`, endpoints `/free/reddit/subreddit-posts` and `/free/x/search`, both at $0. X was catalog-checked only. The shared workspace allowance was 50 social calls/hour and 200/day, subject to a 300/day overall free allowance. Recheck before automation. Allow only zero-priced free endpoints, stop on quota exhaustion and never switch to paid providers automatically.

## Reproduce the sample

```sh
monid run -p sft -e /free/reddit/subreddit-posts -i '{"subreddit":"LocalLLaMA","sort":"top","postedWithin":"this-week","limit":5}' -j
```

The sample returned five posts with $0 billed. The [highest-scoring item](https://www.reddit.com/r/LocalLLaMA/comments/1yhsneb/im_doing_my_part/) concerned model storage. A lower-ranked post linked to a [model card](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash-1214) and [vendor changelog](https://api-docs.deepseek.com/updates/). Treat these as leads only. Also sample new posts to catch projects before they trend.

## Proposed daily routine

- Two collection passes, each capped at 20 calls. Start with Reddit and X. Reserve YouTube for demos. Leave headroom for other workspace users.
- Match candidates by repository, release or model version. Follow links to the original source. Record release date, availability, license, what changed and independent evidence. Cite the source and write original summaries.
- For shortlisted tools, use [last30days](https://github.com/mvanhorn/last30days-skill) on GitHub, Hacker News and Reddit to find competing tools, failure reports and prior launches. Restrict sources explicitly. The README documents keyless access for those sources. Check inference costs separately.
- Pilot success means finding a useful release before it makes the weekly top list and a credible limitation that changes the editorial verdict. Track both per source.

Only the single Reddit request ran. No scheduler, secondary skill installation or publication is active.
