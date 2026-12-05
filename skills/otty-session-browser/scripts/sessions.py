#!/usr/bin/env python3
"""Index Claude Code sessions in ~/.claude/projects for the Otty "Claude" details view.

  sessions.py list [--all] [DIR]   tab-separated rows for fzf: id, launch dir, display
                                   env CH_DAYS=N   only sessions active in the last N days
                                   env FZF_QUERY   keep sessions whose title, projects, tags or prompts
                                                   contain every word of the query (any case);
                                                   a word "#xx" keeps sessions with a tag starting
                                                   with xx ("#" alone: any tag) across all folders
                                   env CH_LIVE="ID ID …"  mark those sessions as running
  sessions.py preview ID [QUERY]   human-readable summary of one session (+ prompts matching QUERY)
  sessions.py cwd ID               print the session's launch directory
  sessions.py live                 read `otty pane list --json` on stdin, print "session-id<TAB>pane-id"
                                   for every pane a Claude session is running in (from Otty's hooks)
  sessions.py tags-list ID         rows for the tag picker: tag<TAB>display (the session's own tags first,
                                   newest first)
  sessions.py tags-toggle ID TAG…  add each TAG to the session, or remove it if it is already there
  sessions.py tags-add ID TAG…     add each TAG to the session (already there: left as is)
  sessions.py tags-colors TAG      rows for the colour picker: name<TAB>sample in that colour
  sessions.py tags-setcolor TAG NAME  give TAG a colour (NAME "auto" goes back to the default)

Tags live in ~/.local/share/otty-session-browser/tags.json (env CH_TAGS_FILE overrides), apart from
the code and the cache, so reinstalling or uninstalling the view keeps them:
  {"sessions": {"<session id>": ["research", …]}, "colors": {"research": "blue" | 0-255}}
A tag without a colour gets a stable one from a palette. A tagged session's title is drawn in the colour
of its first tag.

A session's projects come from where it actually worked — files it read or edited, folders it cd'ed
into — mapped to their git repo (or a folder under Downloads/Desktop/Documents/iCloud/~). So a session
launched from ~ is still listed under the repo it worked in. The resume command keeps using the launch
directory, because that is where `claude --resume` looks sessions up.

Results are cached per file (keyed by mtime + size) in ~/.cache/otty-session-browser.
"""
import json
import os
import re
import sys
import time
import unicodedata
import zlib

PROJECTS = os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR", "~/.claude")) + "/projects"
CACHE_DIR = os.path.expanduser(os.environ.get("CH_CACHE_DIR") or "~/.cache/otty-session-browser")
CACHE = os.path.join(CACHE_DIR, "index.json")
VERSION = 5  # 5: projects, prompt texts for search
HOME = os.path.expanduser("~")
TAGS_FILE = os.path.expanduser(os.environ.get("CH_TAGS_FILE") or "~/.local/share/otty-session-browser/tags.json")
# 256-colour indexes that stay readable on light and dark themes.
PALETTE = [33, 166, 34, 127, 37, 136, 98, 160, 25, 94]
NAMED_COLORS = {"red": 160, "orange": 166, "yellow": 136, "green": 34, "teal": 37, "cyan": 44, "blue": 33,
                "navy": 25, "purple": 98, "magenta": 127, "pink": 205, "brown": 94, "gray": 245, "grey": 245}
COLOR_NAMES_ZH = {"red": "红", "orange": "橙", "yellow": "黄", "green": "绿", "teal": "青绿", "cyan": "青",
                  "blue": "蓝", "navy": "深蓝", "purple": "紫", "magenta": "洋红", "pink": "粉", "brown": "棕",
                  "gray": "灰"}

