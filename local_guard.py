#!/usr/bin/env python3
"""Gracie v4.2.0 — Local Ollama 3B/4B Model Guardrails & Smart Scaffolding.

Keeps small local models (qwen2.5:3b, llama3.2:3b, qwen3:4b) accurate and on-track:
1. Deterministic script-first intent pre-router (executes clear live tools in Python
   before the 3B/4B model speaks, feeding it verified facts instead of trusting tool JSON).
2. Strict JSON extractor & auto-repair (strips <think>, markdown fences, trailing commas).
3. Context window & prompt budgeter (keeps 3B/4B focused on recent turns + top facts).
4. Sampling tuner & output sanitizer (strips <think> leakage, prevents repetition loops).
"""
import json
import re


def strip_think_tags(text):
    """Remove Qwen3/DeepSeek <think>...</think> reasoning leakage."""
    if not text:
        return ""
    cleaned = re.sub(r"<think>.*?</think>", "", text, flags=re.S | re.I)
    # Handle unclosed <think> if model hit token limit mid-thought
    if "<think>" in cleaned.lower():
        cleaned = re.split(r"<think>", cleaned, maxsplit=1, flags=re.I)[0]
    return cleaned.strip()


def parse_llm_json(raw, required_keys=None, defaults=None):
    """Robustly extract & repair JSON from small local models or Gemini."""
    base = dict(defaults or {})
    if not raw or not isinstance(raw, str):
        return base
    txt = strip_think_tags(raw)
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt.strip(), flags=re.I)
    m = re.search(r"\{.*\}", txt, re.S)
    if not m:
        return base
    blob = m.group(0)
    # Repair common local-LLM JSON mistakes: trailing commas before } or ]
    blob = re.sub(r",\s*([}\]])", r"\1", blob)
    try:
        parsed = json.loads(blob)
    except Exception:
        return base
    if not isinstance(parsed, dict):
        return base
    merged = dict(base)
    merged.update(parsed)
    for k in (required_keys or ()):
        if k not in merged:
            merged[k] = base.get(k)
    return merged


def tuned_local_options(base_opts=None):
    """Keep small 3B/4B models coherent without looping or rambling."""
    opts = dict(base_opts or {})
    opts.setdefault("temperature", 0.7)
    opts.setdefault("top_p", 0.9)
    opts["repeat_penalty"] = max(float(opts.get("repeat_penalty") or 1.12), 1.12)
    opts.setdefault("num_ctx", 4096)
    return opts


_DYNAMIC_MARKERS = (
    "[VERIFIED LIVE DATA",
    "Relevant memories:",
    "Active open loops",
    "[SOMATIC",
)


def prepare_local_messages(messages, max_turns=8, max_system_chars=3200):
    """Budget context for 3B/4B local models while NEVER slicing off live memory/tool blocks."""
    if not messages:
        return []
    sys_msgs = [dict(m) for m in messages if m.get("role") == "system"]
    chat_msgs = [dict(m) for m in messages if m.get("role") != "system"]
    if sys_msgs:
        full = sys_msgs[0].get("content") or ""
        if len(full) > max_system_chars:
            # Find earliest dynamic tail marker so live data, memories & open loops survive intact
            cut = min((full.find(mk) for mk in _DYNAMIC_MARKERS if full.find(mk) != -1), default=-1)
            if cut != -1:
                tail = full[cut:]
                keep_head = max(400, max_system_chars - len(tail) - 4)
                head = full[:cut][:keep_head]
                full = head + "\n\n" + tail
            else:
                full = full[:max_system_chars]
        sys_msgs[0]["content"] = full
        sys_msgs = sys_msgs[:1]
    if len(chat_msgs) > max_turns:
        chat_msgs = chat_msgs[-max_turns:]
    return sys_msgs + chat_msgs


def sanitize_local_output(text):
    """Strip <think> leakage and collapse accidental 3B/4B sentence repetition loops."""
    t = strip_think_tags(text or "")
    # Collapse 3+ identical consecutive lines
    lines = t.splitlines()
    out, prev, streak = [], None, 0
    for ln in lines:
        norm = ln.strip().lower()
        if norm and norm == prev:
            streak += 1
            if streak >= 2:
                continue
        else:
            prev, streak = norm, 0
        out.append(ln)
    return "\n".join(out).strip()


