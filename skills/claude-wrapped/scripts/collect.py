#!/usr/bin/env python3
"""
Collect aggregate stats for a yearly "Wrapped" recap of Claude usage.

- Standard library only. No network. No installs.
- Read-only: reads Claude Code logs and a claude.ai data export where they already are.
  Nothing is copied into another database.
- stats.json holds counts, dates and names only - never prompt text.
- A small prompt sample is written separately (for themes/personality) and should be
  deleted once the insights have been written.

Usage:
  python3 -I collect.py --out DIR [--year 2026] [--export PATH ...] [--claude-dir PATH]
                        [--tz Europe/London] [--no-sample]
  python3 -I collect.py --scan-downloads      # find export zips and member manifests
  python3 -I collect.py --manifest FILE       # show a manifest's download links

--export can be repeated: split exports (conversations-000.zip, projects-000.zip,
memories-000.zip) are merged into one.
"""
import argparse
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import zipfile
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone, date
from pathlib import Path

try:
    from zoneinfo import ZoneInfo
except ImportError:  # Python < 3.9
    ZoneInfo = None

HERE = Path(__file__).resolve().parent
IDLE_GAP = timedelta(minutes=15)    # gaps longer than this don't count as active time
BURST_CREDIT = timedelta(minutes=2) # time credited for the first message of each burst
SAMPLE_PROMPTS = 400
# Data tiers: below these, the recap shows basic counts only and nothing is inferred.
TIER_LIGHT_PROMPTS = 30    # fewer prompts than this (or fewer than 3 active days) = "light"
TIER_LIGHT_DAYS = 3
TIER_FULL_PROMPTS = 150    # at least this many = "full"; in between = "medium"
SAMPLE_CHARS = 280

# ---------------------------------------------------------------- text heuristics
RE_PLEASE = re.compile(r"\b(please|pls|plz|plez)\b", re.I)
RE_THANKS = re.compile(r"\b(thanks|thank\s*(you|u)|thx|tysm|cheers|much appreciated)\b", re.I)
RE_SORRY = re.compile(r"\b(sorry|soz|my bad|apologies|i apologi[sz]e)\b", re.I)
RE_TA_ONLY = re.compile(r"^\s*ta[\s!.]*$", re.I)
# Laughing at something Claude just said: emoji, laughing in words, or saying it's funny.
RE_LAUGH = re.compile(
    # emoji, for people who use them
    r"😂|🤣|😆|😹|💀|😄|😁|"
    # laughing in words
    r"\b(ha){2,}h?\b|\bhah\b|\bheh(eh)*\b|\b(he){2,}\b|\blo+l(ol)*\b|\blmf?ao\b|\brofl\b|"
    r"\bha ha\b|\bxd\b|(^|\s)[:;]-?[)dp](?=\s|$)|"
    # saying it was funny
    r"\b(that'?s|so|very|pretty|too|kinda|actually) (funny|hilarious)\b|\bhilarious\b|"
    r"made me (laugh|lol|chuckle|snort)|crack(ed|s|ing) me up|\bi'?m (dead|dying|crying)\b|"
    r"\b(good|nice) one\b|\bsavage\b|\bcheeky\b", re.I | re.M)
# Surprise at something Claude said: the fallback when nothing made the person laugh.
RE_SURPRISE = re.compile(r"\b(omg|wow|whoa|woah|no way|wait,? what|holy (shit|crap|cow)|"
                         r"what\?!|really\?!|seriously\?|mind ?blown|didn'?t know that)\b|🤯|😮|😲", re.I)
RE_SWEAR = re.compile(
    r"\b(fuck\w*|f\*+k\w*|shit\w*|bullshit|damn(ed|it)?|goddamn\w*|crap\w*|bloody|bugger\w*|"
    r"bollocks|arse(hole)?s?|arsed|wtf|ffs|omfg|piss(ed|ing)?|hell no)\b", re.I)
# Claude quoting someone else (you, a ticket, a doc) isn't Claude swearing.
RE_QUOTED = re.compile(r'"[^"\n]{0,300}"|“[^”\n]{0,300}”|‘[^’\n]{0,300}’|`[^`\n]{0,300}`|^\s*>.*$', re.M)
# A session that ran this skill talks about your swears and manners, so it would count
# them twice. It still counts for prompts, time, tools and cost.
RE_SELF_RUN = re.compile(r"(ai-year-wrapped|ai-wrapped|claude-wrapped)/scripts/(collect|render)\.py")
RE_CORRECT_START = re.compile(
    r"^\s*(no|nope|nah|wrong|incorrect|not quite|that'?s not|stop|wait|hold on|undo|revert|"
    r"actually,? (no|that|it|you|i (said|meant)))\b", re.I)
RE_CORRECT_ANY = re.compile(
    r"\b(that'?s (wrong|incorrect|not right|not what)|not what i (asked|meant|wanted|said)|"
    r"you (missed|forgot|ignored|misunderstood|misread|broke)|i (said|asked for|told you)|"
    r"try again|(does|did)n'?t work|still (broken|wrong|not working|failing|the same))\b", re.I)
RE_RUBBER = re.compile(
    r"^(y|yes|yep|yeah|yup|ya|ok|okay|k|kk|sure|sounds good|looks good|lgtm|do it|go|go ahead|"
    r"go for it|perfect|great|nice|cool|proceed|continue|ship it|approved?|agreed|yes please|"
    r"please do|ok do it|yes do it|lets do it|let'?s do it|sounds great|all good|send it|"
    r"thumbs up|\U0001F44D)$", re.I)
RE_CHALLENGE = re.compile(
    r"\b(why|are you sure|how do you know|what'?s your source|source\?|evidence|citations?|"
    r"prove it|double[- ]check|verify|is that (right|true|correct)|sanity check|push back|"
    r"devil'?s advocate|what am i missing|poke holes)\b", re.I)
RE_ACTUALLY = re.compile(r"\bactually\b", re.I)
RE_FILLER = re.compile(
    r"^\s*((hey|hi|ok|okay|so|right|now|claude|please|pls|plz|can you|could you|would you|will you|"
    r"can we|could we|let'?s|lets|i want you to|i need you to|i'?d like you to|i want to|i need to|"
    r"help me|go ahead and|just|quickly)[\s,!.]+)+", re.I)
TASK_VERBS = {
    "fix": "Fix", "debug": "Debug", "write": "Write", "draft": "Draft", "rewrite": "Rewrite", "edit": "Edit",
    "explain": "Explain", "review": "Review", "compare": "Compare", "create": "Create", "make": "Make",
    "build": "Build", "add": "Add", "update": "Update", "change": "Change", "refactor": "Refactor",
    "remove": "Remove", "delete": "Remove", "summarise": "Summarise", "summarize": "Summarise",
    "find": "Find", "search": "Find", "look": "Look into", "check": "Check", "verify": "Check",
    "plan": "Plan", "design": "Design", "analyse": "Analyse", "analyze": "Analyse", "test": "Test",
    "convert": "Convert", "generate": "Generate", "research": "Research", "list": "List",
    "show": "Show", "give": "Give me", "tell": "Tell me", "suggest": "Suggest", "recommend": "Suggest",
    "brainstorm": "Brainstorm", "translate": "Translate", "improve": "Improve", "optimise": "Optimise",
    "optimize": "Optimise", "implement": "Implement", "deploy": "Deploy", "run": "Run", "install": "Install",
    "set": "Set up", "setup": "Set up", "clean": "Clean up", "format": "Format", "document": "Document",
    "read": "Read", "calculate": "Calculate", "estimate": "Estimate", "describe": "Describe",
    "outline": "Outline", "draw": "Draw", "commit": "Commit", "merge": "Merge", "help": "Help",
    "why": "Why…?", "what": "What…?", "how": "How…?", "is": "Is…?", "should": "Should I…?",
}
RE_COMMS = re.compile(
    r"\b(email|e-mail|message|slack|teams message|reply to|respond to|announcement|update for|status update|"
    r"stakeholders?|meeting|agenda|minutes|presentation|deck|slides|memo|newsletter|linkedin post)\b", re.I)
RE_STRATEGY = re.compile(
    r"\b(strategy|strategic|roadmap|prioriti[sz]\w*|trade-?offs?|options|decision|proposal|okrs?|vision|"
    r"architecture|design doc|rfc|business case|long[- ]term|direction|investment|budget)\b", re.I)
RE_PEOPLE = re.compile(
    r"\b(my team|the team|our team|manager|my reports?|direct reports?|stakeholders?|colleagues?|1:1|"
    r"one[- ]on[- ]ones?|hiring|interview(ing)?|feedback for|performance review|onboard\w*|mentor\w*)\b", re.I)