LANG = "zh" if os.environ.get("CH_LANG") == "zh" else "en"
STR = {
    "zh": {"min": "{}分钟前", "hour": "{}小时前", "day": "{}天前", "notfound": "找不到这个会话",
           "untitled": "(无标题)", "dir": "目录", "time": "时间", "prompts": "提问", "unit": " 条",
           "proj": "项目", "tags": "标签", "first": "第一条", "recent": "最近的提问", "match": "匹配的提问",
           "auto": "自动（默认配色）", "sample": "示例标题",
           "live": "运行中", "w": 9},
    "en": {"min": "{}m ago", "hour": "{}h ago", "day": "{}d ago", "notfound": "Session not found",
           "untitled": "(untitled)", "dir": "Dir ", "time": "Time", "prompts": "Prompts", "unit": "",
           "proj": "Proj", "tags": "Tags", "first": "First prompt", "recent": "Recent prompts",
           "match": "Matching prompts", "auto": "auto (default palette)", "sample": "Sample title",
           "live": "running", "w": 8},
}[LANG]

# ANSI colours for fzf (--ansi)
DIM, CYAN, YEL, MAG, GRN, RST = "\033[2m", "\033[36m", "\033[33m", "\033[35m", "\033[1;32m", "\033[0m"

PROMPT_CHARS = 1000      # per prompt kept for search
TEXT_BUDGET = 400_000    # per session kept for search

# ---------------------------------------------------------------- project inference

TOOL_PATH_RE = re.compile(
    rb'"name":"(Read|Edit|MultiEdit|Write|NotebookEdit|Grep|Glob)","input":\{[^{}]*?'
    rb'"(?:file_path|notebook_path|path)":"((?:[^"\\]|\\.)*)"')
BASH_RE = re.compile(rb'"name":"Bash","input":\{"command":"((?:[^"\\]|\\.){1,600})')
CD_RE = re.compile(r'(?:^|&&|;|\|\||\n)\s*cd\s+(?:"([^"]+)"|\'([^\']+)\'|([^\s;&|)]+))')
EDIT_TOOLS = {b"Edit", b"MultiEdit", b"Write", b"NotebookEdit"}
SKIP_TOP = {".claude", ".cache", ".local", ".npm", ".nvm", ".cargo", ".rustup", ".Trash", "Library"}
# Folders under ~ that hold projects rather than being one (checked before the generic ~/<name> rule).
CONTAINERS = [("Library", "Mobile Documents", "com~apple~CloudDocs"),
              ("Downloads",), ("Desktop",), ("Documents",), (".config",),
              ("projects",), ("Projects",), ("code",), ("src",), ("repos",), ("dev",), ("work",),
              ("Developer",), ("GitHub",)]
VOLUME_RE = re.compile(r"(/Volumes/[^/]+)/(.+)")
_roots = {}


def jstr(raw):
    try:
        return json.loads(b'"' + raw + b'"')
    except ValueError:  # cut inside an escape sequence
        return raw.decode("utf-8", "replace").replace('\\"', '"')


def split_base(path):
    """(base, parts below it) for paths under ~ or an external volume; (None, None) otherwise."""
    if path.startswith(HOME + "/"):
        return HOME, path[len(HOME) + 1:].split("/")
    m = VOLUME_RE.match(path)
    return (m.group(1), m.group(2).split("/")) if m else (None, None)


def git_root(d, base):
    while d.startswith(base + "/"):
        if os.path.exists(os.path.join(d, ".git")):
            return d
        d = os.path.dirname(d)
    return None


def container_root(base, parts, is_dir):
    for c in (CONTAINERS if base == HOME else []):
        n = len(c)
        if tuple(parts[:n]) == c:
            deep_enough = len(parts) >= (n + 1 if is_dir else n + 2)
            return os.path.join(base, *parts[: n + 1]) if deep_enough else os.path.join(base, *c)
    if base == HOME and parts[0] in SKIP_TOP:
        return None
    return os.path.join(base, parts[0]) if len(parts) >= (1 if is_dir else 2) else None


