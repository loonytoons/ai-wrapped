# AI Wrapped

Year-in-review recaps of how you used AI, built from your own logs, on your own machine.

## Skills

| Skill | What it covers |
|---|---|
| [`claude-wrapped`](skills/claude-wrapped) | Claude Code and the Claude apps (claude.ai, desktop, mobile) |

## claude-wrapped

A Claude Code skill that turns your Claude usage into a tap-through, story-style year in
review: one offline HTML page with about 30 cards.

It reads your Claude Code logs and, if you want, your claude.ai data export. Then it
builds cards for things like:

- when you work, your busiest months and your longest streak
- your themes, kinds of work and communication style
- your manners, your swear jar and a politeness scoreboard (you vs Claude)
- Claude's catchphrases, and the funniest thing it said
- what Claude shipped for you, and what it would have cost at API rates
- awards, a roast, an anthem, a film and a personality

### Install

```bash
git clone <this repo> ~/ai-wrapped
cp -R ~/ai-wrapped/skills/claude-wrapped ~/.claude/skills/claude-wrapped
```

Then ask Claude Code for "my Claude wrapped" or "my year in review".

### Privacy

- **Everything stays on your machine.** No network access, nothing installed. The scripts
  are Python standard library only. The only other program they run is read-only local
  `git` (to check which project skills you wrote).
- **Claude asks first** before reading your logs, and asks again before using the app
  export.
- **No prompt text goes on the page.** To write themes, awards and the roast, Claude reads
  a temporary sample of prompt excerpts, then deletes it. Awards are generic paraphrases
  with names taken out. They're listed for you to check before you share anything.
- **`--share-safe`** makes a second copy without project names, chat titles, swear words,
  awards or the roast, for posting publicly.

### What you need

- Claude Code. The recap works best with its logs in `~/.claude`.
- Optional: a claude.ai data export (Settings → Privacy → Export data). The skill walks you
  through it.
- Python 3.9 or newer.

### Known limits

- Claude Code deletes old session logs after about 30 days by default. Your own prompts
  still cover the whole year (from `~/.claude/history.jsonl`). Claude's side (tools,
  catchphrases, cost) only covers the logs that survive, and the page says so. To keep a
  full year next time, raise `cleanupPeriodDays` in `~/.claude/settings.json`.
- Counts like swears, corrections and files changed come from pattern matching, so treat
  them as ballpark.
- Costs are what the same usage would cost at API list prices, not what you paid.

## Licence

The code is under the MIT licence (see `LICENSE`). The display font, Bricolage Grotesque,
is under the SIL Open Font Licence 1.1 (see `skills/claude-wrapped/assets/fonts/OFL.txt`).
