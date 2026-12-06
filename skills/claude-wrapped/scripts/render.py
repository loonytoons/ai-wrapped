#!/usr/bin/env python3
"""
Render stats.json (+ optional insights.json) into a single offline HTML page.

Usage:
  python3 -I render.py --stats DIR/stats.json [--insights DIR/insights.json]
                       --out DIR/wrapped.html [--share-safe] [--name "Sam"]

--hide swear-jar,roast leaves cards out (see --help for the list).
--share-safe hides project names, chat titles, top words, skill names and swear words,
so the page can be posted publicly.
"""
import argparse
import base64
import copy
import hashlib
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent

INSIGHT_LIMITS = {"themes": 5, "work_kinds": 6, "fun_facts": 2}   # the page holds at most 30 cards

# Optional quip overrides. Each replaces the template's own joke on that card; the facts around it
# (dates, percentages) stay. Value is the length cap.
CAPTION_KEYS = {"days": 120, "hours": 120, "prompts": 100, "peak_hour_label": 24, "busiest_day": 90,
                "streak": 100, "shipped": 120, "skills": 120, "tools": 120, "manners": 120,
                "scoreboard": 110, "swears": 110, "pushback": 120, "setup": 120}


def clamp_str(v, n):
    return v[:n] if isinstance(v, str) else ""


def clamp_words(v, n):
    """Like clamp_str, but a cut ends at a whole word with "…", so a title never stops mid-word."""
    if not isinstance(v, str) or len(v) <= n:
        return clamp_str(v, n)
    cut = v[:n - 1].rsplit(" ", 1)[0].rstrip(" ,:;-–—(")
    return cut + "…"


def clean_insights(ins):
    """Keep only the expected fields, with length caps."""
    out = {}
    if not isinstance(ins, dict):
        return out
    for key in ("themes", "work_kinds"):
        items = []
        for it in (ins.get(key) or [])[:INSIGHT_LIMITS[key]]:
            if isinstance(it, dict):
                share = it.get("share")
                items.append({"name": clamp_str(it.get("name"), 40),
                              "share": share if isinstance(share, (int, float)) else None,
                              "emoji": clamp_str(it.get("emoji"), 4)})
        out[key] = items
    facts = []
    for f in (ins.get("fun_facts") or [])[:INSIGHT_LIMITS["fun_facts"]]:
        if isinstance(f, dict):
            facts.append({"kicker": clamp_str(f.get("kicker"), 40),
                          "big": clamp_str(str(f.get("big", "")), 24),
                          "caption": clamp_str(f.get("caption"), 160)})
    out["fun_facts"] = facts
    p = ins.get("personality")
    if isinstance(p, dict):
        out["personality"] = {"name": clamp_str(p.get("name"), 40),
                              "tagline": clamp_str(p.get("tagline"), 90),
                              "description": clamp_str(p.get("description"), 320),
                              "traits": [clamp_str(t, 24) for t in (p.get("traits") or [])[:4]]}
    out["headline_theme"] = clamp_str(ins.get("headline_theme"), 60)
    wv = ins.get("work_vibe")
    if isinstance(wv, dict) and wv.get("name"):
        out["work_vibe"] = {"name": clamp_str(wv.get("name"), 40), "line": clamp_str(wv.get("line"), 160),
                            "mix": [{"name": clamp_str(m.get("name"), 24),
                                     "share": m.get("share") if isinstance(m.get("share"), (int, float)) else 0}
                                    for m in (wv.get("mix") or [])[:4] if isinstance(m, dict)]}
    nm = ins.get("nemesis")
    if isinstance(nm, dict) and nm.get("name"):
        out["nemesis"] = {"name": clamp_str(nm.get("name"), 40), "caption": clamp_str(nm.get("caption"), 160)}
    cs = ins.get("communication_style")
    if isinstance(cs, dict) and cs.get("name"):
        out["communication_style"] = {"name": clamp_str(cs.get("name"), 40), "line": clamp_str(cs.get("line"), 160)}
    aw = [{"award": clamp_str(a.get("award"), 32), "winner": clamp_str(a.get("winner"), 110),
           "caption": clamp_str(a.get("caption"), 120)}
          for a in (ins.get("awards") or [])[:3] if isinstance(a, dict) and a.get("award") and a.get("winner")]
    if aw:
        out["awards"] = aw
    ro = [clamp_str(x, 110) for x in (ins.get("roast") or [])[:3] if isinstance(x, str) and x.strip()]
    if ro:
        out["roast"] = ro
    # Anthem: a shortlist of candidates; pick_anthem chooses one per person.
    raw = ins.get("anthems") or ins.get("anthem") or []
    if not isinstance(raw, list):
        raw = [raw]
    anthems = []
    for an in raw[:8]:
        if isinstance(an, str):
            an = {"title": an}
        if isinstance(an, dict) and isinstance(an.get("title"), str) and an["title"].strip():
            anthems.append({"title": clamp_words(an["title"].strip().strip("“”\""), 80),
                            "artist": clamp_str(an.get("artist") or "", 40),
                            "why": clamp_str(an.get("why") or "", 90)})
    if anthems:
        out["anthems"] = anthems
    # Film of the year: same idea, a shortlist of real films.
    raw = ins.get("films") or ins.get("film") or []
    if not isinstance(raw, list):
        raw = [raw]
    films = []
    for f in raw[:8]:
        if isinstance(f, dict) and isinstance(f.get("title"), str) and f["title"].strip():
            yr = str(f.get("year") or "").strip()
            films.append({"title": clamp_words(f["title"].strip().strip("“”\""), 80),
                          "year": yr if re.fullmatch(r"(18|19|20)\d\d", yr) else "",
                          "why": clamp_str(f.get("why") or "", 90)})
    if films:
        out["films"] = films
    fc = ins.get("funniest_claude")
    if isinstance(fc, dict) and isinstance(fc.get("quote"), str) and fc["quote"].strip():
        out["funniest_claude"] = {"quote": clamp_str(fc["quote"], 120),
                                  "caption": clamp_str(fc.get("caption") or "", 120),
                                  "runner_up": clamp_str(fc.get("runner_up") or "", 110),
                                  "label": "Most surprising thing Claude said"
                                  if fc.get("kind") == "surprise" else "Funniest thing Claude said"}
    wq = ins.get("weirdest_question")
    if isinstance(wq, dict) and wq.get("question"):
        out["weirdest_question"] = {"question": clamp_str(wq.get("question"), 110),
                                    "caption": clamp_str(wq.get("caption"), 140)}
    ev = ins.get("evolution")
    if isinstance(ev, dict):
        def side(x):
            x = x if isinstance(x, dict) else {}
            return {"name": clamp_str(x.get("name"), 40), "line": clamp_str(x.get("line"), 120)}
        out["evolution"] = {"then": side(ev.get("then")), "now": side(ev.get("now")),
                            "summary": clamp_str(ev.get("summary"), 200),
                            "theme_shift": clamp_str(ev.get("theme_shift"), 120)}
    caps = ins.get("captions")
    if isinstance(caps, dict):
        caps = {k: clamp_str(caps.get(k), n).strip() for k, n in CAPTION_KEYS.items()}
        caps = {k: v for k, v in caps.items() if v}
        if caps:
            out["captions"] = caps
    return out


