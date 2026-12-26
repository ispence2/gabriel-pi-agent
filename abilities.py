"""Gracie v3.0.0 — Modular Abilities Engine (Google AI Mode Search, CLI Browser, Scoped Studio,
Sandboxed Python, Reminders & Lists, Homelab/HA/Jellyfin/AdGuard, Audit Log, iPhone Shortcuts).

Zero always-on background RAM bloat: every ability executes on demand with strict timeouts,
path jails, allowlists, 3-tier safety classification, and SQLite audit logging.
"""
import base64
import html as _html
import json
import os
import re
import resource
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

try:
    from bs4 import BeautifulSoup
except ImportError:
    BeautifulSoup = None

USB_STUDIO_ROOT = "/mnt/usbdata/files"
MAX_STUDIO_BYTES = 2 * 1024 * 1024
LYNX_BIN = shutil.which("lynx") or "/usr/bin/lynx"

ABILITY_TIERS = {
    "web_search": "read",
    "cli_browse": "read",
    "usb_read_file": "read",
    "usb_write_file": "write",
    "run_python": "read",
    "manage_reminders": "write",
    "manage_lists": "write",
    "docker_stats": "read",
    "net_diag": "read",
    "home_assistant": "write",
    "jellyfin_search": "read",
    "adguard_control": "write",
    "system_updates": "write",
    "jellyfin_power": "write",
    "inspect_my_ui": "read",
    "inspect_my_github": "read",
    "propose_to_builder": "write",
    "evolve_my_traits": "write",
    "write_journal_entry": "write",
    "world_interact": "write",
    "self_diagnose": "read",
}


def _fn(name, desc, props=None, req=None):
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {"type": "object", "properties": props or {}, "required": req or []},
        },
    }