def preroute_local_tools(user_text, settings, db_fn, vitals_fn=None, abilities_mod=None):
    """Deterministic script-first router for local Ollama models.

    Runs clear, unambiguous tools in Python before the 3B/4B model replies,
    returning (context_block, ran_tools) so the model speaks from verified data.
    """
    q = (user_text or "").strip()
    low = q.lower()
    if not q:
        return "", []

    facts = []
    ran = []

    # 1. Pi vitals / hardware health
    if callable(vitals_fn) and re.search(r"\b(pi|blackpi|cpu|ram|memory|temp|temperature|disk|uptime|vitals|how are you running)\b", low):
        try:
            v = vitals_fn()
            facts.append(f"LIVE PI VITALS: {json.dumps(v, default=str)[:500]}")
            ran.append("pi_vitals")
        except Exception:
            pass

    if abilities_mod is None:
        try:
            import abilities as abilities_mod
        except Exception:
            abilities_mod = None

    if abilities_mod is not None:
        # 2. Jellyfin wake / sleep / status
        if "jellyfin" in low and re.search(r"\b(wake|start|turn on|sleep|stop|turn off|status|running)\b", low):
            act = "status"
            if re.search(r"\b(wake|start|turn on)\b", low):
                act = "wake"
            elif re.search(r"\b(sleep|stop|turn off)\b", low):
                act = "sleep"
            try:
                res = abilities_mod.jellyfin_power(act)
                facts.append(f"JELLYFIN POWER ({act}): {json.dumps(res)}")
                ran.append(f"jellyfin_power:{act}")
            except Exception:
                pass

        # 3. Docker container stats
        if re.search(r"\b(docker|containers?|services? running|immich|adguard|vaultwarden)\b", low) and "jellyfin" not in low:
            try:
                ds = abilities_mod.docker_stats()
                facts.append(f"DOCKER STATS: {json.dumps(ds)[:600]}")
                ran.append("docker_stats")
            except Exception:
                pass

        # 4. Reminders / lists read
        if re.search(r"\b(my reminders|what reminders|upcoming reminders|show reminders)\b", low):
            try:
                rm = abilities_mod.manage_reminders(db_fn, action="list")
                facts.append(f"REMINDERS: {json.dumps(rm)[:500]}")
                ran.append("reminders_list")
            except Exception:
                pass

        # 5. Explicit web search
        m_search = re.match(r"^(?:search|google|look up)\s+(?:for\s+)?(.{3,160})$", q, re.I)
        if m_search:
            try:
                ws = abilities_mod.web_search(m_search.group(1).strip(), settings=settings)
                facts.append(f"WEB SEARCH: {json.dumps(ws)[:700]}")
                ran.append("web_search")
            except Exception:
                pass

    if not facts:
        return "", []
    block = (
        "[VERIFIED LIVE DATA FROM BLACKPI2 — answer naturally using these exact facts; do not invent numbers:]\n"
        + "\n".join(facts)
    )
    return block, ran