RE_WE = re.compile(r"\b(we|our|us|we're|we've|we'll)\b", re.I)
RE_I = re.compile(r"\b(i|my|me|i'm|i've|i'll|mine)\b", re.I)
RE_PR = re.compile(r"\bgh pr create\b")
RE_COMMIT = re.compile(r"\bgit commit\b")
RE_TESTRUN = re.compile(r"\b(pytest|npm (run )?test|yarn test|pnpm test|go test|cargo test|dbt (test|build)|jest|vitest|unittest)\b")
RE_ARTEFACT_TOOL = re.compile(r"artifact|publish_files|publish_version|create_from_type|present_files", re.I)
# Artefact tool calls that only look at things, rather than making or changing them.
RE_ARTEFACT_READ = re.compile(r"^(read|list|open|get|view|quickstart|delete|comments?|search|describe|watch|unwatch|pin|unpin)", re.I)
# Throwaway files: Claude's scratch space and temp folders don't count as work shipped.
# Files Claude wrote that don't count as work: its own notes under ~/.claude (memory,
# plans, todos) and device files. Everything else counts, scratch files and query output
# dumps included.
RE_SCRATCH_FILE = re.compile(r"^/dev/|/\.claude/(projects|plans|todos|shell-snapshots|statsig)/", re.I)
# Files written by shell commands: sed -i, redirects (> and >>), tee, cat > file, cp/mv
# targets, and Python or Node scripts that open a file for writing.
RE_SHELL_WRITES = [
    re.compile(r"\bsed\s+-i(?:\s*''|\s+-e)?\s+(?:'[^']*'|\"[^\"]*\")\s+([^\s;|&]+)"),
    re.compile(r"""\bp\s*=\s*["']([^"'\n]+\.[A-Za-z0-9]{1,6})["']"""),
    re.compile(r"""open\(\s*["']([^"'\n]+)["']\s*,\s*["'][wa]"""),
    re.compile(r"""(?:write_text|writeFileSync|write_bytes)\(\s*["']([^"'\n]+)["']"""),
    re.compile(r"""Path\(\s*["']([^"'\n]+)["']\s*\)\.write_"""),
    re.compile(r"""\btee\s+(?:-a\s+)?([^\s;|&<>]+)"""),
    re.compile(r"""(?:^|\s)>{1,2}\s*([^\s;|&<>)]+)""", re.M),
    re.compile(r"""\b(?:cp|mv)\s+(?:-\w+\s+)*\S+\s+([^\s;|&<>]+\.[A-Za-z0-9]{1,6})(?=\s|$|;|&)"""),
]
# What a real file path looks like: path characters only, ending in a file extension.
RE_FILE_PATH = re.compile(r"^[~/.\w][\w./~@+-]*\.[A-Za-z][A-Za-z0-9]{0,5}$")
RE_CD = re.compile(r"(?:^|&&|;|\|\|)\s*cd\s+([^\s;&|]+)")
CATCHPHRASES = [
    ("You're absolutely right", re.compile(r"you'?re absolutely right", re.I)),
    ("You're right", re.compile(r"you'?re (?!absolutely)right\b", re.I)),
    ("Great question", re.compile(r"great question", re.I)),
    ("Good catch", re.compile(r"good catch", re.I)),
    ("Perfect!", re.compile(r"\bperfect!", re.I)),
    ("Let me…", re.compile(r"\blet me\b", re.I)),
    ("Sorry / I apologise", re.compile(r"\b(sorry|i apologi[sz]e|my apologies|apologies for)\b", re.I)),
]
RE_WORD = re.compile(r"[A-Za-z][A-Za-z'\-]+")
RE_CMD = re.compile(r"<command-name>\s*/?([^<\s]+)\s*</command-name>")
# Harness-injected blocks that aren't the person typing: reminders, slash-command echoes,
# background-task and fork notices, and shell output from "!" commands.
RE_TAGS = re.compile(r"<(system-reminder|command-[a-z]+|local-command-[a-z]+|task-notification"
                     r"|fork-boilerplate|bash-stdout|bash-stderr)>.*?</\1>", re.S)

STOPWORDS = set("""
a about above after again against all also am an and any are aren't as at be because been before being
below between both but by can can't cannot could couldn't did didn't do does doesn't doing don't down during
each few for from further get got had hadn't has hasn't have haven't having he her here hers herself him himself
his how i i'd i'll i'm i've if in into is isn't it it's its itself just let let's like make me more most much
mustn't my myself need no nor not now of off on once one only or other ought our ours ourselves out over own
please same she should shouldn't so some such than that that's the their theirs them themselves then there
there's these they this those through to too under until up us use using very want was wasn't way we we're
were weren't what what's when where which while who whom why will with won't would wouldn't yes you you'd
you'll you're you've your yours yourself yourselves claude thanks thank okay ok yeah also really think know
something thing things going could would should can well maybe sure still even back time good new file
work help give take look see tell said says ask asked
""".split())


def clean_prompt(text):
    text = RE_TAGS.sub(" ", text or "")
    return text.strip()


# Text the person pasted rather than typed: pasted blocks, fenced code, and context the
# app attaches. Manners and swears count only what they typed themselves.
RE_PASTED = re.compile(r"<pasted_content[^>]*>.*?</pasted_content[^>]*>|```.*?```"
                       r"|\[(Pasted text|Image) #\d+[^\]]*\]"
                       r"|<([a-z-]+-context)\b[^>]*>.*?</\1>", re.S)


def typed_text(text):
    return RE_PASTED.sub(" ", text or "")


def norm_short(text):
    t = re.sub(r"[^\w\s'\U0001F44D]", "", text.strip().lower())
    return re.sub(r"\s+", " ", t).strip()


def parse_ts(value):
    if not value:
        return None
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value / (1000 if value > 1e12 else 1), tz=timezone.utc)
        s = str(value).replace("Z", "+00:00")
        m = re.match(r"^(.*\.\d{6})\d+(.*)$", s)  # trim >6 fractional digits
        if m:
            s = m.group(1) + m.group(2)
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


# ---------------------------------------------------------------- pricing
def load_pricing():
    with open(HERE.parent / "assets" / "pricing.json", encoding="utf-8") as f:
        return json.load(f)


def price_for(model, pricing):
    m = (model or "").lower()
    for row in pricing["models"]:
        if row["pattern"] in m:
            return row
    return None


def cost_of(usage, model, pricing):
    row = price_for(model, pricing)
    if not row:
        return 0.0, False
    inp = usage.get("input_tokens", 0) or 0
    out = usage.get("output_tokens", 0) or 0
    cr = usage.get("cache_read_input_tokens", 0) or 0
    cw = usage.get("cache_creation_input_tokens", 0) or 0
    pin, pout = row["input"], row["output"]
    if row.get("long_context_over") and (inp + cr + cw) > row["long_context_over"]:
        pin, pout = row.get("long_input", pin), row.get("long_output", pout)
    c = (inp * pin + out * pout + cr * row["cache_read"] + cw * row["cache_write"]) / 1e6
    return c, True


# ---------------------------------------------------------------- record store
class Recorder:
    def __init__(self, tz, year):
        self.tz = tz
        self.year = year
        self.prompts = []           # dicts: source, ts(local), text, session, project
        self.session_events = defaultdict(list)   # (source, id) -> [local ts]
        self.session_meta = {}      # (source, id) -> {project, title}
        self.claude_swears = 0      # for the politeness scoreboard
        self.code_titles = {}       # (source, id) -> Claude Code session title
        self.code_titles_custom = set()
        self.session_dirs = defaultdict(Counter)  # (source, id) -> folder -> file touches
        self.assistant_words = 0
        self.tools = Counter()
        self.skills = Counter()
        self.commands = Counter()
        self.subagents = Counter()
        self.mcp_servers = Counter()
        self.models = Counter()
        self.tokens = Counter()
        self.cost = 0.0
        self.cost_by_day = Counter()
        self.unpriced_models = Counter()
        self.chat_cost = 0.0
        self.firsts = {}            # label -> earliest local ts
        self.interrupts = 0
        self.wins = Counter()
        self.artefact_keys = set()   # distinct artefacts made or updated
        self.files_written = set()   # distinct files Claude wrote whole (mostly new files)
        self.files_edited = set()    # distinct files Claude edited in place
        self.files_shell = set()     # distinct files Claude wrote through shell commands
        self.phrases = Counter()
        self.phrases_by_day = defaultdict(Counter)   # day -> catchphrase -> count
        self.claude_swears_by_day = Counter()
        self.history_used = False
        self.self_sessions = set()   # sessions that ran this skill
        self.swears_by_sid = Counter()
        self.phrases_by_sid = defaultdict(Counter)
        self.last_reply = {}         # session -> Claude's latest reply text
        self.laughs = []             # (Claude's reply before, your laughing prompt, ts)
        self.project_sessions_cache = None
        self.detail_from = None      # first day of surviving Claude Code logs (Claude's side)
        self._seen_text = set()
        self.coverage = {}
        self.notes = []

    def in_year(self, dt_local):
        return dt_local is not None and dt_local.year == self.year

    def local(self, dt):
        return dt.astimezone(self.tz) if dt else None

    def note_laugh(self, sid, text, ts):
        """Remember Claude's reply when the next prompt laughs at it, for the
        'funniest thing Claude said' pick (sample only, never stats)."""
        reply = self.last_reply.get(sid)
        if not reply:
            return
        typed = typed_text(text)
        kind = "laugh" if RE_LAUGH.search(typed) else "surprise" if RE_SURPRISE.search(typed) else None
        if kind:
            self.laughs.append((reply, text, ts, kind, sid))

    def note_artefact(self, sid, name, inp, call_id):
        """Count each artefact once, however many times it was updated. Reads don't count."""
        tool = name.split("__")[-1].split(":")[-1]
        action = str(inp.get("action") or inp.get("command") or "")
        if RE_ARTEFACT_READ.match(tool.lower().replace("artifacts", "").replace("artifact", "").strip("_")) \
                or RE_ARTEFACT_READ.match(action):
            return
        if action in ("update", "rewrite"):            # app chat artefact, already counted
            return
        if tool == "present_files":
            for f in inp.get("filepaths") or inp.get("files") or []:
                self.artefact_keys.add((sid, str(f)))
            return
        # The source file or the artefact's own id; a new artefact with neither is one call.
        key = inp.get("file_path") or inp.get("slug") or inp.get("url")
        self.artefact_keys.add(str(key) if key else (sid, str(inp.get("id") or call_id)))

    def note_shell_files(self, cmd, cwd):
        """Files a shell command writes, resolved against the folder it ran in (following
        any cd at the start). A heuristic: catches the common ways, misses exotic ones."""
        base = cwd or ""
        m = RE_CD.search(cmd)
        d = m.group(1).strip("'\"") if m else ""
        if "$" in d:
            base = ""                     # cd into a variable: can't tell where relative files went
        elif d:
            d = os.path.expanduser(d)
            base = d if d.startswith("/") else os.path.join(base, d)
        for rx in RE_SHELL_WRITES:
            for m in rx.finditer(cmd):
                fp = m.group(1).strip("'\"")
                if not RE_FILE_PATH.match(fp):
                    continue
                fp = os.path.expanduser(fp)
                if not fp.startswith("/"):
                    if not base:
                        continue
                    fp = os.path.normpath(os.path.join(base, fp))
                if not RE_SCRATCH_FILE.search(fp):
                    self.files_shell.add(fp)

    def note_file(self, name, inp):
        fp = str(inp.get("file_path") or inp.get("notebook_path") or "")
        if not fp or RE_SCRATCH_FILE.search(fp):
            return
        if name == "Write":
            self.files_written.add(fp)
        elif name in ("Edit", "MultiEdit", "NotebookEdit"):
            self.files_edited.add(fp)

    def cache_sessions(self, rows):
        self.project_sessions_cache = rows
        return rows

    def assistant_text(self, key, text, day=None, sid=None):
        """Count words and catchphrases once per distinct assistant text block."""
        h = hash((key, text))
        if h in self._seen_text:
            return
        self._seen_text.add(h)
        self.assistant_words += len(text.split())
        for label, rx in CATCHPHRASES:
            n = len(rx.findall(text))
            if n:
                self.phrases[label] += n
                self.phrases_by_sid[sid][label] += n
                if day:
                    self.phrases_by_day[day][label] += n
        sw = len(RE_SWEAR.findall(RE_QUOTED.sub(" ", typed_text(text))))
        self.claude_swears += sw
        self.swears_by_sid[sid] += sw
        if day and sw:
            self.claude_swears_by_day[day] += sw

    def first(self, label, dt_local):
        if label not in self.firsts or dt_local < self.firsts[label]:
            self.firsts[label] = dt_local

    def cover(self, source, dt_local):
        c = self.coverage.setdefault(source, {"first": None, "last": None})
        iso = dt_local.isoformat()
        if c["first"] is None or iso < c["first"]:
            c["first"] = iso
        if c["last"] is None or iso > c["last"]:
            c["last"] = iso