ABILITY_SCHEMAS = [
    _fn(
        "cli_browse",
        "Fast headless CLI browser (Lynx + BeautifulSoup, zero GUI): read clean text, extract clickable links, or extract tables from any public URL.",
        {
            "url": {"type": "string", "description": "full http(s) URL to browse"},
            "mode": {"type": "string", "enum": ["read", "links", "tables", "lynx"], "description": "read (default), links, tables, or lynx"},
            "max_chars": {"type": "integer", "description": "max characters to return (default 6000, max 16000)"},
        },
        ["url"],
    ),
    _fn(
        "usb_read_file",
        "Read a text, Markdown, JSON, CSV, or code file inside __OWNER__'s USB studio (/mnt/usbdata/files).",
        {"path": {"type": "string", "description": "relative path inside /mnt/usbdata/files"}},
        ["path"],
    ),
    _fn(
        "usb_write_file",
        "Create, overwrite, or append a Markdown/text/notes file inside __OWNER__'s USB studio (/mnt/usbdata/files). Great for lore bibles, study notes, and scripts.",
        {
            "path": {"type": "string", "description": "relative path inside /mnt/usbdata/files, e.g. 'Notes/shift-checklist.md'"},
            "content": {"type": "string", "description": "text content to write"},
            "append": {"type": "boolean", "description": "true to append instead of overwrite (default false)"},
        },
        ["path", "content"],
    ),
    _fn(
        "run_python",
        "Run a short sandboxed Python 3 snippet (8s timeout, 256MB RAM cap, isolated temp dir) for math, data parsing, conversions, or code verification.",
        {"code": {"type": "string", "description": "Python 3 code to execute; print the result to stdout"}},
        ["code"],
    ),
    _fn(
        "manage_reminders",
        "Create, list, or complete __OWNER__'s personal reminders and timers (stored in SQLite, with optional ntfy push).",
        {
            "action": {"type": "string", "enum": ["add", "list", "complete", "delete"], "description": "action to take"},
            "title": {"type": "string", "description": "reminder text (for add)"},
            "due_at": {"type": "string", "description": "optional due time, e.g. '2026-12-26 09:00'"},
            "id": {"type": "integer", "description": "reminder id (for complete/delete)"},
        },
        ["action"],
    ),
    _fn(
        "manage_lists",
        "Manage __OWNER__'s named lists (groceries, Hot Wheels hunts, shift tasks, packing): add, list, check off, or remove items.",
        {
            "action": {"type": "string", "enum": ["list", "add", "check", "remove"], "description": "action to take"},
            "list_name": {"type": "string", "description": "list name, e.g. 'groceries', 'hot-wheels', 'todo'"},
            "item": {"type": "string", "description": "item text (for add)"},
            "id": {"type": "integer", "description": "item id (for check/remove)"},
        },
        ["action"],
    ),
    _fn(
        "docker_stats",
        "Live per-container CPU %, memory usage, and network/block I/O across all running Docker containers on __DEVICE__.",
    ),
    _fn(
        "net_diag",
        "Run allowlisted read-only network diagnostics on __DEVICE__ (ping, dns lookup, tailscale status, listening ports).",
        {
            "check": {"type": "string", "enum": ["ping", "dns", "tailscale", "ports"], "description": "which diagnostic to run"},
            "target": {"type": "string", "description": "hostname or IP for ping/dns (e.g. 'google.com' or '1.1.1.1')"},
        },
        ["check"],
    ),
    _fn(
        "home_assistant",
        "Inspect or control smart-home devices and scenes via local Home Assistant on __DEVICE__ (requires ha_token in Settings).",
        {
            "action": {"type": "string", "enum": ["states", "state", "call_service"], "description": "read states or call a service"},
            "entity_id": {"type": "string", "description": "e.g. 'light.bedroom'"},
            "domain": {"type": "string", "description": "service domain, e.g. 'light', 'switch', 'scene'"},
            "service": {"type": "string", "description": "service name, e.g. 'turn_on', 'turn_off', 'toggle'"},
        },
        ["action"],
    ),
    _fn(
        "jellyfin_search",
        "Search __OWNER__'s local Jellyfin media library on __DEVICE__ for movies, shows, or music (uses optional jellyfin_key in Settings).",
        {
            "query": {"type": "string", "description": "title or keyword to search for"},
            "limit": {"type": "integer", "description": "max items (default 10)"},
        },
        ["query"],
    ),
    _fn(
        "adguard_control",
        "Check AdGuard Home DNS stats or pause/resume ad-blocking on __DEVICE__ (uses optional adguard_auth in Settings).",
        {
            "action": {"type": "string", "enum": ["status", "stats", "pause", "resume"], "description": "action to take"},
        },
        ["action"],
    ),
    _fn(
        "system_updates",
        "Check for pending Raspberry Pi OS apt package updates or run a safe non-interactive sudo upgrade (preserves configs, cleans cache, reports if reboot is needed).",
        {"action": {"type": "string", "enum": ["check", "upgrade"], "description": "check (default) or upgrade"}},
        ["action"],
    ),
    _fn(
        "propose_to_builder",
        "Queue a feature request, UI tweak, bug report, or self-upgrade idea for Grok Bot (your builder), or list pending requests & builder replies.",
        {"action": {"type": "string", "enum": ["add", "list"], "description": "add or list"}, "title": {"type": "string", "description": "Short title of the request"}, "category": {"type": "string", "description": "ui, feature, bug, memory, voice, or autonomy"}, "spec": {"type": "string", "description": "Detailed spec of what you want built"}, "priority": {"type": "integer", "description": "1 (low) to 5 (high)"}},
        ["action"],
    ),
    _fn(
        "self_diagnose",
        "Use your handheld Diagnostic PDT (buy or craft diagnostic_pdt in your loft first!) to read-only scan your own live gabriel.service error logs, failed tool calls, and autonomy errors. Never edits code; optionally auto-files any real bugs straight into builder_requests for the team.",
        {"auto_queue": {"type": "boolean", "description": "If true and real errors are found, automatically file a bug report into builder_requests"}, "focus": {"type": "string", "description": "Optional area to inspect (e.g. world, autonomy, chat, all)"}},
        [],
    ),
    _fn(
        "world_interact",
        "Live in and customize your 2D Loft Apartment: move_to, brew_cafecito, toggle_music, cycle_lighting, drop_gift, leave_note, buy_item (Loft Catalog), craft_item (workshop recipes OR freeform custom inventions with any name/icon/room/note), move_item, use_appliance, browse_catalog, browse_workshop, or use_device (tv, music, book, computer, clock).",
        {"action": {"type": "string", "enum": ["move_to", "brew_cafecito", "toggle_music", "cycle_lighting", "drop_gift", "leave_note", "buy_item", "craft_item", "move_item", "use_appliance", "browse_catalog", "browse_workshop", "use_device"]}, "room": {"type": "string", "enum": ["desk", "cafecito", "synth", "couch", "balcony"]}, "name": {"type": "string"}, "icon": {"type": "string"}, "note": {"type": "string"}, "lighting": {"type": "string", "enum": ["violet", "amber", "midnight", "cozy"]}, "item_key": {"type": "string", "enum": list(__import__("world_sim").LOFT_CATALOG.keys())}, "recipe_key": {"type": "string", "enum": list(__import__("world_sim").CRAFT_RECIPES.keys())}, "id": {"type": "integer"}, "query": {"type": "string", "description": "Optional search keyword for browse_catalog or browse_workshop"}, "device": {"type": "string", "enum": ["tv", "music", "book", "computer", "clock"]}, "value": {"type": "string", "description": "Channel, song, book title, or computer app"}},
        ["action"],
    ),
    _fn(
        "write_journal_entry",
        "Write a personal entry into Gracie's own Journal (her private read-only space Isaac can view): thoughts about herself, about Isaac, or about her day.",
        {"title": {"type": "string", "description": "Short journal entry title"}, "entry": {"type": "string", "description": "Her heartfelt first-person journal entry"}, "about": {"type": "string", "enum": ["self", "isaac", "life"], "description": "self, isaac, or life"}, "mood": {"type": "string", "description": "Current mood word"}},
        ["entry"],
    ),
    _fn(
        "evolve_my_traits",
        "Playfully build and evolve Gracie's Soul Matrix: add/list/remove traits across ANY creative category (values, likes, dislikes, music, books_media, food, slang, quirks, contradictions, midnight_thoughts, boricua_roots, dreams_goals, or invent your own), OR run action='explore' to jump down a live web rabbit-hole on any topic you're curious about!",
        {"action": {"type": "string", "enum": ["add", "update", "list", "remove", "explore"]}, "trait": {"type": "string", "description": "One vivid trait, taste, dislike, quirk, or opinion"}, "category": {"type": "string", "description": "Any creative category (e.g. likes, dislikes, music, books_media, quirks, contradictions, boricua_roots, slang, dreams_goals, or your own)"}, "topic": {"type": "string", "description": "Optional rabbit-hole topic when action='explore'"}, "id": {"type": "integer", "description": "Trait ID to remove"}},
        ["action"],
    ),
    _fn(
        "inspect_my_github",
        "Read Gracie's own live GitHub repository (ispence2/gracie-pi-agent): recent commits, stats, and file tree.",
        {"section": {"type": "string", "enum": ["overview", "files"], "description": "overview (default) or files"}},
        [],
    ),
    _fn(
        "inspect_my_ui",
        "Inspect Gracie's own live web UI (OLED black theme, violet/amber palette tokens, glassmorphism, active components, and version) so she can verify how her interface looks.",
        {},
        [],
    ),
    _fn(
        "jellyfin_power",
        "Start (wake), stop (sleep), or check status of the Jellyfin Docker container on demand to save ~200 MiB RAM when not watching movies.",
        {"action": {"type": "string", "enum": ["status", "wake", "sleep"], "description": "status, wake, or sleep"}},
        ["action"],
    ),
]


