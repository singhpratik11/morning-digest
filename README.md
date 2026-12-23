# Morning Digest

A calm, Inshorts-style **swipe reader** for a daily current-affairs digest. One story
per full screen, swipe up for the next, save the ones worth keeping — with a hard
"you're done" ending instead of an infinite feed.

- **Live app:** https://morning-digest-sigma.vercel.app (public, no login)
- **Source of the app:** [`index.html`](index.html) — a single, dependency-free HTML
  file (vanilla JS/CSS, Schibsted Grotesk + Newsreader, light/dark aware).

## How it works (self-sustaining, zero cost, zero manual steps)

```
GitHub Actions cron (a few times a day)
   │  scripts/build_digest.py
   │    • pulls ~25 RSS feeds (world, India, business, tech, sport, AI)
   │    • writes data/digests.json  (stdlib only — no API key, no LLM)
   ▼
git commit + push  ──►  Vercel auto-deploys  ──►  the swipe app fetches digests.json
```

No API keys, no paid services, no daily approvals, no manual push. Everything runs on
GitHub Actions' free tier + Vercel's free tier.

## The content lanes
The News tab opens with the **top stories**, a short edition that ends with a finish card; everything
else follows for anyone who wants more.
1. **World** - BBC World, Al Jazeera, Guardian
2. **India** - The Hindu, Indian Express, NDTV, Hindustan Times
3. **Business & markets** - ET, Business Standard, Mint, BBC Business
4. **Marketing & sales** - ET BrandEquity, ET Retail, afaqs, Marketing Dive, Retail Dive; appointments, agency
   wins and awards are filtered out, launches, market entries and campaigns come first (`marketing_pick`)
5. **Startups & tech** - Inc42, Entrackr, ET Tech
6. **Sports** - ESPNcricinfo, BBC Sport, The Hindu

Top stories (`build_brief`) are every story the summary run scored 4 or 5 out of 5, most important first, so
their number changes with the news (`BRIEF_MIN` and `BRIEF_MAX` only catch odd days). Finishing them means finished:
later runs add only stories scored 5. An event covered by several outlets appears once in the whole deck
(`same_story`, `tidy_deck`). Without scores, `BRIEF_QUOTA` picks a few from each section.
Stored as `brief` on the day's edition. Case briefs, guesstimates and frameworks were removed in
December 2026; their JSON files are still in `data/` but unused. Live blogs are skipped. Indian news
feeds block browser (CORS) access, so everything is fetched server-side by the Action.

## The app: news decks and an Arcade behind a bottom tab bar
**News · AI · IPOs · Arcade · Saved.** Tap the active tab again to jump back to the first card; the top row
is just the edition date and a section picker.

## Story summaries and importance
Feeds mostly carry a one-sentence blurb, so every build also saves each story's article text to `data/pool.json`
(free; NDTV, ESPNcricinfo and Ars block it) and lists the stories without a summary in `data/todo.json`. A Claude
cloud routine with no web access writes a 45-60 word summary and a 1-5 importance score for each story on that list
(prompt: `docs/summary-prompt.txt`). `scripts/merge_summaries.py` checks them and adds them to `data/summaries.json`,
which keeps three days. The routine handles only new stories, so it can run several times a day. If it fails for
36 hours, cards fall back to the blurbs.

## Look and feel
Built from the app icon: night indigo, dawn amber, white. The sun on the cover rises as you read
the top stories. Schibsted Grotesk for headlines and controls, Newsreader for summaries, a 4px spacing
scale, 44px minimum tap targets, WCAG AA text contrast. Photos run edge to edge at one fixed position;
stories without one get a colour panel of the same size (36% picture, 64% text on every card).
`data/latest.json` holds only the newest edition and loads first; `digests.json` fills in older days. Skeletons show while either loads. Underlined terms explain themselves on tap (`TERMS` in
`index.html`). Reading progress, finished days and saves live in the
browser's localStorage, on that phone only.

## Arcade
For when the news is done. Static content, so it costs nothing to run.
- **Stories** (`data/arcade/stories.json`): twenty stories of 12-13 swipe cards; `g` is the group (biz, idea, hist) and `n: 1` marks it New. Each has a small scene
  (`ART` in `index.html`) that moves along with the story. The app remembers the card you stopped on.
- **Glossary** (`data/arcade/glossary.json`): operations, finance, marketing and sales. Each term has a clue `q`,
  meaning `m`, formula `f` and example `e`. Practice shows the clue first. A miss returns in the same round;
  a hit returns after 1, 3, 7, 16, then 35 days.

To add a story, append to `stories` (id, title, sub, tint, src, year, cards of `d` date, `h` heading, `t` text) and
give its id a drawing in `ART`. Progress is in localStorage under `md_arc`, on that phone only.

## IPOs deck
Open and upcoming mainboard IPOs, one card each: status, industry, GMP (with the implied listing
gain, unofficial), issue size, fresh issue vs OFS (with the split), price band, lot size and the
cost of one lot, bidding and listing dates. Free: Chittorgarh's mainboard list and each IPO's page,
plus ipomarket.in's GMP table (`build_ipos` in `scripts/build_digest.py`); stored as `ipos` on the
day's edition. A scrape failure just hides the tab; a GMP that
is there but cannot be read says so, instead of "Not quoted yet".

## AI deck
Also free RSS: TechCrunch AI, The Verge AI, Ars Technica AI, MIT Technology Review and
VentureBeat, routed by keyword into Labs & models / Chips & compute / China AI / Policy &
governments / Money & deals, plus India AI (ET Tech and Inc42 stories about AI). Stored as an
`ai` field on the day's edition.

## Cloud routines (paused)
Two Claude cloud routines used to write `data/news_llm.json` and `data/ai_llm.json` with web
search. They were paused on 6 Oct 2026: 2-8M tokens a run against the Pro plan, and the big
outlets now block the search crawler. The build still uses either file if one exists for today,
so they can be switched back on; otherwise everything is RSS and costs nothing.

## The pipeline
- [`scripts/feeds.py`](scripts/feeds.py) — the feed list, per-bucket caps, and `MIN_ITEMS`
  (below which a thin run keeps yesterday's edition instead of publishing).
- [`scripts/build_digest.py`](scripts/build_digest.py) — fetch, parse (RSS + Atom),
  clean, de-dupe, interleave sources, assemble the markdown, update `data/digests.json`.
- [`.github/workflows/digest.yml`](.github/workflows/digest.yml) — the cron + commit.
  Run it by hand anytime from the repo's **Actions** tab (workflow_dispatch).

Test locally: `python3 scripts/build_digest.py` (writes today's edition into `data/`).

### Data model
`data/digests.json` — an array of recent editions, newest first (cap 21):
`{ date, displayDate, markdown }`. The app parses `markdown` (title → date, two-line
tone, `## Section` buckets) into cards client-side. Saves are stored per-device in
`localStorage`.

## Adding to "Worth knowing"
Append objects to `scripts/deck_worth_knowing.json`:
`{ "title", "body", "source", "url" }`. The daily pick rotates through the whole deck,
so more entries = longer before anything repeats.

## Opening it on iPhone
Open the live URL in Safari → Share → **Add to Home Screen** for a full-screen app
icon. It shows the latest published edition and keeps on-device saves.

---
Built with Claude Code. Static site on Vercel; the only "backend" is a scheduled
GitHub Action. No server to run.