# ---------------------------------------------------------------- Claude Code
def claude_dirs(extra):
    dirs = []
    for d in extra or []:
        dirs.append(Path(d).expanduser())
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    if env:
        dirs.append(Path(env).expanduser())
    dirs.append(Path.home() / ".claude")
    seen, out = set(), []
    for d in dirs:
        r = d.resolve() if d.exists() else d
        if r not in seen and d.exists():
            seen.add(r)
            out.append(d)
    return out


def text_blocks(content):
    if isinstance(content, str):
        return [content]
    out = []
    if isinstance(content, list):
        for b in content:
            if isinstance(b, dict) and b.get("type") == "text":
                out.append(b.get("text", ""))
    return out


def has_tool_result(content):
    return isinstance(content, list) and any(
        isinstance(b, dict) and b.get("type") == "tool_result" for b in content)


def read_claude_code(rec, cdir, pricing):
    proj_root = cdir / "projects"
    roots = [proj_root]
    xcode = Path.home() / "Library/Developer/Xcode/CodingAssistant/ClaudeAgentConfig/projects"
    if xcode.exists():
        roots.append(xcode)
    files = []
    for r in roots:
        if r.exists():
            files.extend(r.rglob("*.jsonl"))
    if not files:
        return 0
    seen_uuid, seen_msg, seen_tool = set(), set(), set()
    cwds = set()
    for fp in files:
        try:
            fh = open(fp, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    e = json.loads(line)
                except Exception:
                    continue
                if not isinstance(e, dict):
                    continue
                if RE_SELF_RUN.search(line):
                    rec.self_sessions.add(("code", e.get("sessionId") or fp.stem))
                typ = e.get("type")
                if typ in ("ai-title", "custom-title"):
                    # Session titles: Claude's automatic one, or the person's own rename,
                    # which wins. Used to split big projects into areas.
                    t = e.get("customTitle") if typ == "custom-title" else e.get("aiTitle")
                    tsid = ("code", e.get("sessionId") or fp.stem)
                    if t and (typ == "custom-title" or tsid not in rec.code_titles_custom):
                        rec.code_titles[tsid] = str(t)[:80]
                        if typ == "custom-title":
                            rec.code_titles_custom.add(tsid)
                    continue
                if typ not in ("user", "assistant"):
                    continue
                ts = rec.local(parse_ts(e.get("timestamp")))
                if not rec.in_year(ts):
                    continue
                uid = e.get("uuid")
                if uid:
                    if uid in seen_uuid:   # resumed sessions repeat history
                        continue
                    seen_uuid.add(uid)
                sid = ("code", e.get("sessionId") or fp.stem)
                cwd = e.get("cwd") or ""
                if cwd:
                    cwds.add(cwd)
                msg = e.get("message") or {}
                content = msg.get("content")
                rec.cover("Claude Code", ts)
                rec.session_events[sid].append(ts)
                if sid not in rec.session_meta:
                    proj, root, sub = session_place(cwd)
                    rec.session_meta[sid] = {"project": proj, "root": root, "subdir": sub}

                if typ == "assistant":
                    mid = msg.get("id") or e.get("requestId")
                    model = msg.get("model") or ""
                    if model.startswith("<"):   # synthetic messages
                        continue
                    if mid and mid not in seen_msg:
                        seen_msg.add(mid)
                        usage = msg.get("usage") or {}
                        if model:
                            rec.models[model] += 1
                            rec.first("model:" + model, ts)
                        for k in ("input_tokens", "output_tokens",
                                  "cache_read_input_tokens", "cache_creation_input_tokens"):
                            rec.tokens[k] += usage.get(k, 0) or 0
                        c, ok = cost_of(usage, model, pricing)
                        if ok:
                            rec.cost += c
                            rec.cost_by_day[ts.date().isoformat()] += c
                        elif model:
                            rec.unpriced_models[model] += 1
                    texts = text_blocks(content)
                    for t in texts:
                        rec.assistant_text(mid, t, ts.date().isoformat(), sid)
                    if texts and not e.get("isSidechain"):
                        rec.last_reply[sid] = "\n".join(texts)
                    if isinstance(content, list):
                        for b in content:
                            if not (isinstance(b, dict) and b.get("type") == "tool_use"):
                                continue
                            tid = b.get("id")
                            if tid in seen_tool:
                                continue
                            seen_tool.add(tid)
                            name = b.get("name") or "?"
                            inp = b.get("input") or {}
                            rec.tools[name] += 1
                            fpath = inp.get("file_path") or inp.get("notebook_path")
                            root = rec.session_meta[sid].get("root")
                            if fpath and root and not e.get("isSidechain"):
                                try:
                                    rel = Path(str(fpath)).relative_to(root).parts[:-1]
                                except ValueError:
                                    rel = None   # outside the checkout (scratchpad, memory…)
                                if rel is not None:
                                    rec.session_dirs[sid]["/".join(rel[:3]) or "(top level)"] += 1
                            if name == "Bash":
                                cmd = str(inp.get("command") or "")
                                rec.note_shell_files(cmd, e.get("cwd") or "")
                                if RE_PR.search(cmd):
                                    rec.wins["prs_opened"] += 1
                                if RE_COMMIT.search(cmd):
                                    rec.wins["commits"] += 1
                                if RE_TESTRUN.search(cmd):
                                    rec.wins["test_runs"] += 1
                            elif name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
                                rec.note_file(name, inp)
                            if RE_ARTEFACT_TOOL.search(name):
                                rec.note_artefact(sid, name, inp, b.get("id"))
                            if name == "Skill":
                                sk = inp.get("skill") or inp.get("command") or inp.get("name")
                                if sk:
                                    rec.skills[str(sk)] += 1
                                    rec.first("skill:" + str(sk), ts)
                            elif name in ("Task", "Agent"):
                                rec.subagents[str(inp.get("subagent_type") or "general")] += 1
                            elif name.startswith("mcp__"):
                                parts = name.split("__")
                                if len(parts) > 1:
                                    rec.mcp_servers[parts[1]] += 1
                    continue

                # user entries
                if e.get("isMeta") or e.get("isCompactSummary") or has_tool_result(content):
                    continue
                raw = "\n".join(text_blocks(content))
                m = RE_CMD.search(raw)
                if m:
                    rec.commands["/" + m.group(1).lstrip("/")] += 1
                    continue
                text = clean_prompt(raw)
                if text.startswith("[Request interrupted") and not e.get("isSidechain"):
                    rec.interrupts += 1
                    continue
                if (not text
                        or text.startswith("Caveat:")
                        or text.startswith("This session is being continued")):
                    continue
                if e.get("isSidechain"):   # prompts written by Claude to subagents
                    continue
                rec.first("source:Claude Code", ts)
                rec.note_laugh(sid, text, ts)
                rec.prompts.append({"source": "code", "ts": ts, "text": text, "session": sid,
                                    "project": rec.session_meta[sid]["project"],
                                    "group": rec.session_meta[sid]["project"]})
    rec._cwds = cwds
    return len(files)


def read_history(rec, cdir):
    """Read Claude Code's prompt history (history.jsonl): every prompt typed, with time,
    project folder and session id. Claude Code's cleanup deletes old session logs but not
    this file, so it usually covers the whole year. Returns (prompts, commands, sessions)."""
    fp = cdir / "history.jsonl"
    prompts, commands, sessions = [], Counter(), set()
    if not fp.exists():
        return prompts, commands, sessions
    try:
        fh = open(fp, encoding="utf-8", errors="replace")
    except OSError:
        return prompts, commands, sessions
    with fh:
        for line in fh:
            try:
                e = json.loads(line)
            except Exception:
                continue
            if not isinstance(e, dict):
                continue
            ts = rec.local(parse_ts(e.get("timestamp")))
            if not rec.in_year(ts):
                continue
            text = str(e.get("display") or "").strip()
            if not text or text.startswith("!"):      # "!" runs a shell command
                continue
            if text.lower() in ("exit", "quit", ":q"):   # leaving Claude Code, not a prompt
                continue
            sid = ("code", e.get("sessionId") or f"history-{ts.date().isoformat()}")
            if text.startswith("/"):
                name = text.split()[0]
                if len(name) > 1:
                    commands[name] += 1
                continue
            if sid not in rec.session_meta:
                proj, root, sub = session_place(str(e.get("project") or ""))
                rec.session_meta[sid] = {"project": proj, "root": root, "subdir": sub}
            sessions.add(sid)
            prompts.append({"source": "code", "ts": ts, "text": text, "session": sid,
                            "project": rec.session_meta[sid]["project"],
                            "group": rec.session_meta[sid]["project"]})
    return prompts, commands, sessions


def apply_history(rec, prompts, commands, sessions):
    """Make history the source for the person's own Claude Code prompts. Session logs
    still supply Claude's side (replies, tools, models, cost) and prompts from sessions
    history doesn't know (other apps that run Claude Code)."""
    if not prompts:
        return
    rec.history_used = True
    rec.prompts = [p for p in rec.prompts if not (p["source"] == "code" and p["session"] in sessions)]
    rec.prompts.extend(prompts)
    for p in prompts:
        rec.session_events[p["session"]].append(p["ts"])
        rec.cover("Claude Code", p["ts"])
        rec.first("source:Claude Code", p["ts"])
    if commands:
        rec.commands = commands


def claude_code_setup(cdir, cwds):
    out = {"user_skills": [], "commands": 0, "agents": 0, "claude_md_words": 0,
           "project_claude_md": 0, "project_skills": 0, "project_commands": 0,
           "plugins": 0, "retention_days": None}
    sk = cdir / "skills"
    if sk.exists():
        out["user_skills"] = sorted(p.parent.name for p in sk.glob("*/SKILL.md"))
    cm = cdir / "commands"
    if cm.exists():
        out["commands"] = len(list(cm.rglob("*.md")))
    ag = cdir / "agents"
    if ag.exists():
        out["agents"] = len(list(ag.rglob("*.md")))
    md = cdir / "CLAUDE.md"
    if md.exists():
        try:
            out["claude_md_words"] = len(md.read_text(encoding="utf-8", errors="replace").split())
        except OSError:
            pass
    ip = cdir / "plugins" / "installed_plugins.json"
    if ip.exists():
        try:
            data = json.loads(ip.read_text(encoding="utf-8"))
            plugins = data.get("plugins", data) if isinstance(data, dict) else data
            out["plugins"] = len(plugins) if hasattr(plugins, "__len__") else 0
        except Exception:
            pass
    st = cdir / "settings.json"
    if st.exists():
        try:
            out["retention_days"] = json.loads(st.read_text(encoding="utf-8")).get("cleanupPeriodDays")
        except Exception:
            pass
    # Project skills and CLAUDE.md files: one per repo (worktrees of a repo count once),
    # and only ones the person helped write. Shared repos are full of files other people
    # committed, which aren't this person's setup.
    proj_skills, proj_md, proj_cmds = set(), set(), set()
    for cwd in cwds or []:
        name = project_name(cwd)
        if not name:
            continue
        p = Path(cwd)
        root = repo_info(cwd.rstrip("/"))[1] or p
        try:
            for md in (root / "CLAUDE.md", root / ".claude" / "CLAUDE.md"):
                if md.exists() and name not in proj_md and authored_by_me(root, md):
                    proj_md.add(name)
            for sk in (root / ".claude" / "skills").glob("*/SKILL.md"):
                key = (name, sk.parent.name)
                if key not in proj_skills and authored_by_me(root, sk.parent):
                    proj_skills.add(key)
            for cm in (root / ".claude" / "commands").rglob("*.md"):
                key = (name, cm.stem)
                if key not in proj_cmds and authored_by_me(root, cm):
                    proj_cmds.add(key)
        except OSError:
            continue
    out["project_claude_md"] = len(proj_md)
    out["project_skills"] = len(proj_skills)
    out["project_commands"] = len(proj_cmds)
    return out


def _git(root, *args):
    """Run a read-only local git command; None if git is missing or it fails."""
    try:
        r = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                           timeout=20, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout if r.returncode == 0 else None


_IDENTITY = {}


def authored_by_me(root, path):
    """True if the person's git identity (user.email or user.name, as configured for that
    repo) authored any commit touching path, or if path has no commits yet (it only
    exists locally, so it's theirs). Outside a git repo, or without git, it counts."""
    if not (Path(root) / ".git").exists():
        return True
    if root not in _IDENTITY:
        email = (_git(root, "config", "user.email") or "").strip().lower()
        uname = (_git(root, "config", "user.name") or "").strip().lower()
        _IDENTITY[root] = (email, uname)
    email, uname = _IDENTITY[root]
    log = _git(root, "log", "--format=%ae%x09%an", "--", str(path))
    if log is None:
        return True    # git unavailable: can't tell, so don't drop it
    authors = [line.lower().split("\t") for line in log.splitlines() if line.strip()]
    if not authors:
        return True    # never committed: local to this person
    if not email and not uname:
        return False   # committed by someone, and no identity to compare against
    return any((email and a[0] == email) or (uname and len(a) > 1 and a[1] == uname)
               for a in authors)


RE_SCRATCH = re.compile(
    r"(^|/)(scratch-workspaces|scratchpad|tmp|temp)(/|$)"   # desktop app scratch, temp dirs
    r"|^/(private/)?(tmp|var/folders)(/|$)"
    r"|(^|/)scratch([-_][^/]*)?$", re.I)                   # a folder named scratch, scratch-…


_REPO_CACHE = {}


def repo_info(cwd):
    """(project name, checkout root) for a working directory.

    Walks up to the nearest .git. A git worktree has a .git *file* pointing at
    <main repo>/.git/worktrees/<name>, so worktrees (sibling folders like repo_123, or
    repo/.claude/worktrees/x) are counted as the main repo. Falls back to the folder
    name when the folder no longer exists or isn't in a git repo."""
    if cwd in _REPO_CACHE:
        return _REPO_CACHE[cwd]
    p = Path(cwd)
    found = (p.name or None, None)
    try:
        home = Path.home()
        for d in [p, *p.parents]:
            if d == home or d == d.parent:
                break
            g = d / ".git"
            if g.is_dir():
                found = (d.name, d)
                break
            if g.is_file():
                line = g.read_text(encoding="utf-8", errors="replace").strip()
                gitdir = Path(line.split(":", 1)[1].strip()) if line.startswith("gitdir:") else None
                if gitdir and not gitdir.is_absolute():
                    gitdir = (d / gitdir).resolve()
                if gitdir and "worktrees" in gitdir.parts:
                    i = len(gitdir.parts) - 1 - gitdir.parts[::-1].index("worktrees")
                    main_git = Path(*gitdir.parts[:i])        # <main repo>/.git
                    found = (main_git.parent.name or d.name, d)
                else:
                    found = (d.name, d)
                break
    except OSError:
        pass
    _REPO_CACHE[cwd] = found
    return found


def project_name(cwd):
    """Project (git repo) of a Claude Code session's working directory, or None for
    scratch and temp folders, which aren't projects. Their prompts still count."""
    path = (cwd or "").replace("\\", "/").rstrip("/")
    if not path or RE_SCRATCH.search(path):
        return None
    return repo_info(path)[0]


def session_place(cwd):
    """(project, checkout root, subfolder of the checkout the session started in)."""
    name = project_name(cwd)
    if not name:
        return None, None, ""
    root = repo_info((cwd or "").rstrip("/"))[1]
    sub = ""
    if root:
        try:
            sub = Path(cwd).relative_to(root).as_posix()
        except ValueError:
            pass
    return name, root, "" if sub == "." else sub


# ---------------------------------------------------------------- claude.ai export
EXPORT_KINDS = ("conversations", "projects", "memories")


def _as_list(x, key=None):
    if isinstance(x, list):
        return x
    if isinstance(x, dict) and key and isinstance(x.get(key), list):
        return x[key]
    return [x] if x else []


def _export_kind(name, top_level=False):
    """Map a file name inside an export to conversations/projects/memories, or None.

    Two layouts exist: one zip with conversations.json, projects.json and memories.json,
    or split zips (from a member manifest) where projects and memories are one file per
    item, e.g. projects/<uuid>.json and memories/<uuid>.json.
    """
    parts = name.replace("\\", "/").split("/")
    base = parts[-1]
    if not base.endswith(".json"):
        return None
    if top_level and len(parts) > 2:
        return None  # real exports keep files at the top of the zip or one folder down
    for kind in EXPORT_KINDS:
        if base == f"{kind}.json":
            return kind
        # split layout: <kind>/<uuid>.json. In a zip, only at the top level, so other zips
        # that happen to hold a projects/ folder (a home-folder backup) don't match.
        if len(parts) > 1 and parts[-2] == kind and (not top_level or len(parts) == 2):
            return kind
    return None


def open_export(path):
    """Return {"conversations": [...], "projects": [...], "memories": [...]} for one
    export zip, folder, or JSON file."""
    p = Path(path).expanduser()
    found = {k: [] for k in EXPORT_KINDS}

    def add(kind, obj):
        found[kind] += _as_list(obj, kind)

    if p.is_file() and p.suffix.lower() == ".zip":
        with zipfile.ZipFile(p) as zf:
            for n in zf.namelist():
                kind = _export_kind(n, top_level=True)
                if kind:
                    with zf.open(n) as fh:
                        add(kind, json.load(fh))
    elif p.is_file():
        with open(p, encoding="utf-8") as fh:
            add(_export_kind(p.name) or "conversations", json.load(fh))
    elif p.is_dir():
        for f in p.rglob("*.json"):
            kind = _export_kind(str(f.relative_to(p)))
            if kind:
                with open(f, encoding="utf-8") as fh:
                    add(kind, json.load(fh))
    return found


def merge_exports(paths, notes):
    """Read several exports (e.g. the split zips from a member manifest) into one,
    dropping duplicates by uuid so overlapping exports aren't double counted."""
    merged = {k: [] for k in EXPORT_KINDS}
    seen = {k: set() for k in EXPORT_KINDS}
    for path in paths:
        try:
            data = open_export(path)
        except Exception as exc:
            notes.append(f"Could not read export {path}: {exc.__class__.__name__}")
            continue
        if not any(data.values()):
            notes.append(f"No conversations, projects or memories found in {path}.")
        for kind in EXPORT_KINDS:
            for item in data[kind]:
                key = item.get("uuid") if isinstance(item, dict) else None
                if key:
                    if key in seen[kind]:
                        continue
                    seen[kind].add(key)
                merged[kind].append(item)
    return merged


def has_memory(items):
    for m in items:
        if isinstance(m, dict):
            if any(m.get(k) for k in ("conversations_memory", "project_memories", "memory_files")):
                return True
            if not any(k in m for k in ("conversations_memory", "project_memories", "memory_files")) and m:
                return True  # unknown layout: any content counts
        elif m:
            return True
    return False


def msg_text(m):
    parts = text_blocks(m.get("content"))
    if not parts and m.get("text"):
        parts = [m["text"]]
    return "\n".join(parts).strip()


def read_chat_export(rec, data, pricing, chat_model):
    """data is the merged dict from merge_exports()."""
    convs = data["conversations"]
    row = price_for(chat_model, pricing)
    titles = []
    for c in convs:
        if not isinstance(c, dict):
            continue
        sid = ("chat", c.get("uuid") or c.get("id") or str(id(c)))
        msgs = c.get("chat_messages") or c.get("messages") or []
        context_chars = 0
        any_in_year = False
        for m in msgs:
            if not isinstance(m, dict):
                continue
            ts = rec.local(parse_ts(m.get("created_at") or m.get("timestamp")))
            text = msg_text(m)
            sender = (m.get("sender") or m.get("role") or "").lower()
            if rec.in_year(ts):
                any_in_year = True
                rec.cover("Claude app", ts)
                rec.session_events[sid].append(ts)
                if sender in ("human", "user"):
                    if text:
                        rec.first("source:Claude app", ts)
                        rec.note_laugh(sid, text, ts)
                        rec.prompts.append({"source": "chat", "ts": ts, "text": text,
                                            "session": sid, "project": None,
                                            "group": c.get("name") or None})
                else:
                    rec.assistant_text(m.get("uuid"), text, ts.date().isoformat(), sid)
                    if text:
                        rec.last_reply[sid] = text
                    for b in m.get("content") or []:
                        if isinstance(b, dict) and b.get("type") == "tool_use":
                            rec.tools[b.get("name") or "?"] += 1
                            if RE_ARTEFACT_TOOL.search(b.get("name") or ""):
                                rec.note_artefact(sid, b.get("name") or "", b.get("input") or {}, b.get("id"))
                    # rough API-equivalent: whole prior conversation re-sent each turn,
                    # ~4 chars/token, no caching, excludes system prompt/files/tools
                    if row:
                        in_tok = context_chars / 4
                        out_tok = len(text) / 4
                        cc = (in_tok * row["input"] + out_tok * row["output"]) / 1e6
                        rec.chat_cost += cc
                        rec.cost_by_day[ts.date().isoformat()] += cc
            context_chars += len(text)
        if any_in_year:
            rec.session_meta[sid] = {"project": None, "title": c.get("name") or ""}
            if c.get("name"):
                titles.append(c["name"])
    setup = {"projects": 0, "projects_with_instructions": 0, "memories": False}
    projs = [p for p in data["projects"] if isinstance(p, dict)]
    setup["projects"] = len(projs)
    setup["projects_with_instructions"] = sum(
        1 for p in projs if (p.get("prompt_template") or "").strip())
    setup["memories"] = has_memory(data["memories"])
    return len(convs), titles, setup


SCAN_DIRS = (Path.home() / "Downloads", Path.home() / "Desktop")
# What each category in a member manifest is for. Only these are read; anything else
# in the manifest is listed as not needed.
MANIFEST_NEEDS = {
    "conversations": ("needed", "your chats; almost every card uses these"),
    "projects": ("optional", "counts Projects and custom instructions on the setup card"),
    "memories": ("optional", "shows whether memory is on, on the setup card"),
}


def zip_kinds(path):
    """Which of conversations/projects/memories a zip holds (empty if none or unreadable)."""
    try:
        with zipfile.ZipFile(path) as zf:
            return sorted({k for k in (_export_kind(n, top_level=True) for n in zf.namelist()) if k})
    except Exception:
        return []


def find_downloaded(filename, after, dirs):
    """Newest file in dirs that looks like `filename` (browsers add ' (1)' to repeats)
    and was saved after the manifest was created, so an old export isn't picked up."""
    stem, suffix = os.path.splitext(filename)
    best = None
    for d in dirs:
        if not d.exists():
            continue
        for f in d.glob(f"{stem}*{suffix}"):
            rest = f.stem[len(stem):]
            if rest and not re.fullmatch(r"\s*\(\d+\)|-\d+", rest):
                continue
            mt = f.stat().st_mtime
            if after and mt < after.timestamp():
                continue
            if best is None or mt > best[0]:
                best = (mt, f)
    return best[1] if best else None


def show_manifest(path, dirs=SCAN_DIRS):
    """Print the download links in a claude.ai member manifest, marked needed/optional,
    and which ones are already downloaded. Never fetches anything: the links need the
    user's claude.ai login, so the user opens them in their own browser."""
    path = Path(path).expanduser()
    with open(path, encoding="utf-8") as fh:
        man = json.load(fh)
    created = parse_ts(man.get("created_at"))
    dirs = tuple(dirs) + (path.parent,)
    print(f"Manifest: {path}")
    if created:
        expires = created + timedelta(hours=24)
        local = expires.astimezone()
        state = "EXPIRED" if expires < datetime.now(timezone.utc) else "expire"
        print(f"  Links {state} {local:%a %d %b %H:%M} (local time), 24h after the export "
              "was created. A link may also stop working once it has been used.")
    files = [f for f in man.get("data_files") or [] if isinstance(f, dict)]
    order = {"needed": 0, "optional": 1}
    files.sort(key=lambda f: order.get(MANIFEST_NEEDS.get(f.get("category"), ("skip",))[0], 2))
    downloaded = []
    for f in files:
        cat = f.get("category") or "?"
        need, why = MANIFEST_NEEDS.get(cat, ("not needed", "not used by the recap"))
        name = f.get("filename") or cat
        got = find_downloaded(name, created, dirs)
        print(f"  [{need}] {name}: {why}")
        if got:
            print(f"      downloaded: {got}")
            if need != "not needed":
                downloaded.append(got)
        elif need != "not needed":
            print(f"      open in your browser while signed in to claude.ai: {f.get('export_url')}")
    if downloaded:
        print("  Pass these to collect.py: " + " ".join(f"--export '{p}'" for p in downloaded))
    return downloaded


def scan_downloads(dirs=SCAN_DIRS):
    hits = []
    manifests = []
    for d in dirs:
        if not d.exists():
            continue
        for z in d.glob("*.zip"):
            kinds = zip_kinds(z)
            if kinds:
                hits.append((z.stat().st_mtime, str(z), kinds))
        for m in d.glob("member-manifest-*.json"):
            manifests.append((m.stat().st_mtime, m))
    if hits:
        print("Export zips found (newest first):")
        for _, p, kinds in sorted(hits, reverse=True):
            print(f"  {p}  ({', '.join(kinds)})")
    else:
        print("No export zips found.")
    for _, m in sorted(manifests, reverse=True):
        print()
        try:
            show_manifest(m, dirs)
        except Exception as exc:
            print(f"Could not read manifest {m}: {exc.__class__.__name__}")


# ---------------------------------------------------------------- aggregation
def active_time(events):
    total = timedelta()
    for ts_list in events.values():
        ts_list = sorted(ts_list)
        if not ts_list:
            continue
        total += BURST_CREDIT
        for a, b in zip(ts_list, ts_list[1:]):
            gap = b - a
            total += gap if gap <= IDLE_GAP else BURST_CREDIT
    return total


def longest_streak(days):
    if not days:
        return 0, None, None
    ds = sorted(days)
    best, cur, start, best_range = 1, 1, ds[0], (ds[0], ds[0])
    for a, b in zip(ds, ds[1:]):
        if (b - a).days == 1:
            cur += 1
        else:
            cur, start = 1, b
        if cur > best:
            best, best_range = cur, (start, b)
    return best, best_range[0].isoformat(), best_range[1].isoformat()


def prompt_features(t):
    return {
        "words": len(t.split()),
        "please": bool(RE_PLEASE.search(typed_text(t))),
        "thanks": bool(RE_THANKS.search(typed_text(t)) or RE_TA_ONLY.match(t)),
        "swear": bool(RE_SWEAR.search(typed_text(t))),
        "correction": bool(RE_CORRECT_START.search(t) or RE_CORRECT_ANY.search(t)),
        "challenge": bool(RE_CHALLENGE.search(t)),
        "question": "?" in t,
        "rubber": bool(RE_RUBBER.match(norm_short(t))),
    }


def era_metrics(prompts):
    n = len(prompts) or 1
    days = {p["ts"].date() for p in prompts}
    hours = Counter(p["ts"].hour for p in prompts)
    f = [prompt_features(p["text"]) for p in prompts]

    def rate(k):
        return round(sum(1 for x in f if x[k]) / n, 3)

    return {
        "prompts": len(prompts),
        "prompts_per_active_day": round(len(prompts) / max(len(days), 1), 1),
        "avg_prompt_words": round(sum(x["words"] for x in f) / n, 1),
        "please_rate": rate("please"), "thanks_rate": rate("thanks"), "swear_rate": rate("swear"),
        "correction_rate": rate("correction"), "challenge_rate": rate("challenge"),
        "question_rate": rate("question"), "rubber_stamp_rate": rate("rubber"),
        "peak_hour": hours.most_common(1)[0][0] if hours else None,
        "code_share": round(sum(1 for p in prompts if p["source"] == "code") / n, 3),
    }


def eras(prompts, prefer_chat=True):
    """Compare the first and last few active months. Returns None if there isn't enough spread."""
    months = sorted({(p["ts"].year, p["ts"].month) for p in prompts})
    if len(months) < 4:
        return None
    k = 3 if len(months) >= 6 else 2
    early_m, late_m = set(months[:k]), set(months[-k:])
    early = [p for p in prompts if (p["ts"].year, p["ts"].month) in early_m]
    late = [p for p in prompts if (p["ts"].year, p["ts"].month) in late_m]
    # Behaviour is compared on one source when possible, so a new tool showing up
    # (or Claude Code's 30-day log limit) doesn't masquerade as you changing.
    ce = [p for p in early if p["source"] == "chat"]
    cl = [p for p in late if p["source"] == "chat"]
    basis, be, bl = "all sources", early, late
    if prefer_chat and len(ce) >= 30 and len(cl) >= 30:
        basis, be, bl = "Claude app chats", ce, cl
    if len(be) < 20 or len(bl) < 20:
        return None

    def label(ms):
        ms = sorted(ms)
        a = datetime(ms[0][0], ms[0][1], 1).strftime("%b")
        b = datetime(ms[-1][0], ms[-1][1], 1).strftime("%b")
        return a if a == b else f"{a}–{b}"

    e, l_ = era_metrics(be), era_metrics(bl)
    e["code_share"] = era_metrics(early)["code_share"]
    l_["code_share"] = era_metrics(late)["code_share"]
    return {"basis": basis, "early": dict(e, label=label(early_m)), "late": dict(l_, label=label(late_m)),
            "_early_months": early_m, "_late_months": late_m}


def opening_ask(text):
    t = RE_FILLER.sub("", text.strip().lower(), count=1)
    m = re.match(r"[a-z']+", t)
    return TASK_VERBS.get(m.group(0)) if m else None


def is_frustrated(text):
    return bool(RE_SWEAR.search(text) or RE_CORRECT_START.search(text) or RE_CORRECT_ANY.search(text))


RE_LIST_LINE = re.compile(r"(?m)^\s*(\d+[.)]|[-*•])\s+\S")
RE_EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")
RE_SHORT_WORD = re.compile(r"^[a-z][a-z' ]*$")


RE_OPENER_JUNK = re.compile(r"\d|[/@#_:.\\]|^[a-z]+-[a-z0-9]+$|^https?|^[a-z]$(?<!^a)(?<!^i)", re.I)


def clean_openers(openers, names):
    """Top openers without names or junk. A three-word opener replaces its two-word start
    when it covers most of its uses ("can you please" over "can you")."""
    ok = {k: v for k, v in openers.items() if v >= 10
          and not any(w in names or RE_OPENER_JUNK.search(w) for w in k.split())}
    out = []
    for k, v in sorted(ok.items(), key=lambda kv: -kv[1]):
        if len(k.split()) == 3:
            continue
        longer = max(((k3, v3) for k3, v3 in ok.items() if k3.startswith(k + " ")),
                     key=lambda kv: kv[1], default=None)
        out.append({"name": longer[0], "count": longer[1]} if longer and longer[1] >= 0.6 * v
                   else {"name": k, "count": v})
        if len(out) == 3:
            break
    return out


def proper_nouns(texts):
    """Words the person writes with a capital letter mid-sentence most of the time:
    names of people, products, teams and places. Used to keep them out of openers."""
    cap, low = Counter(), Counter()
    for t in texts:
        for sent in re.split(r"[.!?\n]+", t):
            words = re.findall(r"[A-Za-z][A-Za-z']*", sent)
            for w in words[1:]:                      # the first word is capitalised anyway
                (cap if w[0].isupper() else low)[w.lower()] += 1
    return {w for w, c in cap.items() if w not in ("i", "i'm", "i've", "i'll", "i'd")
            and c >= 2 and c / (c + low[w]) >= 0.5}


def communication_style(prompts, private=()):
    """How the person writes to Claude, measured on what they typed (pasted text and code
    blocks removed). Counts and shares only; the short-reply list holds replies of one
    or two words used at least 3 times ("post", "next"), never longer prompt text."""
    n = len(prompts)
    if not n:
        return None
    lengths, short, long_, quest, lists, links, pastes, emoji, lower = [], 0, 0, 0, 0, 0, 0, 0, 0
    replies, openers = Counter(), Counter()
    typed_all = [typed_text(p["text"]) for p in prompts]
    names = proper_nouns(typed_all) | {w for n in private if n for w in re.findall(r"[a-z']+", n.lower())}
    longest = None   # biggest single message, pastes included: the context-dump champion
    for p in prompts:
        t = p["text"]
        total = len(t.split())
        if longest is None or total > longest[0]:
            longest = (total, p)
        typed = typed_text(t).strip()
        # Favourite way to start: the first two and three words, as typed. Anything with a
        # name, ticket, number, path or link in it is dropped below.
        ow = typed.lower().split()[:3]
        ow = [w.strip(",;!?\"'()[]") for w in ow]
        if len(typed.split()) >= 4 and all(ow):
            openers[" ".join(ow[:2])] += 1
            openers[" ".join(ow[:3])] += 1
        w = len(typed.split())
        lengths.append(w)
        short += w <= 3
        long_ += w >= 80
        quest += "?" in typed
        lists += bool(RE_LIST_LINE.search(typed))
        links += "http" in typed
        pastes += bool(RE_PASTED.search(t))
        emoji += bool(RE_EMOJI.search(typed))
        lower += bool(typed[:1].islower())
        ns = norm_short(typed)
        if 1 <= len(ns.split()) <= 2 and RE_SHORT_WORD.match(ns):
            replies[ns] += 1
    lengths.sort()
    r = lambda x: round(x / n, 3)
    return {"avg_words": round(sum(lengths) / n, 1), "median_words": lengths[n // 2],
            "short_share": r(short), "long_share": r(long_), "question_share": r(quest),
            "list_share": r(lists), "link_share": r(links), "paste_share": r(pastes),
            "emoji_share": r(emoji), "lowercase_share": r(lower),
            "top_short_replies": [{"name": k, "count": v} for k, v in replies.most_common(3) if v >= 3],
            "top_openers": clean_openers(openers, names),
            "longest_prompt": {"words": longest[0], "month": longest[1]["ts"].strftime("%b"),
                               "source": longest[1]["source"]} if longest else None}


def nemesis_candidates(prompts):
    groups = defaultdict(lambda: [0, 0])
    for p in prompts:
        g = p.get("group")
        if not g:
            continue
        groups[g][0] += 1
        if is_frustrated(p["text"]):
            groups[g][1] += 1
    rows = [{"name": g, "prompts": n, "frustrated": f, "rate": round(f / n, 3)}
            for g, (n, f) in groups.items() if n >= 8 and f >= 3]
    rows.sort(key=lambda r: (r["frustrated"], r["rate"]), reverse=True)
    return rows[:3]


def top(counter, n=5):
    return [{"name": k, "count": v} for k, v in counter.most_common(n)]


# A project is split into areas when it's big enough for a breakdown to say something.
SPLIT_MIN_PROMPTS = 100
SPLIT_MIN_SHARE = 0.2       # of all Claude Code prompts
SPLIT_MIN_SESSIONS = 4
SPLIT_MAX_PROJECTS = 3
SPLIT_MAX_SESSIONS = 200


def project_sessions(rec, prompts, projects):
    """Sessions of each big Claude Code project, with title, prompt count, the folder the
    session started in and the folders of files it touched, so the insights step can
    group them into areas (monoliths and monorepos hold many projects in one repo).
    Holds names only, no prompt text."""
    code_total = sum(1 for p in prompts if p["source"] == "code") or 1
    per_session = Counter(p["session"] for p in prompts if p["source"] == "code")
    out = []
    for name, n in projects.most_common():
        if len(out) >= SPLIT_MAX_PROJECTS:
            break
        if n < SPLIT_MIN_PROMPTS or n / code_total < SPLIT_MIN_SHARE:
            continue
        sids = [sid for sid in per_session if rec.session_meta.get(sid, {}).get("project") == name]
        if len(sids) < SPLIT_MIN_SESSIONS:
            continue
        sids.sort(key=lambda sid: -per_session[sid])
        rows = []
        for sid in sids[:SPLIT_MAX_SESSIONS]:
            meta = rec.session_meta.get(sid, {})
            # Stable id from the session's own id, so a re-run doesn't reshuffle the
            # session ids that insights.json groups into areas.
            sid_hash = hashlib.sha1(str(sid[1]).encode("utf-8")).hexdigest()[:6]
            rows.append({"id": f"s{sid_hash}", "title": rec.code_titles.get(sid) or "",
                         "prompts": per_session[sid], "subdir": meta.get("subdir") or "",
                         "dirs": [d for d, _ in rec.session_dirs[sid].most_common(3)]})
        out.append({"project": name, "prompts": n, "sessions": rows,
                    "untracked_prompts": n - sum(r["prompts"] for r in rows)})
    return out


def build_stats(rec, setup_code, setup_chat, chat_count, code_files, chat_model, pricing):
    prompts = rec.prompts
    prompts.sort(key=lambda p: p["ts"])
    days = Counter(p["ts"].date() for p in prompts)
    hours = Counter(p["ts"].hour for p in prompts)
    weekdays = Counter(p["ts"].strftime("%A") for p in prompts)
    months = Counter(p["ts"].strftime("%b") for p in prompts)
    sessions = {p["session"] for p in prompts}
    projects = Counter(p["project"] for p in prompts if p.get("project"))

    per_session = Counter(p["session"] for p in prompts)
    # Longest app chats. The page never shows these titles: insights give each a generic
    # label by id (stable across re-runs), and unlabelled chats are left off the page.
    top_chats = []
    chat_sessions = [(sid, n) for sid, n in per_session.most_common()
                     if sid[0] == "chat" and rec.session_meta.get(sid, {}).get("title")]
    for sid, n in chat_sessions[:5]:
        cid = "c" + hashlib.sha1(str(sid[1]).encode("utf-8")).hexdigest()[:6]
        top_chats.append({"id": cid, "name": rec.session_meta[sid]["title"], "count": n})

    # session lengths
    longest = None
    for sid, ts_list in rec.session_events.items():
        if sid not in sessions:
            continue
        dur = active_time({sid: ts_list})
        if longest is None or dur > longest[1]:
            longest = (sid, dur, min(ts_list))

    # Claude's side of the scoreboard only exists where session logs survive, so your side
    # is counted over the same stretch: app chats all year, Claude Code from detail_from.
    win = {"sorry": 0, "nice": 0, "swears": 0, "corrections": 0}
    def in_window(p):
        return p["source"] != "code" or not rec.detail_from or p["ts"].date().isoformat() >= rec.detail_from
    sorry = 0
    please = thanks = swears = corrections = rubber = challenges = actually = questions = 0
    words_typed = 0
    word_counter = Counter()
    swear_words = Counter()
    prev_session = None
    for p in prompts:
        t = p["text"]
        words_typed += len(t.split())
        typed = typed_text(t)
        w_ = in_window(p)
        if p["session"] in rec.self_sessions:   # talking about the recap, not real manners
            typed = ""
        if RE_PLEASE.search(typed):
            please += 1
            win["nice"] += w_
        if RE_THANKS.search(typed) or (typed and RE_TA_ONLY.match(t)):
            thanks += 1
            win["nice"] += w_
        if RE_SORRY.search(typed):
            sorry += 1
            win["sorry"] += w_
        sw = [m.group(0).lower() for m in RE_SWEAR.finditer(typed)]
        if sw:
            swears += 1
            swear_words.update(sw)
            win["swears"] += w_
        if RE_CORRECT_START.search(t) or RE_CORRECT_ANY.search(t):
            corrections += 1
            win["corrections"] += w_
        # a rubber stamp is a bare "yes/do it" reply inside an ongoing session
        if p["session"] == prev_session and RE_RUBBER.match(norm_short(t)):
            rubber += 1
        if RE_CHALLENGE.search(t):
            challenges += 1
        actually += len(RE_ACTUALLY.findall(t))
        if "?" in t:
            questions += 1
        for w in RE_WORD.findall(t.lower()):
            w = w.strip("'-")
            if len(w) >= 4 and w not in STOPWORDS:
                word_counter[w] += 1
        prev_session = p["session"]

    asks = Counter(a for a in (opening_ask(p["text"]) for p in prompts) if a)
    after_midnight = sum(1 for p in prompts if p["ts"].hour < 4)
    weekend = sum(1 for p in prompts if p["ts"].weekday() >= 5)
    holidays = {"christmas_day": sum(1 for p in prompts if (p["ts"].month, p["ts"].day) == (12, 25)),
                "new_years_day": sum(1 for p in prompts if (p["ts"].month, p["ts"].day) == (1, 1))}

    comms = sum(1 for p in prompts if RE_COMMS.search(p["text"]))
    strategy = sum(1 for p in prompts if RE_STRATEGY.search(p["text"]))
    people = sum(1 for p in prompts if RE_PEOPLE.search(p["text"]))
    we_words = sum(len(RE_WE.findall(p["text"])) for p in prompts)
    i_words = sum(len(RE_I.findall(p["text"])) for p in prompts)
    hands_on_asks = sum(v for k, v in asks.items() if k in ("Fix", "Debug", "Build", "Add", "Refactor", "Implement",
                                                              "Test", "Run", "Install", "Set up", "Update", "Change"))

    n = len(prompts) or 1
    streak, s_from, s_to = longest_streak(list(days))
    busiest = days.most_common(1)[0] if days else None
    total_tools = sum(rec.tools.values()) or 1

    def ratio(names):
        return round(sum(rec.tools.get(x, 0) for x in names) / total_tools, 3)

    ev = eras(prompts, prefer_chat=not rec.history_used)
    evolution = None
    if ev:
        evolution = {k: v for k, v in ev.items() if not k.startswith("_")}
    firsts = []
    # Only count something as a "first" if it arrived well after you started this year;
    # things you used from day one aren't milestones.
    year_start = datetime(rec.year, 1, 1, tzinfo=rec.tz) + timedelta(days=14)
    if prompts:
        year_start = max(year_start, prompts[0]["ts"] + timedelta(days=30))
    # If Claude Code's logs were pruned, anything "first seen" right at the start of the
    # surviving logs is an artefact of the cut-off, not a real first.
    cc = rec.coverage.get("Claude Code")
    cutoff = None
    if cc and cc["first"] and cc["first"][5:10] > "01-31":
        cutoff = datetime.fromisoformat(cc["first"]) + timedelta(days=2)
    for label, ts_ in sorted(rec.firsts.items(), key=lambda kv: kv[1]):
        kind, _, nm = label.partition(":")
        if cutoff and ts_ <= cutoff:
            continue
        if ts_ > year_start and kind in ("model", "skill", "source"):
            firsts.append({"kind": kind, "name": nm, "date": ts_.date().isoformat()})
    if evolution is not None or firsts:
        evolution = evolution or {}
        evolution["firsts"] = firsts[:12]

    for sid in rec.self_sessions:
        rec.claude_swears -= rec.swears_by_sid.pop(sid, 0)
        rec.phrases.subtract(rec.phrases_by_sid.pop(sid, Counter()))
    rec.phrases = +rec.phrases
    cost_total = rec.cost + rec.chat_cost
    big_day = max(rec.cost_by_day.items(), key=lambda kv: kv[1]) if rec.cost_by_day else None
    # Claude's side (replies, tools, models, cost) comes from session logs. When those don't
    # reach back to the start of the year, the page shows shares and the last 30 days.
    full_year = not rec.detail_from or rec.detail_from[5:10] <= "01-31"
    last30 = None
    if rec.cost_by_day:
        end = date.fromisoformat(max(rec.cost_by_day))
        start = end - timedelta(days=29)
        usd = sum(v for d, v in rec.cost_by_day.items() if start <= date.fromisoformat(d) <= end)
        last30 = {"usd": round(usd, 2), "from": start.isoformat(), "to": end.isoformat()}
    first = prompts[0]["ts"] if prompts else None

    if not prompts:
        tier = "none"
    elif len(prompts) < TIER_LIGHT_PROMPTS or len(days) < TIER_LIGHT_DAYS:
        tier = "light"
    elif len(prompts) < TIER_FULL_PROMPTS:
        tier = "medium"
    else:
        tier = "full"

    return {
        "year": rec.year,
        "data_tier": tier,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "timezone": str(rec.tz),
        "sources": {
            "claude_code": {"files_scanned": code_files,
                            "prompts": sum(1 for p in prompts if p["source"] == "code")},
            "claude_app": {"conversations_in_export": chat_count,
                           "prompts": sum(1 for p in prompts if p["source"] == "chat")},
            "coverage": rec.coverage,
        },
        "days_active": len(days),
        "hours_active": round(active_time({k: v for k, v in rec.session_events.items()
                                           if k in sessions}).total_seconds() / 3600, 1),
        "sessions": len(sessions),
        "sessions_by_source": {
            "code": sum(1 for s in sessions if s[0] == "code"),
            "chat": sum(1 for s in sessions if s[0] == "chat")},
        "prompts": len(prompts),
        "words_typed": words_typed,
        "claude_words": rec.assistant_words,
        "questions_asked": questions,
        "first_prompt_at": first.isoformat() if first else None,
        "longest_streak": {"days": streak, "from": s_from, "to": s_to},
        "busiest_day": {"date": busiest[0].isoformat(), "prompts": busiest[1]} if busiest else None,
        "longest_session": {"hours": round(longest[1].total_seconds() / 3600, 1),
                            "date": longest[2].date().isoformat(),
                            "source": longest[0][0]} if longest else None,
        "by_hour": [hours.get(h, 0) for h in range(24)],
        "by_weekday": {d: weekdays.get(d, 0) for d in
                       ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]},
        "by_month": {m: months.get(m, 0) for m in
                     ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]},
        "peak_hour": hours.most_common(1)[0][0] if hours else None,
        "top_projects": top(projects),
        "project_sessions": rec.cache_sessions(project_sessions(rec, prompts, projects)),
        "top_chats": top_chats,
        "top_words": top(word_counter, 10),
        "skills_used": top(rec.skills, 8),
        "commands_used": top(rec.commands, 8),
        "subagents_used": top(rec.subagents, 5),
        "mcp_servers": top(rec.mcp_servers, 5),
        "tools_used": top(rec.tools, 8),
        "tools_total": sum(rec.tools.values()),
        "detail_window": {"from": rec.detail_from, "full_year": full_year,
                          "history": rec.history_used},
        "tool_style": {"edit": ratio(["Edit", "Write", "MultiEdit", "NotebookEdit"]),
                       "read_search": ratio(["Read", "Grep", "Glob", "LS"]),
                       "shell": ratio(["Bash"]),
                       "web": ratio(["WebSearch", "WebFetch", "web_search", "web_fetch"]),
                       "delegation": ratio(["Task", "Agent"])},
        "models": top(rec.models, 6),
        "manners": {"please": please, "thanks": thanks, "swears": swears,
                    "please_rate": round(please / n, 3), "thanks_rate": round(thanks / n, 3),
                    "top_swear": swear_words.most_common(1)[0][0] if swear_words else None,
                    "swear_words": [{"name": k, "count": v} for k, v in
                                    sorted(swear_words.items(), key=lambda kv: (-kv[1], -len(kv[0]), kv[0]))[:8]],
                    "swear_total": sum(swear_words.values()),   # every swear word, not just the top 8
                    "sorry": sorry},
        # Claude's side of the politeness scoreboard, from its replies
        "scoreboard_you": None if full_year else win,
        "claude_manners": {"apologies": rec.phrases.get("Sorry / I apologise", 0),
                           "swears": rec.claude_swears,
                           "compliments": sum(rec.phrases.get(k, 0) for k in
                                              ("Good catch", "Great question", "Perfect!"))},
        "pushback": {"corrections": corrections, "rubber_stamps": rubber,
                     "challenges": challenges, "actually": actually},
        "setup": {"claude_code": setup_code, "claude_app": setup_chat},
        "tokens": dict(rec.tokens),
        "api_cost_usd": {
            "total": round(cost_total, 2),
            "claude_code": round(rec.cost, 2),
            "claude_app_estimate": round(rec.chat_cost, 2),
            "chat_model_assumed": chat_model if rec.chat_cost else None,
            "biggest_day": {"date": big_day[0], "usd": round(big_day[1], 2)} if big_day else None,
            "full_year": full_year,
            "last_30_days": last30,
            "unpriced_models": dict(rec.unpriced_models),
            "pricing_as_of": pricing.get("as_of"),
        },
        "evolution": evolution,
        "top_asks": top(asks, 6),
        "habits": {"after_midnight": after_midnight, "weekend_prompts": weekend,
                   "weekend_share": round(weekend / n, 3), "interrupts": rec.interrupts,
                   **holidays},
        "nemesis_candidates": nemesis_candidates(prompts),
        "audience": "dev" if sum(1 for p in prompts if p["source"] == "code") >= 20 else "general",
        "wins": {"prs_opened": rec.wins["prs_opened"], "commits": rec.wins["commits"],
                 "test_runs": rec.wins["test_runs"], "files_created": len(rec.files_written),
                 "files_edited": len(rec.files_edited),
                 "files_shell": len(rec.files_shell),
                 "files_changed": len(rec.files_edited | rec.files_written | rec.files_shell),
                 "artefacts": len(rec.artefact_keys), "messages_drafted": comms},
        "work_signals": {
            "comms_rate": round(comms / n, 3),          # emails, messages, decks, updates
            "strategy_rate": round(strategy / n, 3),    # roadmaps, trade-offs, decisions
            "people_rate": round(people / n, 3),        # team, reports, hiring, feedback
            "hands_on_rate": round(hands_on_asks / n, 3),
            "we_share": round(we_words / max(we_words + i_words, 1), 3),
            "delegation": ratio(["Task", "Agent"]),     # share of tool calls handed to subagents
        },
        "claude_phrases": dict(rec.phrases.most_common()),
        "communication_style": communication_style(prompts, list(projects) + [rec.session_meta[s_].get("title") or "" for s_ in sessions if s_[0] == "chat"]),
        "laughs": sum(1 for x in rec.laughs if x[3] == "laugh"),
        "notes": rec.notes,
    }