# Cards that can be left out with --hide. Each removes the data the card is drawn from,
# so the template skips it.
HIDEABLE = {
    "swear-jar": lambda s, i: (s.get("manners") or {}).pop("swear_words", None),
    "awards": lambda s, i: (i.pop("awards", None), i.pop("weirdest_question", None)),
    "weirdest-question": lambda s, i: (i.pop("awards", None), i.pop("weirdest_question", None)),
    "roast": lambda s, i: i.pop("roast", None),
    "funniest": lambda s, i: i.pop("funniest_claude", None),
    "anthem": lambda s, i: (i.pop("anthem", None), i.pop("anthems", None)),
    "film": lambda s, i: (i.pop("film", None), i.pop("films", None)),
    "timeline": lambda s, i: s.__setitem__("timeline_hidden", True),   # by_month feeds another card too
    "politeness": lambda s, i: s.pop("claude_manners", None),
    # both evolution cards: "then vs now" (insights) and the metric comparison (stats)
    "evolution": lambda s, i: (i.pop("evolution", None),
                               [(s.get("evolution") or {}).pop(k, None) for k in ("early", "late")]),
    # the card falls back to the raw project name, so drop the candidates too
    "communication-style": lambda s, i: (i.pop("communication_style", None), s.pop("communication_style", None)),
    "nemesis": lambda s, i: (i.pop("nemesis", None), s.pop("nemesis_candidates", None)),
}


def private_names(stats):
    names = set()
    for key in ("top_projects", "top_chats", "nemesis_candidates", "skills_used", "commands_used", "mcp_servers"):
        for it in stats.get(key) or []:
            if isinstance(it, dict) and it.get("name"):
                names.add(str(it["name"]))
            if isinstance(it, dict) and it.get("project"):
                names.add(str(it["project"]))
    code = (stats.get("setup") or {}).get("claude_code") or {}
    names.update(code.get("user_skills") or [])
    return sorted((n for n in names if len(n) >= 3), key=len, reverse=True)