def project_of(path):
    """Map a path a session touched to the project it belongs to, or None for noise."""
    path = path.replace("$HOME", HOME)
    if path.startswith("~"):
        path = HOME + path[1:]
    path = os.path.normpath(path)
    base, parts = split_base(path)
    if not base:
        return None
    if path not in _roots:
        existing = path
        while existing != base and not os.path.isdir(existing):
            existing = os.path.dirname(existing)
        in_cloud = tuple(parts[:3]) == CONTAINERS[0]
        root = None
        if base != HOME or parts[0] not in SKIP_TOP or in_cloud:
            root = git_root(existing, base) or container_root(base, parts, os.path.isdir(path))
        _roots[path] = root
    return _roots[path]


def touched_paths(raw):
    """(path, weight) for every file/folder a tool_use line refers to."""
    for name, p in TOOL_PATH_RE.findall(raw):
        yield jstr(p), 3 if name in EDIT_TOOLS else 1
    for cmd in BASH_RE.findall(raw):
        for m in CD_RE.finditer(jstr(cmd)):
            yield next(g for g in m.groups() if g), 1


# ---------------------------------------------------------------- scanning + cache

def clean(text, limit=None):
    text = " ".join(str(text).split())
    if limit and len(text) > limit:
        text = text[: limit - 1] + "…"
    return text


def user_text(msg):
    """Return the typed prompt of a user record, or None for tool results / meta records."""
    content = (msg.get("message") or {}).get("content")
    if isinstance(content, list):
        parts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
        if not parts:
            return None  # tool_result etc.
        content = "\n".join(parts)
    if not isinstance(content, str):
        return None
    # Pasted text is still something the user sent: keep it, drop only the wrapper tags.
    s = re.sub(r"</?pasted_content\b[^>]*>", "", content).strip()
    if not s or s.startswith("<") or s.startswith("Caveat:") or s.startswith("[Request interrupted"):
        return None  # command wrappers, system reminders, interrupts
    return s


def scan(path):
    info = {"title": "", "custom": "", "first": "", "last": "", "prompts": 0,
            "cwd": "", "branch": "", "start": "", "end": "", "recent": [], "texts": [], "projects": []}
    weights, budget = {}, TEXT_BUDGET
    with open(path, "rb") as fh:
        for raw in fh:
            head = raw[:400]
            if head.startswith(b'{"type":"ai-title"'):
                try:
                    info["title"] = json.loads(raw).get("aiTitle", "") or info["title"]
                except ValueError:
                    pass
                continue
            if head.startswith(b'{"type":"custom-title"'):
                try:
                    info["custom"] = json.loads(raw).get("customTitle", "") or info["custom"]
                except ValueError:
                    pass
                continue
            if b'"tool_use"' in raw:
                for p, w in touched_paths(raw):
                    root = project_of(p)
                    if root:
                        weights[root] = weights.get(root, 0) + w
            if b'"type":"user"' not in head and b'"type":"assistant"' not in head:
                continue
            is_user = b'"type":"user"' in head
            # Assistant lines are only needed for cwd/timestamps; skip the big ones once known.
            if not is_user and info["cwd"] and len(raw) > 4000:
                continue
            try:
                o = json.loads(raw)
            except ValueError:
                continue
            if o.get("isSidechain"):
                continue
            ts = o.get("timestamp") or ""
            if ts:
                info["start"] = info["start"] or ts
                info["end"] = ts
            info["cwd"] = info["cwd"] or o.get("cwd") or ""  # launch dir: what --resume needs
            info["branch"] = o.get("gitBranch") or info["branch"]
            if is_user and not o.get("isMeta"):
                t = user_text(o)
                if t:
                    info["prompts"] += 1
                    info["first"] = info["first"] or clean(t, 300)
                    info["last"] = clean(t, 300)
                    info["recent"] = (info["recent"] + [clean(t, 400)])[-6:]
                    if budget > 0:
                        kept = clean(t, PROMPT_CHARS)
                        info["texts"].append(kept)
                        budget -= len(kept)
    total = sum(weights.values())
    ranked = sorted(weights.items(), key=lambda kv: -kv[1])
    info["projects"] = [r for r, w in ranked[:5] if w >= 0.15 * total]
    return info