def write_sample(rec, titles, out_path, seed):
    rnd = random.Random(seed)
    prompts = [p for p in rec.prompts if len(p["text"]) > 3]
    pick = prompts if len(prompts) <= SAMPLE_PROMPTS else rnd.sample(prompts, SAMPLE_PROMPTS)
    pick.sort(key=lambda p: p["ts"])
    first_of_session = {}
    for p in sorted(rec.prompts, key=lambda p: p["ts"]):
        first_of_session.setdefault(p["session"], p)
    openers = list(first_of_session.values())
    if len(openers) > 200:
        openers = rnd.sample(openers, 200)
    data = {
        "_warning": "Temporary. Contains prompt excerpts. Delete after writing insights.json.",
        "prompts": [{"source": p["source"], "month": p["ts"].strftime("%b"),
                     "text": p["text"][:SAMPLE_CHARS]} for p in pick],
        "session_openers": [{"source": p["source"], "project": p.get("project"),
                             "text": p["text"][:SAMPLE_CHARS]} for p in openers],
        "chat_titles": titles[:1000],
    }
    # Openers of untitled sessions in big projects, keyed by the same stable id as
    # stats.project_sessions, so areas can be grouped for sessions with no title.
    big = {r["project"]: {s_["id"] for s_ in r["sessions"] if not s_["title"]}
           for r in rec.project_sessions_cache or []}
    pso = {}
    for sid, p in first_of_session.items():
        if sid[0] != "code":
            continue
        ids = big.get(rec.session_meta.get(sid, {}).get("project"))
        if not ids:
            continue
        h = "s" + hashlib.sha1(str(sid[1]).encode("utf-8")).hexdigest()[:6]
        if h in ids:
            pso[h] = p["text"][:160]
    if pso:
        data["project_session_openers"] = pso
    # What made you laugh (or gasp): the end of Claude's reply, where the punchline
    # usually is, and your reaction. Laughs first, then surprises, most recent first.
    laughs = sorted((x for x in rec.laughs if x[4] not in rec.self_sessions),
                    key=lambda x: (x[3] != "laugh", -x[2].timestamp()))[:60]
    if laughs:
        data["laughs"] = [{"reaction": k, "claude": r[-400:], "you": t[:160], "month": ts.strftime("%b")}
                          for r, t, ts, k, _ in laughs]
    # The three biggest single messages, so the context-dump award can say what they were.
    biggest = sorted(rec.prompts, key=lambda p: -len(p["text"].split()))[:3]
    data["longest_prompts"] = [{"words": len(p["text"].split()), "month": p["ts"].strftime("%b"),
                                "start": p["text"][:300]} for p in biggest]
    frustrated = [p for p in rec.prompts if is_frustrated(p["text"])]
    if len(frustrated) > 60:
        frustrated = rnd.sample(frustrated, 60)
    data["frustrated_prompts"] = [{"where": p.get("group"), "text": p["text"][:200]} for p in frustrated]
    ev = eras(rec.prompts, prefer_chat=not rec.history_used)
    if ev:
        def era_sample(months):
            pool = [p for p in rec.prompts if (p["ts"].year, p["ts"].month) in months and len(p["text"]) > 3]
            pool = pool if len(pool) <= 100 else rnd.sample(pool, 100)
            return [{"source": p["source"], "text": p["text"][:SAMPLE_CHARS]} for p in pool]
        data["early_era"] = {"label": ev["early"]["label"], "prompts": era_sample(ev["_early_months"])}
        data["late_era"] = {"label": ev["late"]["label"], "prompts": era_sample(ev["_late_months"])}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", help="output directory for stats.json")
    ap.add_argument("--year", type=int, default=datetime.now().year)
    ap.add_argument("--export", action="append", help="claude.ai export zip/folder/conversations.json")
    ap.add_argument("--claude-dir", action="append", help="extra Claude Code config dir")
    ap.add_argument("--no-claude-code", action="store_true")
    ap.add_argument("--tz", help="IANA timezone, e.g. Europe/London (default: system)")
    ap.add_argument("--chat-model", help="model to price app chats at (default from pricing.json)")
    ap.add_argument("--no-sample", action="store_true", help="don't write the prompt sample")
    ap.add_argument("--sample-path", help="where to write the prompt sample (default: temp dir)")
    ap.add_argument("--scan-downloads", action="store_true",
                    help="list claude.ai export zips and member manifests in ~/Downloads and ~/Desktop")
    ap.add_argument("--manifest", help="show the download links in a claude.ai member manifest")
    a = ap.parse_args()

    if a.scan_downloads:
        scan_downloads()
        return
    if a.manifest:
        show_manifest(a.manifest)
        return
    if not a.out:
        ap.error("--out is required")

    if a.tz:
        if ZoneInfo is None:
            ap.error("--tz needs Python 3.9+")
        tz = ZoneInfo(a.tz)
    else:
        tz = datetime.now().astimezone().tzinfo

    pricing = load_pricing()
    chat_model = a.chat_model or pricing.get("default_chat_model", "opus-5-5")
    rec = Recorder(tz, a.year)
    rec._cwds = set()

    code_files = 0
    setup_code = None
    if not a.no_claude_code:
        dirs = claude_dirs(a.claude_dir)
        for d in dirs:
            code_files += read_claude_code(rec, d, pricing)
        logs = rec.coverage.get("Claude Code")
        rec.detail_from = logs["first"][:10] if logs and logs["first"] else None
        hp, hc, hs = [], Counter(), set()
        for d in dirs:
            p_, c_, s_ = read_history(rec, d)
            hp += p_; hc.update(c_); hs |= s_
        apply_history(rec, hp, hc, hs)
        # Setup is checked after history, so projects from the whole year are searched
        # for skills and commands, not just the ones in surviving session logs.
        cwds = {str(x) for x in rec._cwds or []} | {str(m["root"]) for m in rec.session_meta.values()
                                                 if isinstance(m, dict) and m.get("root")}
        for d in dirs:
            s = claude_code_setup(d, cwds)
            setup_code = s if setup_code is None else setup_code
        if code_files == 0:
            rec.notes.append("No Claude Code logs found.")

    chat_count, titles, setup_chat = 0, [], None
    if a.export:
        # Merge first, so split zips (conversations / projects / memories) count as one export.
        merged = merge_exports(a.export, rec.notes)
        if any(merged.values()):
            try:
                chat_count, titles, setup_chat = read_chat_export(rec, merged, pricing, chat_model)
            except Exception as exc:
                rec.notes.append(f"Could not read the export: {exc.__class__.__name__}")
            if not merged["conversations"]:
                rec.notes.append("The export had no conversations, so app chats are not included.")
    if not a.export:
        rec.notes.append("No claude.ai export provided, so app chats are not included.")

    cc = rec.coverage.get("Claude Code")
    if rec.detail_from and rec.detail_from[5:10] > "01-31":
        if rec.history_used:
            rec.notes.append(
                f"Your Claude Code prompts come from its prompt history (from {cc['first'][:10]}). "
                f"Claude's replies, tools and cost come from session logs, which only go back to "
                f"{rec.detail_from} (Claude Code deletes old logs), so those cards cover that "
                "period. Cost adds up everything found, so the real total is higher.")
        else:
            rec.notes.append(
                f"Claude Code logs only go back to {rec.detail_from}. Claude Code deletes old "
                "transcripts (about 30 days by default), so earlier work isn't counted.")

    stats = build_stats(rec, setup_code, setup_chat, chat_count, code_files, chat_model, pricing)
    out = Path(a.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "stats.json", "w", encoding="utf-8") as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)
    print(f"stats: {out / 'stats.json'}")

    if stats["data_tier"] in ("none", "light"):
        print(f"data tier: {stats['data_tier']} - too little data for themes, personality or other "
              "inferred insights. No sample written; render without --insights.")
    elif not a.no_sample and rec.prompts:
        sp = Path(a.sample_path) if a.sample_path else Path(tempfile.gettempdir()) / f"wrapped-sample-{os.getpid()}.json"
        write_sample(rec, titles, sp, seed=a.year)
        print(f"sample: {sp}")
    print(f"tier={stats['data_tier']} prompts={stats['prompts']} sessions={stats['sessions']} days={stats['days_active']} "
          f"hours={stats['hours_active']} cost=${stats['api_cost_usd']['total']}")
    for n_ in rec.notes:
        print("note:", n_)


if __name__ == "__main__":
    main()