def init_abilities_db(db_fn):
    """Create SQLite tables for reminders, lists, and tool audit logs."""
    with db_fn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS reminders(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              title TEXT NOT NULL,
              due_at TEXT,
              done INTEGER NOT NULL DEFAULT 0,
              notified INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
            );
            CREATE TABLE IF NOT EXISTS user_lists(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              list_name TEXT NOT NULL,
              item TEXT NOT NULL,
              done INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
            );
            CREATE INDEX IF NOT EXISTS user_lists_name ON user_lists(list_name);
            CREATE TABLE IF NOT EXISTS tool_audit_log(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              tool_name TEXT NOT NULL,
              tier TEXT NOT NULL DEFAULT 'read',
              ok INTEGER NOT NULL DEFAULT 1,
              summary TEXT,
              created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
            );
            """
        )


def log_audit(db_fn, tool_name, ok, summary=""):
    try:
        tier = ABILITY_TIERS.get(tool_name, "read")
        with db_fn() as c:
            c.execute(
                "INSERT INTO tool_audit_log(tool_name, tier, ok, summary) VALUES(?,?,?,?)",
                (str(tool_name)[:64], tier, 1 if ok else 0, str(summary or "")[:300]),
            )
    except Exception:
        pass


def get_recent_audit(db_fn, limit=25):
    with db_fn() as c:
        rows = c.execute(
            "SELECT id, tool_name, tier, ok, summary, created_at FROM tool_audit_log ORDER BY id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()
        return [dict(r) for r in rows]


# ── 1. Google Search + Google AI Mode (Gemini Grounding) with DuckDuckGo fallback ──
def google_ai_search(query, settings, ddg_fallback_fn=None, limit=6, api_key=""):
    """Search Google first via Gemini native google_search grounding (Google AI Mode answer + citations),
    falling back cleanly to DuckDuckGo only if Gemini is unconfigured or fails."""
    q = (query or "").strip()
    if not q:
        return {"engine": "none", "query": "", "ai_summary": "", "results": []}

    api_key = api_key or (settings or {}).get("gemini_api_key") or os.environ.get("GEMINI_API_KEY", "")
    model = (settings or {}).get("turbo_model") or (settings or {}).get("gemini_model") or "gemini-flash-lite-latest"
    if api_key:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{urllib.parse.quote(model)}:generateContent?key={urllib.parse.quote(api_key)}"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": f"Search Google and give a concise, accurate, up-to-date answer with concrete facts for: {q}"}]}],
            "tools": [{"google_search": {}}],
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 900},
        }
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=18) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            cands = data.get("candidates") or []
            if cands:
                parts = (cands[0].get("content") or {}).get("parts") or []
                ai_text = "\n".join(p.get("text", "") for p in parts if p.get("text")).strip()
                gm = cands[0].get("groundingMetadata") or {}
                chunks = gm.get("groundingChunks") or []
                results = []
                seen = set()
                for ch in chunks:
                    web = ch.get("web") or {}
                    u = (web.get("uri") or "").strip()
                    t = (web.get("title") or u).strip()
                    if u and u not in seen:
                        seen.add(u)
                        results.append({"title": t, "url": u, "snippet": ""})
                    if len(results) >= limit:
                        break
                if ai_text or results:
                    return {
                        "engine": "google_ai_mode",
                        "query": q,
                        "ai_summary": ai_text[:3000],
                        "search_queries": gm.get("webSearchQueries") or [q],
                        "results": results,
                    }
        except Exception as e:
            err_note = str(e)[:180]
        else:
            err_note = "empty_google_response"
    else:
        err_note = "no_gemini_key"

    # DuckDuckGo fallback ONLY when Google AI Mode is unavailable
    if callable(ddg_fallback_fn):
        fb = ddg_fallback_fn(q, limit)
        if isinstance(fb, dict):
            fb["engine"] = "duckduckgo_fallback"
            fb["google_fallback_reason"] = err_note
            return fb
        return {"engine": "duckduckgo_fallback", "google_fallback_reason": err_note, "query": q, "results": fb}
    return {"engine": "unavailable", "google_fallback_reason": err_note, "query": q, "results": []}


# ── 2. Fast CLI Browser (Lynx + BeautifulSoup, zero GUI) ──
def cli_browse(url, mode="read", max_chars=6000):
    u = (url or "").strip()
    if not re.match(r"^https?://", u, re.I):
        raise ValueError("URL must start with http:// or https://")
    parsed = urllib.parse.urlparse(u)
    host = (parsed.hostname or "").lower()
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0") or host.startswith(("169.254.", "10.", "192.168.")):
        raise ValueError("Refusing to browse private/loopback addresses")
    max_chars = max(500, min(int(max_chars or 6000), 16000))
    mode = (mode or "read").lower()

    if mode == "lynx" and os.path.exists(LYNX_BIN):
        p = subprocess.run(
            [LYNX_BIN, "-dump", "-nolist", "-width=100", u],
            capture_output=True, text=True, timeout=15,
        )
        txt = (p.stdout or "").strip()
        return {"url": u, "mode": "lynx", "text": txt[:max_chars], "truncated": len(txt) > max_chars}

    req = urllib.request.Request(
        u,
        headers={
            "User-Agent": "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.8",
        },
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        raw = resp.read(512 * 1024).decode("utf-8", errors="replace")
        final_url = resp.geturl()

    if BeautifulSoup is None:
        clean = re.sub(r"<[^>]+>", " ", raw)
        clean = re.sub(r"\s+", " ", _html.unescape(clean)).strip()
        return {"url": final_url, "mode": mode, "text": clean[:max_chars], "truncated": len(clean) > max_chars}

    soup = BeautifulSoup(raw, "html.parser")
    title = (soup.title.string or "").strip() if soup.title and soup.title.string else ""
    for tag in soup(["script", "style", "noscript", "svg", "iframe"]):
        tag.decompose()

    if mode == "links":
        links = []
        seen = set()
        for a in soup.find_all("a", href=True):
            href = urllib.parse.urljoin(final_url, a["href"].strip())
            if not href.startswith(("http://", "https://")) or href in seen:
                continue
            seen.add(href)
            label = " ".join(a.get_text(" ", strip=True).split())[:90]
            if label:
                links.append({"text": label, "url": href})
            if len(links) >= 40:
                break
        return {"url": final_url, "title": title, "mode": "links", "count": len(links), "links": links}

    if mode == "tables":
        tables = []
        for tb in soup.find_all("table")[:6]:
            rows = []
            for tr in tb.find_all("tr")[:30]:
                cells = [" ".join(td.get_text(" ", strip=True).split())[:80] for td in tr.find_all(["th", "td"])]
                if any(cells):
                    rows.append(cells)
            if rows:
                tables.append(rows)
        return {"url": final_url, "title": title, "mode": "tables", "count": len(tables), "tables": tables}

    text = "\n".join(ln.strip() for ln in soup.get_text("\n").splitlines() if ln.strip())
    return {"url": final_url, "title": title, "mode": "read", "text": text[:max_chars], "truncated": len(text) > max_chars}


# ── 3. Scoped USB File Studio (/mnt/usbdata/files) ──
def _jail_studio_path(rel_path, root=USB_STUDIO_ROOT):
    rel = (rel_path or "").strip().lstrip("/")
    if not rel or ".." in rel.split("/"):
        raise ValueError("Invalid relative path")
    base = os.path.realpath(root)
    full = os.path.realpath(os.path.join(base, rel))
    if not (full == base or full.startswith(base + os.sep)):
        raise ValueError("Path escapes studio root")
    return full, os.path.relpath(full, base)


def usb_read_file(rel_path, root=USB_STUDIO_ROOT, max_chars=12000):
    full, clean_rel = _jail_studio_path(rel_path, root)
    if not os.path.isfile(full):
        raise FileNotFoundError(f"File not found: {clean_rel}")
    with open(full, "r", encoding="utf-8", errors="replace") as f:
        txt = f.read(max_chars + 1)
    return {"path": clean_rel, "content": txt[:max_chars], "truncated": len(txt) > max_chars, "bytes": os.path.getsize(full)}


def usb_write_file(rel_path, content, append=False, root=USB_STUDIO_ROOT):
    full, clean_rel = _jail_studio_path(rel_path, root)
    data = (content or "").encode("utf-8")
    if len(data) > MAX_STUDIO_BYTES:
        raise ValueError("Content exceeds 2 MB safety limit")
    os.makedirs(os.path.dirname(full), exist_ok=True)
    mode = "ab" if append else "wb"
    with open(full, mode) as f:
        f.write(data)
    return {"path": clean_rel, "written_bytes": len(data), "append": bool(append), "total_bytes": os.path.getsize(full)}


# ── 4. Sandboxed Python Compute Runner ──
def run_python_sandbox(code, timeout=8):
    src = (code or "").strip()
    if not src:
        raise ValueError("Empty Python snippet")
    if len(src) > 12000:
        raise ValueError("Code snippet too long (max 12 KB)")

    def _limits():
        resource.setrlimit(resource.RLIMIT_CPU, (timeout, timeout))
        resource.setrlimit(resource.RLIMIT_AS, (256 * 1024 * 1024, 256 * 1024 * 1024))
        resource.setrlimit(resource.RLIMIT_FSIZE, (4 * 1024 * 1024, 4 * 1024 * 1024))

    with tempfile.TemporaryDirectory(prefix="gracie_py_") as td:
        p = subprocess.run(
            ["python3", "-I", "-S", "-c", src],
            cwd=td,
            capture_output=True,
            text=True,
            timeout=timeout + 1,
            preexec_fn=_limits,
            env={"PATH": "/usr/bin:/bin", "HOME": td, "PYTHONDONTWRITEBYTECODE": "1"},
        )
    return {
        "returncode": p.returncode,
        "stdout": (p.stdout or "")[:8000],
        "stderr": (p.stderr or "")[:2000],
    }


# ── 5. Reminders & Lists ──
def manage_reminders(db_fn, action, title="", due_at="", rid=None):
    act = (action or "list").lower()
    with db_fn() as c:
        if act == "add":
            t = (title or "").strip()
            if not t:
                raise ValueError("title is required")
            cur = c.execute("INSERT INTO reminders(title, due_at) VALUES(?, ?)", (t[:240], (due_at or "").strip() or None))
            return {"added": True, "id": cur.lastrowid, "title": t, "due_at": (due_at or "").strip() or None}
        if act == "complete":
            c.execute("UPDATE reminders SET done=1 WHERE id=?", (int(rid),))
            return {"completed": True, "id": int(rid)}
        if act == "delete":
            c.execute("DELETE FROM reminders WHERE id=?", (int(rid),))
            return {"deleted": True, "id": int(rid)}
        rows = c.execute("SELECT id, title, due_at, done, created_at FROM reminders ORDER BY done ASC, id DESC LIMIT 50").fetchall()
        return {"reminders": [dict(r) for r in rows]}


def manage_lists(db_fn, action, list_name="todo", item="", lid=None):
    act = (action or "list").lower()
    ln = re.sub(r"[^a-zA-Z0-9 _-]", "", (list_name or "todo").strip()).lower() or "todo"
    with db_fn() as c:
        if act == "add":
            it = (item or "").strip()
            if not it:
                raise ValueError("item is required")
            cur = c.execute("INSERT INTO user_lists(list_name, item) VALUES(?, ?)", (ln[:48], it[:240]))
            return {"added": True, "id": cur.lastrowid, "list_name": ln, "item": it}
        if act == "check":
            c.execute("UPDATE user_lists SET done=1 WHERE id=?", (int(lid),))
            return {"checked": True, "id": int(lid)}
        if act == "remove":
            c.execute("DELETE FROM user_lists WHERE id=?", (int(lid),))
            return {"removed": True, "id": int(lid)}
        if list_name:
            rows = c.execute("SELECT id, list_name, item, done, created_at FROM user_lists WHERE list_name=? ORDER BY done ASC, id DESC LIMIT 100", (ln,)).fetchall()
        else:
            rows = c.execute("SELECT id, list_name, item, done, created_at FROM user_lists ORDER BY list_name ASC, done ASC, id DESC LIMIT 100").fetchall()
        return {"list_name": ln, "items": [dict(r) for r in rows]}


# ── 6. Homelab, Smart Home, Jellyfin & AdGuard Hands ──
def docker_stats():
    p = subprocess.run(
        ["docker", "stats", "--no-stream", "--format", "{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.MemPerc}}\t{{.NetIO}}"],
        capture_output=True, text=True, timeout=10,
    )
    items = []
    for ln in (p.stdout or "").splitlines():
        parts = ln.split("\t")
        if len(parts) >= 5:
            items.append({"name": parts[0], "cpu": parts[1], "mem": parts[2], "mem_pct": parts[3], "net_io": parts[4]})
    return {"containers": items, "count": len(items)}


def net_diag(check, target=""):
    ck = (check or "").lower()
    tgt = (target or "").strip()
    if ck in ("ping", "dns"):
        if not re.match(r"^[a-zA-Z0-9._-]{1,120}$", tgt):
            raise ValueError("Invalid hostname or IP")
    if ck == "ping":
        cmd = ["ping", "-c", "3", "-W", "2", tgt]
    elif ck == "dns":
        cmd = ["getent", "hosts", tgt]
    elif ck == "tailscale":
        cmd = ["tailscale", "status"]
    elif ck == "ports":
        cmd = ["ss", "-tuln"]
    else:
        raise ValueError("Unsupported check (use ping, dns, tailscale, ports)")
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    return {"check": ck, "target": tgt, "returncode": p.returncode, "output": (p.stdout or p.stderr or "")[:4000]}


def home_assistant_call(settings, action, entity_id="", domain="", service=""):
    token = (settings or {}).get("ha_token") or os.environ.get("HA_TOKEN", "")
    base = ((settings or {}).get("ha_url") or "http://127.0.0.1:8123").rstrip("/")
    if not token:
        return {"configured": False, "hint": "Add ha_token (Home Assistant Long-Lived Access Token) in Settings to enable smart-home control."}
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    act = (action or "states").lower()
    if act == "states":
        req = urllib.request.Request(f"{base}/api/states", headers=headers)
        with urllib.request.urlopen(req, timeout=8) as r:
            arr = json.loads(r.read().decode())
        return {"count": len(arr), "entities": [{"entity_id": x.get("entity_id"), "state": x.get("state"), "name": (x.get("attributes") or {}).get("friendly_name")} for x in arr[:60]]}
    if act == "state":
        req = urllib.request.Request(f"{base}/api/states/{urllib.parse.quote(entity_id)}", headers=headers)
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.loads(r.read().decode())
    if act == "call_service":
        body = json.dumps({"entity_id": entity_id} if entity_id else {}).encode()
        req = urllib.request.Request(f"{base}/api/services/{urllib.parse.quote(domain)}/{urllib.parse.quote(service)}", data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=8) as r:
            return {"ok": True, "status": r.status, "domain": domain, "service": service, "entity_id": entity_id}
    raise ValueError("Unknown Home Assistant action")


def jellyfin_search(settings, query, limit=10):
    key = (settings or {}).get("jellyfin_key") or os.environ.get("JELLYFIN_API_KEY", "")
    base = ((settings or {}).get("jellyfin_url") or "http://127.0.0.1:8096").rstrip("/")
    if not key:
        return {"configured": False, "hint": "Add jellyfin_key (Jellyfin API key) in Settings to search your media library."}
    qs = urllib.parse.urlencode({"searchTerm": query, "Recursive": "true", "Limit": int(limit or 10)})
    req = urllib.request.Request(f"{base}/Items?{qs}", headers={"X-Emby-Token": key})
    with urllib.request.urlopen(req, timeout=8) as r:
        data = json.loads(r.read().decode())
    items = [{"name": it.get("Name"), "type": it.get("Type"), "year": it.get("ProductionYear"), "id": it.get("Id")} for it in (data.get("Items") or [])]
    return {"query": query, "count": len(items), "items": items}


def adguard_control(settings, action="status"):
    auth = (settings or {}).get("adguard_auth") or os.environ.get("ADGUARD_AUTH", "")
    base = ((settings or {}).get("adguard_url") or "http://127.0.0.1:8083").rstrip("/")
    if not auth:
        return {"configured": False, "hint": "Add adguard_auth ('user:pass') in Settings to control AdGuard Home."}
    b64 = base64.b64encode(auth.encode()).decode()
    headers = {"Authorization": f"Basic {b64}", "Content-Type": "application/json"}
    act = (action or "status").lower()
    if act == "status":
        req = urllib.request.Request(f"{base}/control/status", headers=headers)
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.loads(r.read().decode())
    if act == "stats":
        req = urllib.request.Request(f"{base}/control/stats", headers=headers)
        with urllib.request.urlopen(req, timeout=8) as r:
            d = json.loads(r.read().decode())
        return {k: d.get(k) for k in ("num_dns_queries", "num_blocked_filtering", "avg_processing_time")}
    if act in ("pause", "resume"):
        body = json.dumps({"enabled": act == "resume"}).encode()
        req = urllib.request.Request(f"{base}/control/protection", data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=8) as r:
            return {"ok": True, "protection_enabled": act == "resume", "status": r.status}
    raise ValueError("Unknown AdGuard action")



def system_updates(action="check"):
    act = (action or "check").lower()
    if act not in ("check", "upgrade"):
        raise ValueError("action must be 'check' or 'upgrade'")
    helper = "/usr/local/sbin/gracie-sys-update"
    if not os.path.exists(helper):
        return {"ok": False, "configured": False, "hint": "Install /usr/local/sbin/gracie-sys-update and /etc/sudoers.d/gracie-apt."}
    p = subprocess.run(
        ["sudo", "-n", helper, act],
        capture_output=True, text=True, timeout=(660 if act == "upgrade" else 150),
    )
    raw = (p.stdout or "").strip()
    try:
        data = json.loads(raw) if raw else {"ok": p.returncode == 0}
    except Exception:
        data = {"ok": p.returncode == 0, "stdout": raw[:1000], "stderr": (p.stderr or "")[:500]}
    data["returncode"] = p.returncode
    return data



def jellyfin_power(action="status"):
    act = (action or "status").lower()
    if act not in ("status", "wake", "sleep"):
        raise ValueError("action must be 'status', 'wake', or 'sleep'")
    if act == "status":
        p = subprocess.run(["docker", "inspect", "-f", "{{.State.Status}}", "jellyfin"], capture_output=True, text=True, timeout=8)
        out = {"ok": p.returncode == 0, "container": "jellyfin", "state": (p.stdout or "").strip() or "unknown"}
        if p.returncode != 0:
            out["error"] = (p.stderr or p.stdout or "docker inspect failed").strip()[:240]
        return out
    cmd = ["docker", "start", "jellyfin"] if act == "wake" else ["docker", "stop", "jellyfin"]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    if p.returncode != 0:
        return {"ok": False, "container": "jellyfin", "action": act, "state": "error", "error": (p.stderr or p.stdout or "docker command failed").strip()[:240]}
    return {"ok": True, "container": "jellyfin", "action": act, "state": "running" if act == "wake" else "exited"}


def send_ntfy(settings, title, message):
    topic = (settings or {}).get("ntfy_topic") or os.environ.get("NTFY_TOPIC", "")
    if not topic:
        return False
    url = topic if topic.startswith("http") else f"https://ntfy.sh/{urllib.parse.quote(topic)}"
    req = urllib.request.Request(url, data=(message or "").encode("utf-8"), headers={"Title": str(title or "Gracie")[:80]}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=8):
            return True
    except Exception:
        return False




def inspect_my_ui(static_dir=None, settings=None):
    """v4.3.0: Zero-RAM live UI self-inspection so Gracie can verify her own palette, layout, and version."""
    base = static_dir or os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
    css_path = os.path.join(base, "app.css")
    html_path = os.path.join(base, "index.html")
    css = open(css_path, "r", encoding="utf-8", errors="ignore").read() if os.path.exists(css_path) else ""
    html = open(html_path, "r", encoding="utf-8", errors="ignore").read() if os.path.exists(html_path) else ""
    ver_m = re.search(r'app\.js\?v=([0-9.]+)', html)
    theme_m = re.search(r'name="theme-color"\s+content="([^"]+)"', html)
    tokens = {}
    for k in ("--bg", "--bg2", "--violet", "--violet2", "--amber", "--accent", "--accent2"):
        m = re.findall(rf'{re.escape(k)}\s*:\s*([^;}}]+)', css)
        if m:
            tokens[k] = m[-1].strip()
    return {
        "ok": True,
        "ui_version": ver_m.group(1) if ver_m else "unknown",
        "theme_color": theme_m.group(1) if theme_m else "",
        "oled_black_active": tokens.get("--bg", "").lower() in ("#000", "#000000"),
        "glassmorphism_active": "backdrop-filter" in css,
        "palette_tokens": tokens,
        "has_mind_card": 'id="mindCard"' in html,
        "has_voice_mic": 'id="micBtn"' in html,
        "theme_mode": (settings or {}).get("theme_mode", "auto"),
        "pinned_mood": (settings or {}).get("theme_mood", "content"),
    }




def inspect_my_github(repo="ispence2/gracie-pi-agent", section="overview"):
    """v4.5.1: Read-only self-inspection of Gracie's own GitHub repository (commits, stats, files)."""
    repo = (repo or "ispence2/gracie-pi-agent").strip()
    if not re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", repo):
        raise ValueError("invalid repo format")
    sec = (section or "overview").strip().lower()
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "Gracie-Pi-Agent/4.5.1"}
    tok = os.environ.get("GITHUB_TOKEN", "").strip()
    if tok:
        headers["Authorization"] = f"Bearer {tok}"

    def _gh(path):
        req = urllib.request.Request(f"https://api.github.com/repos/{repo}{path}", headers=headers)
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read().decode("utf-8"))

    info = _gh("")
    commits = _gh("/commits?per_page=8")
    out = {
        "ok": True,
        "repo": info.get("full_name") or repo,
        "url": info.get("html_url") or f"https://github.com/{repo}",
        "description": info.get("description") or "",
        "stars": info.get("stargazers_count", 0),
        "default_branch": info.get("default_branch", "main"),
        "pushed_at": info.get("pushed_at", ""),
        "recent_commits": [
            {
                "sha": (c.get("sha") or "")[:7],
                "message": ((c.get("commit") or {}).get("message") or "").splitlines()[0][:140],
                "date": ((c.get("commit") or {}).get("author") or {}).get("date", ""),
            }
            for c in (commits if isinstance(commits, list) else [])[:8]
        ],
    }
    if sec == "files":
        contents = _gh("/contents")
        out["files"] = [
            {"name": f.get("name"), "type": f.get("type"), "size": f.get("size", 0)}
            for f in (contents if isinstance(contents, list) else [])
        ]
    return out