def load_index():
    try:
        with open(CACHE) as fh:
            data = json.load(fh)
        if data.get("version") == VERSION:
            return data["files"]
    except (OSError, ValueError, KeyError):
        pass
    return {}


def build_index():
    cache = load_index()
    fresh = {}
    changed = False
    try:
        projects = os.listdir(PROJECTS)
    except OSError:
        projects = []
    for proj in projects:
        pdir = os.path.join(PROJECTS, proj)
        try:
            names = os.listdir(pdir)
        except OSError:
            continue
        for name in names:
            if not name.endswith(".jsonl"):
                continue
            path = os.path.join(pdir, name)
            try:
                st = os.stat(path)
            except OSError:
                continue
            key = f"{st.st_mtime_ns}:{st.st_size}"
            old = cache.get(path)
            if old and old.get("key") == key:
                fresh[path] = old
                continue
            try:
                info = scan(path)
            except OSError:
                continue
            info.update(key=key, id=name[:-6], mtime=st.st_mtime)
            fresh[path] = info
            changed = True
    if changed or len(fresh) != len(cache):
        # Several panels (one per folder) may rebuild at once: each writes its own temp file, and a
        # failed cache write only costs a rescan next time — it must never empty the list.
        tmp = f"{CACHE}.{os.getpid()}.tmp"
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            with open(tmp, "w") as fh:
                json.dump({"version": VERSION, "files": fresh}, fh, ensure_ascii=False)
            os.replace(tmp, CACHE)
        except OSError:
            try:
                os.remove(tmp)
            except OSError:
                pass
    return [s for s in fresh.values() if s["prompts"] > 0]


# ---------------------------------------------------------------- tags

def load_tags():
    try:
        with open(TAGS_FILE) as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("sessions", {})
    data.setdefault("colors", {})
    return data


def save_tags(data):
    os.makedirs(os.path.dirname(TAGS_FILE), exist_ok=True)
    tmp = f"{TAGS_FILE}.{os.getpid()}.tmp"
    with open(tmp, "w") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, TAGS_FILE)


def norm_tag(tag):
    return "-".join(tag.strip().lstrip("#").lower().split())


def tag_color(tag, colors):
    c = colors.get(tag)
    if isinstance(c, int) or (isinstance(c, str) and c.isdigit()):
        return int(c) % 256
    if isinstance(c, str) and c.lower() in NAMED_COLORS:
        return NAMED_COLORS[c.lower()]
    return PALETTE[zlib.crc32(tag.encode()) % len(PALETTE)]


def paint(text, n):
    return f"\033[38;5;{n}m{text}\033[0m"


def tag_label(tag, colors):
    return paint("#" + tag, tag_color(tag, colors))


def split_query(text):
    """(tag prefixes from "#xx" words, plain words)."""
    words = query_words(text)
    return [w[1:] for w in words if w.startswith("#")], [w for w in words if not w.startswith("#")]


def cmd_tags_list(args):
    sid = args[0] if args else ""
    data = load_tags()
    mine = data["sessions"].get(sid, [])
    counts = {t: 0 for t in data["colors"]}  # a recoloured tag stays listed even when nothing uses it
    for tags in data["sessions"].values():
        for t in tags:
            counts[t] = counts.get(t, 0) + 1
    newest_first = {t: i for i, t in enumerate(reversed(mine))}
    for t in sorted(counts, key=lambda t: (t not in mine, newest_first.get(t, 0), -counts[t], t)):
        mark = f"{GRN}✓{RST}" if t in mine else " "
        print(f"{t}\t{mark} {tag_label(t, data['colors'])} {DIM}{counts[t]}{RST}")


def cmd_tags_colors(args):
    tag = norm_tag(args[0]) if args else ""
    current = load_tags()["colors"].get(tag)
    names = [n for n in NAMED_COLORS if n != "grey"]
    print(f"auto\t{' ' if current else '✓'} {STR['auto']}")
    for name in names:
        label = f"{COLOR_NAMES_ZH[name]} {name}" if LANG == "zh" else name
        mark = "✓" if current == name else " "
        print(f"{name}\t{mark} {paint(pad(label, 12), NAMED_COLORS[name])} {paint(STR['sample'], NAMED_COLORS[name])}")