_TOOL_HINTS = {
    "web_search": ("search", "google", "look up", "news", "price", "latest", "who is", "what is", "weather"),
    "cli_browse": ("http://", "https://", "url", "website", "webpage", "read this link", "browse"),
    "fetch_page": ("http://", "https://", "fetch", "article", "webpage"),
    "manage_reminders": ("remind", "reminder", "alarm", "tomorrow", "later"),
    "manage_lists": ("list", "todo", "to-do", "shopping", "groceries", "checklist"),
    "get_work_schedule": ("shift", "schedule", "work", "family dollar", "off day", "hours"),
    "jellyfin_power": ("jellyfin", "wake jellyfin", "sleep jellyfin", "stop jellyfin", "start jellyfin"),
    "jellyfin_search": ("jellyfin", "movie", "movies", "show", "watch", "library"),
    "docker_stats": ("docker", "container", "immich", "vaultwarden", "services"),
    "adguard_control": ("adguard", "dns", "adblock", "blocklist"),
    "home_assistant": ("light", "lights", "thermostat", "lamp", "switch", "home assistant", "sensor"),
    "usb_read_file": ("file", "usb", "usbdata", "read file", "open file"),
    "usb_write_file": ("save file", "write file", "create file", "usbdata"),
    "list_files": ("list files", "folder", "directory", "usbdata"),
    "run_python": ("calculate", "python", "script", "math", "convert", "compute"),
    "net_diag": ("ping", "network", "dns", "tailscale", "wifi", "ip address"),
    "system_updates": ("update", "upgrade", "apt", "packages", "patches"),
    "propose_to_builder": ("builder", "grok bot", "request", "queue", "suggestion", "upgrade idea", "feature idea"),
    "write_journal_entry": ("journal", "diary", "write down", "how you feel", "what you think of me", "personal space"),
    "self_diagnose": ("debug", "diagnose", "pdt", "logs", "bug", "bugs", "errors", "broken", "self check", "check logs"),
    "world_interact": ("loft", "world", "room", "cafecito", "balcony", "synth", "gift", "sticky note", "lighting", "decorate", "buy", "shop", "catalog", "catalogue", "sparks", "spend", "craft", "build", "rearrange", "crazy", "features", "clock", "wall", "get", "make", "put", "place", "hang", "search", "browse", "workshop", "workbench", "item", "furniture", "tv", "channel", "book", "read", "song", "track", "music", "computer", "watch"),
    "evolve_my_traits": ("trait", "personality", "evolve", "style", "who you are"),
    "inspect_my_github": ("github", "repo", "commit", "commits", "source code", "changelog"),
    "inspect_my_ui": ("ui", "interface", "colors", "theme", "oled", "violet", "amber", "how do you look"),
    "get_vitals": ("pi", "cpu", "ram", "temp", "temperature", "disk", "uptime", "vitals"),
    "memory_save": ("remember", "save this", "don't forget"),
    "search_past_chats": ("earlier", "yesterday", "last week", "we talked about", "past chat"),
}

def prune_tools_for_local(user_text, tools, max_tools=4):
    """Dynamic tool pruning for 3B/4B local models: pass only 0-4 relevant tools."""
    if not tools or not (user_text or "").strip():
        return []
    low = user_text.lower()
    picked = []
    for t in tools:
        fn = (t.get("function") or {}).get("name") or t.get("name") or ""
        hints = _TOOL_HINTS.get(fn)
        if hints and any(h in low for h in hints):
            picked.append(t)
        if len(picked) >= max_tools:
            break
    return picked


_LOFT_ROLEPLAY_RE = re.compile(
    r"(?i)\b(?:just (?:bought|crafted|built|made|placed|mounted|brewed|switched|cycled)|"
    r"officially (?:built|crafted|bought|mounted|placed)|"
    r"fired up the soldering|soldering iron is hot|put together a|mounted on the wall|"
    r"cycled the loft lighting|switched the (?:loft )?lights|spent \d+ sparks|dropped \d+ sparks|"
    r"is (?:now )?(?:built|crafted|mounted|placed) (?:on|in|at) (?:the|my) (?:wall|desk|loft|apartment|couch|balcony))\b"
)

def detect_loft_roleplay(reply_text, tools_used):
    """Return True if Gracie claimed she modified her 2D loft without calling world_interact."""
    if not reply_text:
        return False
    used = set(tools_used or ())
    if "world_interact" in used:
        return False
    return bool(_LOFT_ROLEPLAY_RE.search(reply_text))


_FORCE_LOFT_USER_RE = re.compile(
    r"(?i)\b(?:build|craft|invent|buy|purchase|brew|make)\s+(?:the|a|an|that|yourself|you)?\s*(?:clock|nixie|cafecito|coffee|arcade|cat|bed|lamp|poster|vinyl|synth|pdt|mirror|rug|bookshelf|fridge|hammock|telescope|koi|guitar|candle|lights|tape|box|crown|plant|bonsai|item|something|anything|custom)\b|"
    r"\b(?:switch|cycle|turn|change|watch|read|play|spin|open|use|check)\s+(?:on\s+)?(?:the\s+|your\s+|a\s+)?(?:loft\s+)?(?:lights|lighting|music|synth|tv|channel|song|track|vinyl|book|computer|clock)\b"
)

def wants_forced_loft_tool(user_text):
    return bool(user_text and _FORCE_LOFT_USER_RE.search(user_text))