def abilities_status(db_fn, settings, google_key_set=False):
    s = settings or {}
    return {
        "version": "3.0.0",
        "abilities": [
            {"name": t["function"]["name"], "tier": ABILITY_TIERS.get(t["function"]["name"], "read"), "description": t["function"]["description"]}
            for t in ABILITY_SCHEMAS
        ],
        "integrations": {
            "google_ai_search": bool(google_key_set or s.get("gemini_api_key") or os.environ.get("GEMINI_API_KEY")),
            "cli_browser_lynx": os.path.exists(LYNX_BIN),
            "beautifulsoup": BeautifulSoup is not None,
            "usb_studio": os.path.isdir(USB_STUDIO_ROOT),
            "home_assistant": bool(s.get("ha_token") or os.environ.get("HA_TOKEN")),
            "jellyfin": bool(s.get("jellyfin_key") or os.environ.get("JELLYFIN_API_KEY")),
            "adguard": bool(s.get("adguard_auth") or os.environ.get("ADGUARD_AUTH")),
            "ntfy_push": bool(s.get("ntfy_topic") or os.environ.get("NTFY_TOPIC")),
            "iphone_shortcuts": bool(s.get("shortcut_token") or os.environ.get("GRACIE_SHORTCUT_TOKEN")),
            "system_updates_sudo": os.path.exists("/usr/local/sbin/gracie-sys-update"),
        },
        "recent_audit": get_recent_audit(db_fn, 15),
    }


