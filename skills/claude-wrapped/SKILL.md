---
name: claude-wrapped
description: Make a Wrapped-style animated year-in-review of someone's Claude usage (Claude Code logs plus a claude.ai data export) as a single offline HTML page. Use when asked for a Claude wrapped, year in review, usage recap or stats story.
---

# Claude Wrapped

Builds a tap-through, story-style recap ("Your year with Claude") from the person's own
logs: days, hours, prompts, a month-by-month timeline, themes, kinds of work,
skills, manners and a politeness scoreboard, a swear jar, push-back, communication style,
nemesis, Claude's catchphrases, setup, API-equivalent cost, how they changed over the year,
awards, a roast, an anthem, a film and a personality.

The person running the skill is the person the recap is about. Follow the steps in order:
ask before reading anything, offer the Claude app export, then build the page from their
own logs.

## Privacy rules (non-negotiable)

1. **Read in place.** Never copy logs into another database, never install anything, never
   use the network. The scripts are Python standard library only, and the only program they
   call is read-only local `git` (`config`, `log`). Run them with `python3 -I`.
2. **No prompt text in outputs.** `stats.json` and the HTML contain counts, dates and names
   (projects, chat titles, skills). They never contain prompts. The one exception is the
   awards card: short paraphrases Claude writes, with no project, product, ticket or people
   names, listed to the person in the hand-over message so they can have any taken out
   before they share the page, and never in the share-safe page. People who view the page
   can't change anything: it's a static file.
3. **The prompt sample is temporary.** `collect.py` writes a small sample of prompt excerpts
   so you can work out themes, awards and personality. Read it, write `insights.json`, then
   delete it. Never quote a prompt in insights.
4. **Ask first** (Step 1). Read nothing until the person says yes.
5. **Never post, upload or share** the page. That's the person's call.

## Step 1: ask permission to read the Claude Code logs

Before running anything, tell the person in a few short lines, then ask whether that's OK:
- You'll read their Claude Code logs in place (`~/.claude/projects` and the prompt
  history in `~/.claude/history.jsonl`, plus `$CLAUDE_CONFIG_DIR` if set) and their
  Claude settings folder.
- Nothing leaves their machine: no uploads, no network, nothing installed.
- To write the themes, awards and personality, you'll read a sample of about 400 short
  prompt excerpts, then delete it. No prompt text goes on the page.
- The result is one HTML file they can open in a browser.

Proceed only on a yes. If they say yes but don't want the prompt sample read, run collect
with `--no-sample` and skip Step 4 (the page then shows measured cards only).

If they have no Claude Code logs (collect reports "No Claude Code logs found"), say so and
carry on with the app export alone.

## Step 2: ask whether to include Claude app chats

Chats from the Claude app (claude.ai, desktop, mobile) aren't stored on their machine.
Ask whether they want those included too. It's optional: the recap works with Claude Code
alone.

**If no:** go to Step 3 without `--export`.

**If yes:** first check whether they already have an export:

```bash
python3 -I <skill-dir>/scripts/collect.py --scan-downloads
```

This lists export zips and `member-manifest-*.json` files in ~/Downloads and ~/Desktop.
If one looks recent, confirm with them that it's the right one and skip ahead. Otherwise
tell them how to export:
- On claude.ai in a web browser, or in the desktop app: Settings → Privacy → Export data.
  The mobile apps can't do this.
- Claude emails a download link. It can take a while to arrive, and it expires after 24
  hours.
- On a Team or Enterprise plan, an owner has to allow members to export their own data.

Then ask them for what they downloaded: the path to the file, or just "done" once it's in
~/Downloads. Offer to build the Claude Code part now while they wait; re-running with the
export later takes seconds.

When they reply:
- **They paste the emailed link (a URL):** don't open it, with a script, curl or anything
  else. It needs their claude.ai login, a link may stop working after one use, and the
  skill doesn't use the network. Ask them to open it in their browser and tell you when
  the download has finished.
- **A zip** (holds `conversations.json`): pass it with `--export`.
- **A small `member-manifest-*.json` file** (split exports, common on Team and Enterprise
  plans): it isn't the data, only a list of download links. Show them which to download:

  ```bash
  python3 -I <skill-dir>/scripts/collect.py --manifest <path-to-manifest.json>
  ```

  It marks each file needed (conversations), optional (projects, memories: setup card
  only) or not needed, says when the links expire, and shows which are already
  downloaded. Give them the needed and optional links to open in their browser, wait for
  them to say the downloads are done, then run it again to get the paths. Pass every
  downloaded zip with its own `--export`; they're merged into one export.