def cmd_tags_setcolor(args):
    if len(args) < 2:
        return
    tag, name = norm_tag(args[0]), args[1].strip().lower()
    data = load_tags()
    if name == "auto":
        data["colors"].pop(tag, None)
    elif name in NAMED_COLORS or name.isdigit():
        data["colors"][tag] = int(name) if name.isdigit() else name
    else:
        return
    save_tags(data)


def cmd_tags_toggle(args, add_only=False):
    if len(args) < 2:
        return
    sid, wanted = args[0], [norm_tag(t) for t in args[1:]]
    data = load_tags()
    tags = list(data["sessions"].get(sid, []))
    for t in wanted:
        if not t:
            continue
        if t in tags:
            if not add_only:
                tags.remove(t)
        else:
            tags.append(t)
    if tags:
        data["sessions"][sid] = tags
    else:
        data["sessions"].pop(sid, None)
    save_tags(data)


# ---------------------------------------------------------------- output

def ago(mtime):
    d = time.time() - mtime
    if d < 3600:
        return STR["min"].format(max(1, int(d // 60)))
    if d < 86400:
        return STR["hour"].format(int(d // 3600))
    if d < 86400 * 30:
        return STR["day"].format(int(d // 86400))
    return time.strftime("%Y-%m-%d", time.localtime(mtime))


def width(s):
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def pad(s, n):
    return s + " " * max(0, n - width(s))


def short_path(p):
    return "~" + p[len(HOME):] if p.startswith(HOME) else p


def under(path, root):
    root = root.rstrip("/") or "/"
    return path == root or path.startswith(root + "/")


def query_words(text):
    return [w for w in (text or "").lower().split() if w]


def main_project(s):
    if s.get("projects"):
        return s["projects"][0]
    cwd = s["cwd"].rstrip("/")
    return "" if cwd == HOME else cwd


def belongs_here(s, root):
    """Launched in ROOT, worked in ROOT, or ROOT is a folder inside a repo the session worked in."""
    cwd = s["cwd"]
    if under(cwd, root) or under(os.path.realpath(cwd), root):
        return True
    return any(under(p, root) or (under(root, p) and os.path.exists(os.path.join(p, ".git")))
               for p in s.get("projects", []))


def matches(s, words, tags=()):
    hay = " ".join([s["custom"], s["title"], s["cwd"], " ".join(s.get("projects", [])), " ".join(tags)]
                   + s.get("texts", [])).lower()
    return all(w in hay for w in words)


def has_tags(tags, prefixes):
    return all(any(t.startswith(p) for t in tags) for p in prefixes)


def cmd_list(args):
    show_all = "--all" in args
    rest = [a for a in args if a != "--all"]
    root = os.path.realpath(rest[0]).rstrip("/") if rest else ""
    # CH_DAYS=N keeps sessions whose last activity (file mtime) is within N days; empty/0 = no limit.
    try:
        days = float(os.environ.get("CH_DAYS") or 0)
    except ValueError:
        days = 0
    cutoff = time.time() - days * 86400 if days > 0 else 0
    live = set(os.environ.get("CH_LIVE", "").split())
    tag_prefixes, words = split_query(os.environ.get("FZF_QUERY"))
    if tag_prefixes:
        show_all = True  # tags gather sessions across folders
    tag_data = load_tags()
    rows = sorted(build_index(), key=lambda s: s["mtime"], reverse=True)
    for s in rows:
        if s["mtime"] < cutoff:
            break  # newest first
        tags = tag_data["sessions"].get(s["id"], [])
        if not show_all and root and not belongs_here(s, root):
            continue
        if tag_prefixes and not has_tags(tags, tag_prefixes):
            continue
        if words and not matches(s, words, tags):
            continue
        title = clean(s["custom"] or s["title"] or s["first"], 60)
        when = (f"{GRN}{pad(STR['live'], STR['w'])}{RST}" if s["id"] in live
                else f"{DIM}{pad(ago(s['mtime']), STR['w'])}{RST}")
        proj = main_project(s)
        label = os.path.basename(proj) if proj else ""
        extra = f" {DIM}{label}{RST}" if label else ""  # grey: colour is for tags
        shown = paint(title, tag_color(tags[0], tag_data["colors"])) if tags else title
        names = "".join(" " + tag_label(t, tag_data["colors"]) for t in tags)
        line = f"{when} {shown}{extra} {DIM}({s['prompts']}){RST}{names}"
        print(f"{s['id']}\t{s['cwd']}\t{line}")


def find(sid):
    for s in build_index():
        if s["id"] == sid:
            return s
    return None


def snippet(text, word, span=60):
    i = text.lower().find(word)
    start = max(0, i - span)
    end = min(len(text), i + len(word) + span)
    return ("…" if start else "") + text[start:end] + ("…" if end < len(text) else "")


def cmd_preview(args):
    s = find(args[0]) if args else None
    if not s:
        print(STR["notfound"])
        return
    _tag_prefixes, words = split_query(" ".join(args[1:]))
    title = s["custom"] or s["title"] or STR["untitled"]
    print(f"{YEL}{title}{RST}")
    tag_data = load_tags()
    tags = tag_data["sessions"].get(s["id"], [])
    if tags:
        print(f"{DIM}{STR['tags']}{RST}  " + " ".join(tag_label(t, tag_data["colors"]) for t in tags))
    print(f"{DIM}{STR['dir']}{RST}  {short_path(s['cwd'])}" + (f"  {CYAN}{s['branch']}{RST}" if s["branch"] else ""))
    if s.get("projects"):
        print(f"{DIM}{STR['proj']}{RST}  " + ", ".join(short_path(p) for p in s["projects"][:3]))
    start = s["start"][:16].replace("T", " ")
    try:
        from datetime import datetime
        start = datetime.fromisoformat(s["start"].replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d %H:%M")
    except ValueError:
        pass
    print(f"{DIM}{STR['time']}{RST}  {start} → {ago(s['mtime'])}   {DIM}{STR['prompts']}{RST} {s['prompts']}{STR['unit']}")
    print(f"{DIM}ID{RST}    {s['id']}")
    hits = [t for t in s.get("texts", []) if all(w in t.lower() for w in words)] if words else []
    if hits:
        print()
        print(f"{CYAN}▍ {STR['match']} ({len(hits)}){RST}")
        for t in hits[-5:]:
            print(f"• {snippet(t, words[0])}")
    print()
    print(f"{CYAN}▍ {STR['first']}{RST}")
    print(s["first"])
    recent = [r for r in s["recent"] if r]
    if s["prompts"] > 1 and recent:
        print()
        print(f"{CYAN}▍ {STR['recent']}{RST}")
        for r in recent[-5:]:
            print(f"• {r}")


def cmd_cwd(args):
    s = find(args[0]) if args else None
    if s:
        print(s["cwd"])


def cmd_live(_args):
    try:
        panes = json.load(sys.stdin).get("data") or []
    except (ValueError, AttributeError):
        return
    for p in panes:
        if isinstance(p, dict) and p.get("agent_session_id") and p.get("id"):
            print(f"{p['agent_session_id']}\t{p['id']}")


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    cmd, args = sys.argv[1], sys.argv[2:]
    commands = {"list": cmd_list, "preview": cmd_preview, "cwd": cmd_cwd, "live": cmd_live,
                "tags-list": cmd_tags_list, "tags-toggle": cmd_tags_toggle,
                "tags-add": lambda a: cmd_tags_toggle(a, add_only=True),
                "tags-colors": cmd_tags_colors, "tags-setcolor": cmd_tags_setcolor}
    commands.get(cmd, lambda a: print(__doc__))(args)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BrokenPipeError:
        pass