def scrub(value, names):
    """Replace private names inside Claude-written insight text."""
    if isinstance(value, str):
        for n in names:
            value = re.sub(re.escape(n), "a project", value, flags=re.I)
        return value
    if isinstance(value, list):
        return [scrub(v, names) for v in value]
    if isinstance(value, dict):
        return {k: scrub(v, names) for k, v in value.items()}
    return value


def make_share_safe(stats, ins):
    names = private_names(stats)
    ins = scrub(ins, names)
    ins.pop("weirdest_question", None)   # paraphrases of real prompts: full page only
    ins.pop("awards", None)
    ins.pop("roast", None)               # roasts can quote habits like favourite replies
    ins.pop("funniest_claude", None)     # paraphrases of real conversations
    s = copy.deepcopy(stats)
    s["nemesis_candidates"] = [dict(c, name=None) for c in s.get("nemesis_candidates", [])]
    s["top_words"] = []
    s["skills_used"] = [{"name": f"Skill {i + 1}", "count": p["count"]}
                        for i, p in enumerate(s.get("skills_used", []))]
    s["commands_used"] = []
    s["mcp_servers"] = []
    s.get("manners", {})["top_swear"] = None
    s.get("manners", {})["swear_words"] = []
    if s.get("communication_style"):
        s["communication_style"]["top_short_replies"] = []
    ev = s.get("evolution") or {}
    if ev.get("firsts"):
        ev["firsts"] = [f for f in ev["firsts"] if f.get("kind") != "skill"]
    code = (s.get("setup") or {}).get("claude_code")
    if code:
        code["user_skills"] = [f"skill-{i + 1}" for i in range(len(code.get("user_skills", [])))]
    return s, ins


def pick_one(stats, ins, name, many, one):
    """Pick one item from a shortlist at random, seeded by the person (name, year and when
    they started) and the kind of pick, so re-rendering keeps the same choice but two
    people with the same habits usually get different ones. Only the winner is kept."""
    options = ins.pop(many, None)
    if not options:
        return
    seed = f"{one}|{name}|{stats.get('year')}|{stats.get('first_prompt_at')}"
    i = int(hashlib.sha1(seed.encode("utf-8")).hexdigest(), 16) % len(options)
    ins[one] = options[i]


def pick_anthem(stats, ins, name):
    pick_one(stats, ins, name, "anthems", "anthem")
    pick_one(stats, ins, name, "films", "film")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stats", required=True)
    ap.add_argument("--insights")
    ap.add_argument("--out", required=True)
    ap.add_argument("--share-safe", action="store_true")
    ap.add_argument("--name", default="")
    ap.add_argument("--hide", default="",
                    help="comma-separated cards to leave out: " + ", ".join(HIDEABLE))
    a = ap.parse_args()

    stats = json.loads(Path(a.stats).read_text(encoding="utf-8"))
    ins = {}
    if a.insights and Path(a.insights).exists():
        ins = clean_insights(json.loads(Path(a.insights).read_text(encoding="utf-8")))
    if stats.get("data_tier") in ("none", "light") and ins:
        print("note: data tier is", stats["data_tier"], "- ignoring insights so nothing is inferred from too little data")
        ins = {}
    pick_anthem(stats, ins, a.name or "")
    if a.share_safe:
        stats, ins = make_share_safe(stats, ins)
    for card in filter(None, (c.strip() for c in a.hide.split(","))):
        if card not in HIDEABLE:
            ap.error(f"--hide: unknown card {card!r}; choose from {', '.join(HIDEABLE)}")
        HIDEABLE[card](stats, ins)

    # Project and chat names are only used above, to scrub insight text; no card shows them.
    # project_sessions (session titles) only appears in stats.json files from older versions.
    for key in ("top_projects", "top_chats", "project_sessions"):
        stats.pop(key, None)
    payload = {"stats": stats, "insights": ins, "share_safe": a.share_safe,
               "name": a.name[:30]}
    # Escape so nothing in the data can close the <script> tag or inject markup.
    blob = (json.dumps(payload, ensure_ascii=False)
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))
    tpl = (HERE.parent / "assets" / "template.html").read_text(encoding="utf-8")
    # Inline the display font so the page stays fully offline (font is SIL OFL 1.1, see assets/fonts).
    font = HERE.parent / "assets" / "fonts" / "BricolageGrotesque-latin.woff2"
    font_uri = ("data:font/woff2;base64," + base64.b64encode(font.read_bytes()).decode("ascii")) if font.exists() else ""
    html = tpl.replace("__FONT_DATA__", font_uri, 1).replace("__WRAPPED_DATA__", blob, 1)
    Path(a.out).expanduser().write_text(html, encoding="utf-8")
    print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