**Running in a chat with no local filesystem:** ask them to upload the export zip, and
optionally a zip of their `~/.claude/projects` folder. Unzip the projects folder into an
empty directory, then pass its parent with `--claude-dir`.

## Step 3: collect

```bash
python3 -I <skill-dir>/scripts/collect.py --out <work-dir> --year <YYYY> \
  --tz <IANA zone, e.g. Europe/London> [--export <zip> ...] [--claude-dir <dir>]
```

- `<work-dir>` defaults to `~/claude-wrapped-<YYYY>` (create it). Tell the person where it
  is when you hand over.
- `--export` can be repeated. Split zips (conversations, projects, memories) are merged,
  and items repeated across zips are counted once.

- Default year is the current year. Default timezone is the system's. Pass `--tz` when the
  system timezone is likely wrong (cloud sandboxes run in UTC).
- `--chat-model` sets which model app chats are priced at (default in `assets/pricing.json`).
- It prints the sample path and any coverage notes. Relay the notes later.

## Minimum data (don't make things up)

`collect.py` sets `stats.data_tier`:
- **none**: no prompts found. The page shows a short "well, this is awkward" card. Check
  whether a source is simply missing (no export given, wrong folder) before rendering, and
  tell the user.
- **light**: fewer than 30 prompts or fewer than 3 active days. Basic counts only (days,
  hours, prompts, peak hour if there are at least 10 prompts) plus a teasing "wait, is that
  it?" card. No sample is written. **Skip Step 4 entirely.** `render.py` ignores insights at
  this tier anyway.
- **medium**: 30–149 prompts. All cards that have enough data. Keep insights modest: at
  most 3 themes and no evolution story.
- **full**: 150+ prompts. Everything.

Individual cards also have their own minimums (for example, the nemesis needs a project or
chat with at least 8 prompts and 3 frustrated ones). A card with too little data is
dropped, never padded.

## Step 4: write insights.json (skip if they declined the prompt sample, or the tier is none/light)

Read `<work-dir>/stats.json` and the sample. Write `<work-dir>/insights.json`:

```json
{
  "headline_theme": "Data pipelines",
  "themes": [{"name": "Data pipelines & BigQuery", "share": 0.31, "emoji": "🛢️"}],
  "work_kinds": [{"name": "Debugging", "share": 0.28, "emoji": "🐛"}],
  "fun_facts": [{"kicker": "Most asked question", "big": "Why?", "caption": "…"}],
  "personality": {"name": "The Midnight Sceptic", "tagline": "…", "description": "…",
                  "traits": ["Night owl", "Pushes back", "Pipeline nerd"]},
  "evolution": {"then": {"name": "The Yes-Machine", "line": "…"},
                "now": {"name": "The Cross-Examiner", "line": "…"},
                "summary": "…", "theme_shift": "…"},
  "nemesis": {"name": "The BigQuery merge", "caption": "…"},
  "work_vibe": {"name": "The Strategist", "line": "…",
                "mix": [{"name": "Strategist", "share": 0.4}, {"name": "Maker", "share": 0.3}]},
  "awards": [{"award": "Weirdest question", "winner": "Can a spreadsheet be haunted?",
              "caption": "Asking the real questions."}],
  "roast": ["Said 'quick question' 40 times. None of them were quick."],
  "captions": {"streak": "Eleven days straight. Your plants have filed a missing persons report."}
}
```

**Tone for everything you write:** funny, a little sarcastic, gently ribbing, always in good
humour, like a mate who's proud of you but won't let you off lightly. Tease habits (3am
prompts, a hundred "why?"s, more swears than pleases). Also celebrate real wins and the
unglamorous coordination work: things shipped, docs and updates written for other people,
skills and instructions shared with a team. Never mock anything sensitive (health, money
worries, personal struggles, other people), and never punch down. Keep each line short
enough to read in two seconds. Aim for roughly 70% recognisable truth, 20% absurd
exaggeration and 10% genuine celebration: the person should feel accurately seen,
lightly roasted and oddly proud.