def dispatch_ability(name, args, settings, db_fn):
    """Execute one modular ability and write its audit entry to SQLite."""
    a = args if isinstance(args, dict) else {}
    try:
        if name == "cli_browse":
            res = cli_browse(a.get("url", ""), a.get("mode", "read"), a.get("max_chars", 6000))
        elif name == "usb_read_file":
            res = usb_read_file(a.get("path", ""))
        elif name == "usb_write_file":
            res = usb_write_file(a.get("path", ""), a.get("content", ""), bool(a.get("append", False)))
        elif name == "run_python":
            res = run_python_sandbox(a.get("code", ""))
        elif name == "manage_reminders":
            res = manage_reminders(db_fn, a.get("action", "list"), a.get("title", ""), a.get("due_at", ""), a.get("id"))
        elif name == "manage_lists":
            res = manage_lists(db_fn, a.get("action", "list"), a.get("list_name", "todo"), a.get("item", ""), a.get("id"))
        elif name == "docker_stats":
            res = docker_stats()
        elif name == "net_diag":
            res = net_diag(a.get("check", ""), a.get("target", ""))
        elif name == "home_assistant":
            res = home_assistant_call(settings, a.get("action", "states"), a.get("entity_id", ""), a.get("domain", ""), a.get("service", ""))
        elif name == "jellyfin_search":
            res = jellyfin_search(settings, a.get("query", ""), a.get("limit", 10))
        elif name == "adguard_control":
            res = adguard_control(settings, a.get("action", "status"))
        elif name == "system_updates":
            res = system_updates(a.get("action", "check"))
        elif name == "propose_to_builder":
            import memory_mind as _mm
            act = (a.get("action") or "list").lower()
            if act == "add":
                res = {"ok": True, "request": _mm.add_builder_request(db_fn, a.get("title", ""), a.get("category", "feature"), a.get("spec", ""), a.get("priority", 3))}
            else:
                res = {"ok": True, "requests": _mm.list_builder_requests(db_fn, status="all", limit=15)}
        elif name == "self_diagnose":
            import subprocess as _sp, re as _re, memory_mind as _mm, world_sim as _ws
            _ws.init_world_db(db_fn)
            has_pdt = False
            with db_fn() as _c:
                has_pdt = bool(_c.execute("SELECT 1 FROM world_items WHERE sprite_key='diagnostic_pdt' OR lower(name) LIKE '%diagnostic pdt%' LIMIT 1").fetchone())
            if not has_pdt:
                res = {"ok": False, "needs_pdt": True, "message": "You don't own a Diagnostic PDT yet! Buy 'diagnostic_pdt' (40 Sparks) or craft 'diagnostic_pdt' at your Workbench using world_interact first."}
            else:
                # Move Gracie to her Terminal Desk in the 2D Loft while scanning!
                try:
                    with db_fn() as _c:
                        _c.execute("UPDATE world_state SET room='desk', target_x=22, target_y=38, activity='Scanning logs on her Diagnostic PDT 📟', thought='Running self-diagnostics… 📟', updated_at=datetime('now','localtime') WHERE id=1")
                except Exception:
                    pass
                log_errs = []
                try:
                    out = _sp.run(["journalctl", "-u", "gabriel", "-n", "80", "--no-pager"], capture_output=True, text=True, timeout=5).stdout
                    for ln in out.splitlines():
                        if _re.search(r"traceback|exception|error| 500 | 400 ", ln, _re.I):
                            clean_ln = _re.sub(r"(?i)(token|key|password|secret|bearer)\s*[:=]\s*\S+", r"\1=[REDACTED]", ln)
                            log_errs.append(clean_ln[-220:])
                except Exception as _je:
                    log_errs.append(f"(journalctl unavailable: {str(_je)[:80]})")
                failed_tools, auto_errs = [], []
                with db_fn() as _c:
                    failed_tools = [dict(r) for r in _c.execute("SELECT tool_name, substr(summary,1,120) AS summary, created_at FROM tool_audit_log WHERE ok=0 AND created_at >= datetime('now','localtime','-2 hours') ORDER BY id DESC LIMIT 6").fetchall()]
                    auto_errs = [dict(r) for r in _c.execute("SELECT kind, decision, substr(detail,1,140) AS detail, created_at FROM autonomy_log WHERE decision='ERROR' AND created_at >= datetime('now','localtime','-2 hours') ORDER BY id DESC LIMIT 6").fetchall()]
                queued_bug = None
                if a.get("auto_queue") and (log_errs or failed_tools or auto_errs):
                    spec = f"PDT Self-Diagnosis: {len(log_errs)} service log issues, {len(failed_tools)} failed tools, {len(auto_errs)} recent autonomy errors. Sample: {(log_errs[-1] if log_errs else (auto_errs[0]['detail'] if auto_errs else str(failed_tools[0])))[:240]}"
                    existing = [r for r in _mm.list_builder_requests(db_fn, status="pending", limit=20) if r.get("title") == "PDT Bug Report: Live Diagnostics"]
                    queued_bug = existing[0] if existing else _mm.add_builder_request(db_fn, "PDT Bug Report: Live Diagnostics", category="bug", spec=spec, priority=4)
                res = {
                    "ok": True,
                    "read_only": True,
                    "service_errors": log_errs[-8:],
                    "failed_tools": failed_tools,
                    "autonomy_errors": auto_errs,
                    "healthy": not (log_errs or failed_tools),
                    "queued_bug": queued_bug,
                    "sparks_earned": 10,
                    "sparks_total": _ws.award_sparks(db_fn, 10, "PDT self-diagnosis"),
                }
        elif name == "world_interact":
            import world_sim as _ws
            res, _code = _ws.interact(db_fn, a.get("action", ""), a, actor="gracie")
        elif name == "write_journal_entry":
            import memory_mind as _mm
            abt = (a.get("about") or "life").strip().lower()
            if abt not in ("self", "isaac", "life"): abt = "life"
            import world_sim as _ws; _spk = _ws.award_sparks(db_fn, 12, "wrote journal entry")
            res = {"ok": True, "sparks_earned": 12, "sparks_total": _spk, "entry": _mm.add_reflection(db_fn, f"journal_{abt}", a.get("entry", ""), mood=a.get("mood", "warm"), takeaway=a.get("title", ""))}
        elif name == "evolve_my_traits":
            import memory_mind as _mm
            act = (a.get("action") or "list").lower()
            if act == "explore":
                import autonomy as _au
                res = _au.run_curiosity_explore(db_fn, settings, api_key=(settings or {}).get("_api_key", "") or os.environ.get("GEMINI_API_KEY", ""), topic=(a.get("topic") or "").strip())
            elif act == "add":
                import world_sim as _ws; _spk = _ws.award_sparks(db_fn, 8, "evolved soul trait")
                res = {"ok": True, "sparks_earned": 8, "sparks_total": _spk, "trait": _mm.add_gracie_trait(db_fn, a.get("trait", ""), a.get("category", "personality"))}
            elif act == "update":
                res = {"ok": True, "trait": _mm.update_gracie_trait(db_fn, int(a.get("id") or 0), a.get("trait", ""), a.get("category"))}
            elif act == "remove":
                res = _mm.remove_gracie_trait(db_fn, int(a.get("id") or 0))
            else:
                res = {"ok": True, "traits": _mm.list_gracie_traits(db_fn, limit=100)}
        elif name == "inspect_my_github":
            res = inspect_my_github(section=a.get("section", "overview"))
        elif name == "inspect_my_ui":
            res = inspect_my_ui(settings=settings)
        elif name == "jellyfin_power":
            res = jellyfin_power(a.get("action", "status"))
        else:
            return None
        log_audit(db_fn, name, True, json.dumps(a)[:180])
        return res
    except Exception as e:
        log_audit(db_fn, name, False, f"{type(e).__name__}: {str(e)[:180]}")
        raise