**Audience:** `stats.audience` is `dev` when there are real Claude Code logs, otherwise
`general`. For `general`, avoid developer jargon (tokens, repos, commits, debugging) and lean
on writing, planning, research and life-admin examples. The page switches its own wording
automatically from the same field.

Guidance:
- **themes** (3–5): what the prompts were *about*. Use `chat_titles`, `session_openers` and
  `prompts`. Shares are your estimate and should roughly sum to 1 or less. Keep names
  topic-level ("Home & garden", not a specific person or medical detail). The page may be
  shared, so leave sensitive specifics out (health, money amounts, other people's names).
- **work_kinds** (4–6): the *type* of task, e.g. debugging, building, design and planning,
  research, writing, learning, data analysis, life admin, brainstorming.
- **fun_facts** (up to 2; the page shows no more): every number must come straight from `stats.json`. `big` stays short.
  Don't repeat numbers that already have their own card: days, hours, prompts, cost,
  Claude's catchphrases, manners and swears, push-back, communication style, top skills
  and commands.
- **personality**: an original 2–4 word name ("The Midnight Sceptic"), a tagline under 90
  characters, and a description of 2–3 sentences that cites real stats (peak hour,
  push-back vs rubber stamps, tool style, themes). Be playful, never mean.
- **evolution**: only if `stats.evolution.early` exists. Base `then` and `now` on the
  `early_era` and `late_era` prompt samples *and* the metric shifts in
  `stats.evolution`. The direction you describe must match the numbers. If
  `stats.evolution.basis` is "all sources", don't attribute a change to the person when
  it's really a new source appearing (for example, Claude Code only in the late period).
  Leave `evolution` out if the data doesn't support a story.
- **nemesis**: the thing that caused the most grief. Start from `stats.nemesis_candidates[0]`
  (the project or chat with the most corrections and swears), then use the
  `frustrated_prompts` sample to name what the trouble actually was. Keep it to a short,
  topic-level name ("The BigQuery merge", "Flaky auth tests"). Don't put project names, chat
  titles or skill names in the caption. Leave it out if there are no candidates.
- **work_vibe**: how the person works *with Claude*, picked from Maker (hands-on building
  and fixing), Strategist (plans, trade-offs, roadmaps, decisions), Connector (emails,
  updates, decks, stakeholder comms), Team Lead (people, hiring, feedback, team process),
  Orchestrator (delegates to subagents and agents), Researcher, or a fitting original label.
  Base it on `stats.work_signals` (rates, "we" vs "I" share, delegation) and the prompt
  sample. `mix` holds 2–4 archetypes whose shares sum to about 1. `line` is one playful
  sentence that cites a real signal. It describes how they used Claude, not their job or
  seniority, so don't claim they *are* a leader or a solo worker.
- **communication_style**: `{"name": "…", "line": "…"}`. How they write to Claude, from
  `stats.communication_style` (median words, share of short replies, questions, lists,
  lowercase starts, pastes, favourite short reply) and the prompt sample. An original
  2–4 word name ("The Bullet-Point Bandit") and one playful line citing a real number.
  The card's chips show the measured numbers.
- **awards** (optional, up to 3, `[{"award": "…", "winner": "…", "caption": "…"}]`): you
  invent the award categories and pick the winners from the prompt sample. Good ones:
  weirdest question, most passive-aggressive correction, most chaotic request, most
  baffled question, scope-creep speedrun (a small ask that became a platform), most
  over-engineered solution, best accidental comedy, late-night decision of the year,
  most wholesome request, biggest genuine win, context-dump champion (the sample's
  `longest_prompts`: say what was pasted in, generically, and cite the word count). Each `winner` is a generic paraphrase under 110 characters: no
  project, product, company, ticket or people names, no identifying numbers, nothing
  sensitive (health, money, personal struggles, other people). Prefer lines that are funny
  on their own. `caption` is one teasing line. Don't ask the user to choose: pick what you
  think is funniest, then list every award in your hand-over message so the person can have any
  taken out before sharing. Leave an award out if nothing is both funny and safe. (`weirdest_question` from
  older insights files still renders as a single award.)
- **roast** (optional, up to 3 strings under 110 characters): one-liners built from real
  numbers in `stats.json`, teasing but never mean, same no-names rules. Pick them
  yourself and list them in your hand-over message, same as awards.
- **anthems** (optional): a shortlist of 4–6 `{"title", "artist", "why"}`, real songs
  whose titles fit their year in a funny or unhinged way ("Under Pressure" for someone
  with 900 prompts in one month, "Can't Stop" for a 20-hour session). The page picks one
  at random per person, so people with similar habits don't all get the same song: make
  every candidate one you'd be happy to see win, and spread them across decades and
  genres rather than the first obvious pick. Only songs you're certain exist, with the
  right artist; title and artist only, never lyrics. `why` (under 90 characters) is the
  joke, citing a real number. Leave out any candidate that isn't properly funny, and the
  whole field if none are. Shown on the personality card. No names of people in their
  life, as always.
- **films** (optional): a shortlist of 4–6 `{"title", "year", "why"}`, real films whose
  title or plot fits their year in a funny way ("Groundhog Day" for the same bug every
  week, "Inception" for agents running agents). Same rules as anthems: the page picks one
  at random per person, every candidate should be one you'd be happy to see win, spread
  them across decades and genres, only films you're certain exist with the right year,
  and `why` (under 90 characters) is the joke with a real number. Gets its own
  "now showing" card, with a film rating worked out from their swear count.
- **funniest_claude** (optional): `{"quote", "caption", "runner_up", "kind"}`. The
  sample's `laughs` lists the end of a Claude reply and the person's next prompt when it
  laughed (`reaction: "laugh"`: emoji, "lol", "haha", "that's funny", "cracked me up"…)
  or was surprised (`reaction: "surprise"`: "omg", "no way", "wait what"…). Pick the
  reply they laughed *at*, not ones where they laughed at their own situation. If
  nothing was funny, pick the most surprising one and set `"kind": "surprise"` (the
  card then says "Most surprising thing Claude said"). `quote` (under 120
  characters) is what Claude said, close to its own words but with no project, people,
  ticket or company names. `caption` (under 120) sets the scene, `runner_up` (under
  110) is a one-line second place. It sits on the catchphrases card, only in the full
  page. List it in your hand-over with the awards. Leave it out if nothing was clearly
  funny.
- **captions** (optional): your own joke for cards whose caption the page otherwise picks
  from a few stock lines by threshold, so two people don't get identical jokes. Each value
  replaces only the joke part; the facts around it (dates, percentages, "Tuesdays were your
  busiest day.") stay. Write one only when you have something sharper and more specific
  than the stock line, and only for a card that will show (its stat exists). Any key you
  leave out keeps the stock line. Numbers you mention must come from `stats.json`. Keys and
  what each sits next to:
  - `days` (under 120): after "That's N% of the year."
  - `hours` (under 120): the whole caption under active hours, so give the comparison too
    ("about 12 full workdays…").
  - `prompts` (under 100): after "About N per session."
  - `peak_hour_label` (under 24): the short label under the peak hour, e.g. "Nine-to-fiver".
  - `busiest_day` (under 90): after "<Day>s were your busiest day."
  - `streak` (under 100): after the streak's dates.
  - `shipped` (under 120): the caption on the "Claude shipped it" card.
  - `skills` (under 120), `tools` (under 120): under the top skills and the toolbox.
  - `manners` (under 120): the verdict on the please/thanks card.
  - `scoreboard` (under 110): the verdict on the you-vs-Claude politeness card.
  - `swears` (under 110): after "At $2 a swear, you owe the jar $N." Don't spell out
    swear words; the page censors them in the list, not in your text.
  - `pushback` (under 120): the verdict on the challenges vs rubber stamps card.
  - `setup` (under 120): the whole caption on the setup card.
- **Never put project names, chat titles, skill names or people's names in any insight
  text.** `--share-safe` also scrubs known names from insight text as a backstop.

Then **delete the sample file** and tell the user you did.

## Step 5: render

```bash
python3 -I <skill-dir>/scripts/render.py --stats <work-dir>/stats.json \
  --insights <work-dir>/insights.json --out <work-dir>/wrapped.html --name "<first name>"
```

To leave cards out, pass `--hide` with a comma-separated list: `swear-jar`, `evolution`,
`nemesis`, `communication-style`, `awards` (alias `weirdest-question`), `roast`,
`timeline`, `politeness`. Use it when the person says they don't want a card, rather than editing the
template.

Offer a second, public-safe copy with `--share-safe`. It hides project names, chat titles,
top words, skill names and swear words, and replaces any of those names that appear in
insight text. Recommend that version for anything posted online.

The page is fully offline: no fonts, scripts or images are fetched. Controls: tap right or
press → for next, tap left or press ← for back, space pauses. `#card=N` in the URL jumps to
a card.

## Step 6: check and hand over

- Sanity check: prompts > 0, `hours_active` ≤ `days_active` × 16, cost isn't absurd for the
  token counts, and `unpriced_models` is empty (if not, add patterns to
  `assets/pricing.json`).
- Tell the user in a few lines: the date range each source covers, anything missing, and
  that pattern-based counts (corrections, rubber stamps, swears) are ballpark.
- List the awards and roast lines you put on the page, word for word, and say they can
  ask for any to be taken out before they share it.
- Give them the file path of the page (and of the share-safe copy, if made). Don't open a
  browser or share it unless they ask.
- If they skipped the app export, remind them they can add it later: export, then re-run
  Steps 3 to 5 with `--export`. Update `insights.json` for the new data:
  revisit themes and personality.

## Known limits (tell users when relevant)

- **Claude Code deletes old session logs after about 30 days by default**, but keeps
  `history.jsonl`, a list of every prompt typed with its time, folder and session. So
  everything about the person (prompt counts, timing, projects, manners, style, themes)
  covers the whole year from history. Claude's side (replies, tools, models, skills,
  catchphrases, cost) only exists in the surviving session logs. When those start after
  January (`stats.detail_window.full_year` is false), the page shows tools as shares,
  cost as everything found (app chats all year plus surviving Claude Code logs, labelled as
  such, with the last 30 days as a chip), a "since" date on skills and catchphrases, and counts
  the person's side of the politeness scoreboard over the same dates as Claude's.
  Don't cite full-year numbers for Claude's side in insights. For next year, raise
  `cleanupPeriodDays` in `~/.claude/settings.json`.
- **App cost is a rough estimate.** The export has no token counts, so it assumes about
  4 characters per token, re-sends the whole conversation each turn with no caching, and
  ignores system prompts, files and tool calls. Claude Code cost uses real token counts
  from the logs at list prices. Prices are in `assets/pricing.json` with a date; update
  them rather than the script.
- **Hours are estimated** from message timestamps. Gaps over 15 minutes are treated as a
  break.
- **Heuristic counts** (please, thanks, swears, corrections, challenges, rubber stamps)
  come from phrase matching. Some will be missed or miscounted. Please, thanks and swears
  ignore pasted text and code blocks, so only what the person typed counts. The swear jar
  card (per-word breakdown, lightly starred) needs at least 5 swears and 2 different words,
  and never appears in the share-safe page.
- **Projects** are git repos: worktrees count as their main repo, and scratch or temp
  folders aren't projects (their prompts still count). **Project skills and project
  CLAUDE.md files** count once per repo, and only if the person's git identity
  (`user.email` or `user.name`) authored a commit touching them, or they aren't committed
  yet. This runs `git log` locally.
- **Skills in app chats** only show up if the export includes tool calls.

## Design notes

The look is an original story format: bold gradients, a mix of layouts (one giant number,
centred, top-aligned, bottom-aligned), emoji stickers, and tap-through cards. Keep it
original: don't add Spotify's name, logo, fonts or exact colours, or Anthropic's logo.
**The page holds at most 30 cards.** Related things share a card: late nights and
weekends are chips on the peak hour card, the word count is a chip on the cost card, the
model mix is a line on the toolbox card, things shared with others are on the setup card,
and "then vs now" sits on top of the changes list. To add a card, merge or remove one.

To restyle, edit the `T` theme table in `assets/template.html`. Each card takes
`{layout, sticker}` options, and `hero()` builds a giant-number card that resizes to fit.

The display font is Bricolage Grotesque (SIL Open Font License 1.1). `render.py` embeds it
in the page so nothing is fetched. Keep `assets/fonts/OFL.txt` with the font if you share
the skill. All data reaches the page as
escaped JSON and is inserted with `textContent`, so keep it that way if you add cards.
