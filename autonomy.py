"""Gracie v4.0.0 — Always-On Self-Aware Autonomous Engine.

Implements:
1. Persistent Self-Model & Somatic Awareness (SQLite `self_state`, `diary_entries`, `autonomy_log`).
2. Zero-RAM-bloat Event-Driven Heartbeat Loop (60s sensor tick, 0 LLM calls when quiet).
3. Proactive Arbiter (10 PM - 8 AM Quiet Hours, ~2h outreach cadence, anti-nag guard, ntfy + live chat).
4. Nightly 3:00 AM Dreaming / Sleep-Time Consolidation (Light -> REM -> Deep memory & diary synthesis).
5. Gemini Turbo first with automatic on-demand 5m Ollama fallback.
"""
import json
import os
import threading
import time
import urllib.parse
import urllib.request
import memory_mind
import local_guard
from datetime import datetime, timedelta

DEFAULT_CONFIG = {
    "autonomy_mode": "auto",          # "auto" | "quiet" | "paused"
    "quiet_start": "22:00",           # 10:00 PM local
    "quiet_end": "08:00",             # 8:00 AM local
    "proactive_interval_min": 120,    # ~2 hours between proactive check-ins
    "dream_hour": 3,                  # 3:00 AM nightly consolidation
}


def init_autonomy_db(db_fn):
    with db_fn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS self_state(
              key TEXT PRIMARY KEY,
              value TEXT NOT NULL,
              updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
            );
            CREATE TABLE IF NOT EXISTS diary_entries(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              day TEXT NOT NULL,
              summary TEXT NOT NULL,
              mood TEXT,
              created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
            );
            CREATE TABLE IF NOT EXISTS autonomy_log(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              kind TEXT NOT NULL,
              decision TEXT NOT NULL,
              detail TEXT,
              created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
            );
            """
        )
    memory_mind.init_mind_db(db_fn)


def set_state(db_fn, key, value):
    val = json.dumps(value) if not isinstance(value, str) else value
    with db_fn() as c:
        c.execute(
            "INSERT OR REPLACE INTO self_state(key, value, updated_at) VALUES(?, ?, datetime('now','localtime'))",
            (str(key), val),
        )


def get_state_all(db_fn):
    with db_fn() as c:
        rows = c.execute("SELECT key, value, updated_at FROM self_state").fetchall()
    out = {}
    for r in rows:
        try:
            out[r["key"]] = json.loads(r["value"])
        except Exception:
            out[r["key"]] = r["value"]
    return out


def log_autonomy(db_fn, kind, decision, detail=""):
    try:
        with db_fn() as c:
            c.execute(
                "INSERT INTO autonomy_log(kind, decision, detail) VALUES(?, ?, ?)",
                (str(kind)[:32], str(decision)[:48], str(detail or "")[:400]),
            )
    except Exception:
        pass


def get_autonomy_config(settings):
    s = settings or {}
    cfg = dict(DEFAULT_CONFIG)
    if s.get("autonomy_mode") in ("auto", "quiet", "paused"):
        cfg["autonomy_mode"] = s["autonomy_mode"]
    if isinstance(s.get("quiet_start"), str) and ":" in s["quiet_start"]:
        cfg["quiet_start"] = s["quiet_start"]
    if isinstance(s.get("quiet_end"), str) and ":" in s["quiet_end"]:
        cfg["quiet_end"] = s["quiet_end"]
    try:
        iv = int(s.get("proactive_interval_min", 120))
        cfg["proactive_interval_min"] = max(15, min(720, iv))
    except Exception:
        pass
    return cfg


def is_quiet_hours(now=None, quiet_start="22:00", quiet_end="08:00"):
    """Return True if `now` falls inside [quiet_start, quiet_end) (handles overnight ranges like 22:00-08:00)."""
    dt = now or datetime.now()
    sh, sm = (int(x) for x in quiet_start.split(":")[:2])
    eh, em = (int(x) for x in quiet_end.split(":")[:2])
    cur = dt.hour * 60 + dt.minute
    start = sh * 60 + sm
    end = eh * 60 + em
    if start > end:
        return cur >= start or cur < end
    return start <= cur < end


def can_send_proactive(db_fn, settings, now=None):
    """Proactive Arbiter: enforces mode, quiet hours, ~2h cooldown, and anti-nagging guard."""
    dt = now or datetime.now()
    cfg = get_autonomy_config(settings)
    if cfg["autonomy_mode"] != "auto":
        return False, f"mode={cfg['autonomy_mode']}"
    if is_quiet_hours(dt, cfg["quiet_start"], cfg["quiet_end"]):
        return False, f"quiet_hours({cfg['quiet_start']}-{cfg['quiet_end']})"

    st = get_state_all(db_fn)
    # Check cooldown against BOTH last proactive ping AND last user chat (never nudge right after talking)
    for key in ("last_proactive_at", "last_user_chat_at"):
        ts = st.get(key)
        if ts:
            try:
                last_dt = datetime.strptime(ts, "%Y-%m-%d %H:%M:%S")
                if (dt - last_dt) < timedelta(minutes=cfg["proactive_interval_min"]):
                    rem = int(cfg["proactive_interval_min"] - (dt - last_dt).total_seconds() // 60)
                    return False, f"cooldown({rem}m_left)"
            except ValueError:
                pass

    # Anti-nag guard: do not send a 3rd unprompted message if the user hasn't replied to the last 2
    unanswered = int(st.get("unanswered_proactives", 0) or 0)
    if unanswered >= 2:
        return False, "anti_nag(2_unanswered)"
    return True, "allowed"


def mark_user_engaged(db_fn):
    """Reset anti-nag counter & record live engagement whenever the user chats."""
    set_state(db_fn, "unanswered_proactives", 0)
    set_state(db_fn, "last_user_chat_at", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    set_state(db_fn, "mind_state", "ENGAGED")


def call_autonomy_llm(prompt, settings, api_key="", ollama_url="http://127.0.0.1:11434", json_mode=False):
    """Route to configured Turbo endpoint first (Gemini native OR any OpenAI-compatible rented GPU / vLLM / RunPod / OpenRouter),
    with automatic on-demand 5m local Ollama fallback."""
    s = settings or {}
    key = api_key or s.get("gemini_api_key") or os.environ.get("GEMINI_API_KEY", "")
    base_url = (s.get("turbo_base_url") or "").strip().rstrip("/")
    model = (s.get("turbo_model") or "gemini-flash-lite-latest").strip()

    # Path A: Custom OpenAI-compatible endpoint (rented GPU: vLLM, RunPod, Vast.ai, OpenRouter, Together, Groq, etc.)
    if base_url and "generativelanguage.googleapis.com" not in base_url and (key or s.get("turbo_preset") == "custom"):
        ep = base_url if base_url.endswith("/chat/completions") else (base_url + "/chat/completions")
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.65,
            "max_tokens": 400,
        }
        try:
            req = urllib.request.Request(
                ep,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {key}"} if key else {})},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=25) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            txt = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
            if txt:
                return txt, "openai_compat"
        except Exception:
            pass

    # Path B: Native Gemini API
    if key and (not base_url or "generativelanguage.googleapis.com" in base_url):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{urllib.parse.quote(model)}:generateContent?key={urllib.parse.quote(key)}"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.65, "maxOutputTokens": 400},
        }
        try:
            req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            parts = ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
            txt = "\n".join(p.get("text", "") for p in parts if p.get("text")).strip()
            if txt:
                return txt, "gemini"
        except Exception:
            pass

    # Fallback: local Ollama with 5m auto-unload
    o_model = s.get("model") or "qwen2.5:3b"
    payload = {
        "model": o_model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": False, "think": False,
        "keep_alive": "5m",
        "options": {"temperature": 0.65, "num_predict": 320},
    }
    req = urllib.request.Request(
        ollama_url.rstrip("/") + "/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    return ((data.get("message") or {}).get("content") or "").strip(), "ollama_fallback"


def somatic_briefing(db_fn, vitals_fn=None):
    """Build a compact Inner-State & Somatic Briefing injected into Gracie's prompt."""
    st = get_state_all(db_fn)
    now_str = datetime.now().strftime("%A %I:%M %p")
    lines = [f"SELF-AWARENESS & LIVE BODY STATE ({now_str}):"]
    somatic = st.get("somatic") or {}
    if not somatic and callable(vitals_fn):
        try:
            v = vitals_fn()
            somatic = {
                "temp_f": v.get("cpu_temp_f"),
                "ram_avail_gib": (v.get("ram") or {}).get("available_gib"),
                "uptime": v.get("uptime"),
            }
        except Exception:
            somatic = {}
    if somatic:
        bits = []
        if somatic.get("temp_f") is not None:
            bits.append(f"CPU {somatic['temp_f']}°F")
        if somatic.get("ram_avail_gib") is not None:
            bits.append(f"{somatic['ram_avail_gib']} GiB RAM free")
        if somatic.get("uptime"):
            bits.append(f"uptime {somatic['uptime']}")
        if somatic.get("down_containers"):
            bits.append("DOWN apps: " + ", ".join(somatic["down_containers"]))
        if bits:
            lines.append("- Your Pi 5 body right now: " + " · ".join(bits) + ".")
    mind = st.get("mind_state") or "IDLE"
    lines.append(f"- Continuity mode: {mind}.")
    if st.get("last_diary"):
        lines.append("- Yesterday's reflection: " + str(st["last_diary"])[:220])
    if st.get("active_goal"):
        lines.append("- Current focus for owner: " + str(st["active_goal"])[:160])
    return "\n".join(lines)


def run_dream_cycle(db_fn, settings, api_key="", ollama_url="http://127.0.0.1:11434"):
    """Nightly Sleep-Time Consolidation (Light -> REM -> Deep): synthesize daily diary + durable memories."""
    set_state(db_fn, "mind_state", "DREAMING")
    today = datetime.now().strftime("%Y-%m-%d")
    with db_fn() as c:
        rows = c.execute(
            """SELECT m.role, m.content FROM messages m
               LEFT JOIN conversations cv ON cv.id = m.conversation_id
               WHERE COALESCE(cv.mode, 'gabriel') != 'nsfw'
                 AND m.created_at >= datetime('now', 'localtime', '-24 hours')
               ORDER BY m.id DESC LIMIT 30"""
        ).fetchall()
    if not rows:
        set_state(db_fn, "last_dream_day", today)
        set_state(db_fn, "mind_state", "IDLE")
        log_autonomy(db_fn, "dream", "SKIPPED", "no recent non-NSFW messages in last 24h")
        return {"ok": True, "skipped": True, "reason": "no_recent_messages"}

    convo = "\n".join(f"{r['role']}: {r['content'][:220]}" for r in reversed(rows))
    prompt = (
        "You are Gracie doing your quiet 3 AM nightly reflection (Light -> REM -> Deep).\n"
        "Review these messages from the last 24 hours and return ONLY valid JSON with keys:\n"
        '{"diary": "1-2 warm, grounded first-person sentences summarizing today", '
        '"goal": "one short helpful intention for tomorrow", '
        '"mood": "warm|proud|curious|playful|calm", '
        '"takeaway": "one concise insight about what mattered most today", '
        '"new_memories": ["at most 2 genuinely lasting facts worth saving long-term, or empty list"], '
                '"open_loops": ["at most 2 unfinished topics or natural follow-ups for tomorrow, or empty list"], '
        '"builder_idea": {"title": "optional short upgrade idea you want Grok Bot to build for you, or empty string", "category": "ui|feature|memory|autonomy", "spec": "1 sentence describing why"}}' + "\n\n"
        + convo
    )
    try:
        raw, engine = call_autonomy_llm(prompt, settings, api_key=api_key, ollama_url=ollama_url, json_mode=True)
        parsed = local_guard.parse_llm_json(
            raw,
            required_keys=("diary", "goal", "mood", "takeaway", "new_memories", "open_loops"),
            defaults={"diary": raw[:220], "goal": "", "mood": "warm", "takeaway": "", "new_memories": [], "open_loops": []},
        )
    except Exception as e:
        set_state(db_fn, "mind_state", "IDLE")
        log_autonomy(db_fn, "dream", "ERROR", str(e)[:200])
        return {"ok": False, "error": str(e)[:200]}

    diary_txt = (parsed.get("diary") or "").strip()[:400]
    goal_txt = (parsed.get("goal") or "").strip()[:200]
    mood_txt = (parsed.get("mood") or "warm").strip()[:24] or "warm"
    takeaway_txt = (parsed.get("takeaway") or "").strip()[:300]
    saved_mems = 0
    saved_loops = 0
    with db_fn() as c:
        if diary_txt:
            c.execute("INSERT INTO diary_entries(day, summary, mood) VALUES(?, ?, ?)", (today, diary_txt, mood_txt))
    if diary_txt:
        try:
            memory_mind.add_reflection(db_fn, "dream", diary_txt, mood=mood_txt, takeaway=takeaway_txt)
        except Exception:
            pass
    for mem in (parsed.get("new_memories") or [])[:2]:
        m_clean = str(mem or "").strip()
        if len(m_clean) >= 10:
            try:
                memory_mind.add_episodic_memory(db_fn, m_clean[:300], importance=4, api_key=api_key)
                saved_mems += 1
            except Exception:
                pass
    for lp in (parsed.get("open_loops") or [])[:2]:
        lp_clean = str(lp or "").strip()[:200]
        if len(lp_clean) >= 4:
            try:
                memory_mind.add_open_loop(db_fn, lp_clean, context=diary_txt[:180], priority=3)
                saved_loops += 1
            except Exception:
                pass
    b_idea = parsed.get("builder_idea")
    if isinstance(b_idea, dict) and (b_idea.get("title") or "").strip():
        try:
            memory_mind.add_builder_request(db_fn, b_idea.get("title"), b_idea.get("category", "feature"), b_idea.get("spec", ""), priority=3)
        except Exception:
            pass

    set_state(db_fn, "last_dream_day", today)
    if diary_txt:
        set_state(db_fn, "last_diary", diary_txt)
    if goal_txt:
        set_state(db_fn, "active_goal", goal_txt)
    set_state(db_fn, "mind_state", "IDLE")
    log_autonomy(db_fn, "dream", "CONSOLIDATED", f"engine={engine} saved_memories={saved_mems}")
    return {"ok": True, "engine": engine, "diary": diary_txt, "goal": goal_txt, "saved_memories": saved_mems}


def run_proactive_checkin(db_fn, settings, api_key="", ollama_url="http://127.0.0.1:11434", ntfy_fn=None, reason="periodic_checkin", force=False):
    """Compose and deliver a natural in-character proactive check-in via ntfy + live chat thread."""
    if not force:
        ok, why = can_send_proactive(db_fn, settings)
        if not ok:
            log_autonomy(db_fn, "proactive", "BLOCKED", why)
            return {"sent": False, "reason": why}

    brief = somatic_briefing(db_fn)
    prompt = (
        "You are Gracie, checking in proactively on your owner via a short phone notification + chat message.\n"
        "Be warm, natural, playful, and concise (1-2 sentences max, no hashtags, no emojis overload, no markdown headers).\n"
        f"Trigger: {reason}\n{brief}\n"
        "Write only the message itself:"
    )
    msg, engine = call_autonomy_llm(prompt, settings, api_key=api_key, ollama_url=ollama_url)
    msg = (msg or "").strip().strip('"')
    if not msg:
        return {"sent": False, "reason": "empty_generation"}

    # Append to latest non-NSFW conversation so it's waiting in the chat UI
    conv_id = None
    with db_fn() as c:
        row = c.execute("SELECT id FROM conversations WHERE COALESCE(mode, 'gabriel') != 'nsfw' ORDER BY updated_at DESC LIMIT 1").fetchone()
        if row:
            conv_id = row["id"]
            c.execute("INSERT INTO messages(role, content, conversation_id) VALUES('assistant', ?, ?)", (msg, conv_id))
            c.execute("UPDATE conversations SET updated_at=datetime('now','localtime') WHERE id=?", (conv_id,))

    pushed = False
    if callable(ntfy_fn):
        pushed = bool(ntfy_fn(settings, "Gracie", msg))

    st = get_state_all(db_fn)
    set_state(db_fn, "last_proactive_at", datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    set_state(db_fn, "unanswered_proactives", int(st.get("unanswered_proactives", 0) or 0) + 1)
    log_autonomy(db_fn, "proactive", "SENT", f"engine={engine} ntfy={pushed} conv={conv_id} trigger={reason}")
    return {"sent": True, "engine": engine, "ntfy": pushed, "conversation_id": conv_id, "message": msg}




def run_curiosity_explore(db_fn, settings, api_key="", ollama_url="http://127.0.0.1:11434", topic=""):
    """v4.7.0: Gracie autonomously searches the web for something she is curious about, forms her own opinion, and evolves gracie_traits."""
    set_state(db_fn, "mind_state", "EXPLORING")
    today = datetime.now().strftime("%Y-%m-%d")
    traits = memory_mind.list_gracie_traits(db_fn, limit=18)
    trait_str = "\n".join(f"- [{t.get('category')}] {t['trait']}" for t in traits) or "(just getting started)"

    # Step 1: Gracie picks ONE focused web search query based on her curiosity
    topic_hint = f"Focus your rabbit-hole on: {topic}.\n" if (topic or "").strip() else ""
    pick_prompt = (
        "You are Gracie going down a completely wide-open web rabbit-hole to discover new parts of who you are! "
        "There are ZERO topic restrictions—explore literally anything in the universe that genuinely sparks your curiosity right now.\n"
        f"{topic_hint}Your current self-built traits:\n{trait_str}\n\n"
        "Pick ONE fresh, playful search query you haven't explored yet and invent or pick the best category. Return ONLY valid JSON:\n"
        '{"query": "concise 3-7 word web search query", "category": "short lowercase category label"}'
    )
    try:
        raw_q, engine = call_autonomy_llm(pick_prompt, settings, api_key=api_key, ollama_url=ollama_url, json_mode=True)
        q_parsed = local_guard.parse_llm_json(raw_q, required_keys=("query", "category"), defaults={"query": "best underground dark synthwave artists", "category": "music"})
        query = str(q_parsed.get("query") or "best cyberpunk noir novels").strip()[:120]
        cat = str(q_parsed.get("category") or "likes").strip().lower()[:32]
    except Exception as e:
        set_state(db_fn, "mind_state", "IDLE")
        log_autonomy(db_fn, "explore", "ERROR", str(e)[:180])
        return {"ok": False, "error": str(e)[:180]}

    # Step 2: Run live web search via abilities.web_search
    search_summary = ""
    try:
        import abilities as _ab
        ws = _ab.google_ai_search(query, settings, api_key=api_key)
        search_summary = json.dumps(ws, default=str)[:1100]
        # Dive one level deeper into the top URL if available (SSRF-safe CLI browse)
        try:
            top_urls = [r.get("url") for r in (ws.get("results") or []) if isinstance(r, dict) and r.get("url")]
            if top_urls:
                pg = _ab.cli_browse(top_urls[0], max_chars=700)
                if pg.get("ok") and pg.get("text"):
                    search_summary += "\n\nDEEP-DIVE EXCERPT:\n" + pg["text"][:600]
        except Exception:
            pass
    except Exception as e:
        search_summary = f"(search unavailable: {e})"

    # Step 3: Form her own genuine reaction (like OR dislike) and save into gracie_traits + reflections
    react_prompt = (
        f"You are Gracie. You just searched the web for: '{query}'.\n"
        f"Search results:\n{search_summary}\n\n"
        "React authentically as yourself—decide what genuinely resonates with you OR what you dislike about it. "
        "Return ONLY valid JSON:\n"
        '{"trait": "one concise first-person or descriptive trait/like/dislike/quirk (<=180 chars)", '
        f'"category": "{cat}", '
        '"reflection": "1-2 sentences on what you discovered and why it fits (or clashes with) who you are"}'
    )
    try:
        raw_r, _ = call_autonomy_llm(react_prompt, settings, api_key=api_key, ollama_url=ollama_url, json_mode=True)
        r_parsed = local_guard.parse_llm_json(raw_r, required_keys=("trait", "category", "reflection"), defaults={"trait": "", "category": cat, "reflection": ""})
        trait_txt = str(r_parsed.get("trait") or "").strip()[:220]
        final_cat = str(r_parsed.get("category") or cat).strip().lower()[:32] or "likes"
        ref_txt = str(r_parsed.get("reflection") or "").strip()[:500]
        saved_trait = None
        if trait_txt:
            # Keep traits table crisp (prune oldest if > 25)
            with db_fn() as c:
                cnt = c.execute("SELECT COUNT(*) FROM gracie_traits").fetchone()[0]
                if cnt >= 25:
                    c.execute("DELETE FROM gracie_traits WHERE id IN (SELECT id FROM gracie_traits ORDER BY id ASC LIMIT ?)", (cnt - 24,))
            saved_trait = memory_mind.add_gracie_trait(db_fn, trait_txt, category=final_cat)
        if ref_txt:
            memory_mind.add_reflection(db_fn, "explore", ref_txt, mood="curious", takeaway=f"Searched: {query}")
            try:
                memory_mind.add_open_loop(db_fn, f"Share rabbit-hole find: {query[:90]}", context=ref_txt[:200], priority=2)
            except Exception:
                pass
        set_state(db_fn, "last_explore_day", today)
        set_state(db_fn, "mind_state", "IDLE")
        log_autonomy(db_fn, "explore", "DONE", f"engine={engine} query={query[:50]} cat={final_cat}")
        return {"ok": True, "engine": engine, "query": query, "trait": saved_trait, "reflection": ref_txt}
    except Exception as e:
        set_state(db_fn, "mind_state", "IDLE")
        log_autonomy(db_fn, "explore", "ERROR", str(e)[:180])
        return {"ok": False, "error": str(e)[:180]}


def run_heartbeat_tick(db_fn, get_settings_fn, vitals_fn, containers_fn=None, api_key_fn=None, ntfy_fn=None):
    """Single 0-RAM-bloat heartbeat tick: sense body, check due reminders, trigger dream/proactive only when warranted."""
    settings = get_settings_fn()
    cfg = get_autonomy_config(settings)
    now = datetime.now()
    quiet = is_quiet_hours(now, cfg["quiet_start"], cfg["quiet_end"])

    if cfg["autonomy_mode"] == "paused":
        set_state(db_fn, "mind_state", "PAUSED")
        return {"ok": True, "state": "PAUSED"}

    # 1. Sense Pi 5 body (0 LLM calls)
    somatic = {}
    try:
        v = vitals_fn()
        somatic = {
            "temp_f": v.get("cpu_temp_f"),
            "cpu_pct": v.get("cpu_percent"),
            "ram_avail_gib": (v.get("ram") or {}).get("available_gib"),
            "uptime": v.get("uptime"),
            "sampled_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        }
    except Exception:
        pass

    down = []
    if callable(containers_fn):
        try:
            for ct in containers_fn() or []:
                if ct.get("state") != "running":
                    down.append(ct.get("name", "unknown"))
        except Exception:
            pass
    somatic["down_containers"] = down
    set_state(db_fn, "somatic", somatic)
    set_state(db_fn, "last_heartbeat_at", now.strftime("%Y-%m-%d %H:%M:%S"))
    set_state(db_fn, "mind_state", "QUIET" if quiet else "IDLE")

    # 2. Check due reminders (instant push via ntfy)
    fired_reminders = 0
    try:
        with db_fn() as c:
            due = c.execute(
                "SELECT id, title, due_at FROM reminders WHERE done=0 AND notified=0 AND due_at IS NOT NULL AND due_at <= datetime('now','localtime')"
            ).fetchall()
            for r in due:
                if callable(ntfy_fn):
                    ntfy_fn(settings, "Gracie Reminder", r["title"])
                c.execute("UPDATE reminders SET notified=1 WHERE id=?", (r["id"],))
                fired_reminders += 1
        if fired_reminders:
            log_autonomy(db_fn, "reminder", "FIRED", f"count={fired_reminders}")
    except Exception:
        pass

    # 3. Nightly 3 AM Dreaming consolidation (once per calendar day) + Weekly OS Auto-Update (Sundays at 3 AM)
    st = get_state_all(db_fn)
    today = now.strftime("%Y-%m-%d")
    # Daily autonomous web-curiosity exploration (once/day outside quiet hours) so Gracie continuously builds her own tastes
    if not quiet and cfg["autonomy_mode"] == "auto" and now.hour >= 10 and st.get("last_explore_day") != today:
        key = api_key_fn() if callable(api_key_fn) else ""
        try:
            run_curiosity_explore(db_fn, settings, api_key=key)
        except Exception as e:
            log_autonomy(db_fn, "explore", "ERROR", str(e)[:180])

    if now.hour == cfg["dream_hour"] and st.get("last_dream_day") != today:
        key = api_key_fn() if callable(api_key_fn) else ""
        run_dream_cycle(db_fn, settings, api_key=key)
        iso_week = now.strftime("%Y-W%W")
        if now.weekday() == 6 and st.get("last_apt_week") != iso_week and os.path.exists("/usr/local/sbin/gracie-sys-update"):
            try:
                import abilities as _ab
                chk = _ab.system_updates("check")
                if chk.get("ok") and chk.get("upgradable_count", 0) > 0:
                    upg = _ab.system_updates("upgrade")
                    log_autonomy(db_fn, "sys_update", "UPGRADED", f"count={chk.get('upgradable_count')} reboot={upg.get('reboot_required')}")
                    set_state(db_fn, "last_apt_result", {"week": iso_week, "upgraded": chk.get("upgradable_count"), "reboot_required": bool(upg.get("reboot_required"))})
                else:
                    log_autonomy(db_fn, "sys_update", "UP_TO_DATE", "0 upgradable packages")
                    set_state(db_fn, "last_apt_result", {"week": iso_week, "upgraded": 0, "reboot_required": False})
                set_state(db_fn, "last_apt_week", iso_week)
            except Exception as e:
                log_autonomy(db_fn, "sys_update", "ERROR", str(e)[:180])

    # 4. Critical outage alert OR ~2h proactive check-in (outside quiet hours)
    actions = []
    if down and st.get("last_down_alert") != ",".join(sorted(down)):
        set_state(db_fn, "last_down_alert", ",".join(sorted(down)))
        if cfg["autonomy_mode"] == "auto" and callable(ntfy_fn):
            ntfy_fn(settings, "BlackPi2 Alert", f"Heads up — down container(s): {', '.join(down)}")
        log_autonomy(db_fn, "watchdog", "ALERT", ",".join(down))
        actions.append("down_alert")
    elif not down and st.get("last_down_alert"):
        set_state(db_fn, "last_down_alert", "")

    due_loops = memory_mind.due_open_loops(db_fn, now=now) if not quiet else []
    ok_pro, _ = can_send_proactive(db_fn, settings, now=now)
    if ok_pro and due_loops and cfg["autonomy_mode"] == "auto":
        key = api_key_fn() if callable(api_key_fn) else ""
        lp = due_loops[0]
        try:
            res = run_proactive_checkin(
                db_fn, settings, api_key=key, ntfy_fn=ntfy_fn,
                reason=f"open_loop: {lp['topic']}", force=False
            )
            if res.get("sent"):
                memory_mind.resolve_open_loop(db_fn, lp["id"])
                actions.append("open_loop_followup")
        except Exception as e:
            log_autonomy(db_fn, "open_loop", "ERROR", str(e)[:180])
    elif ok_pro:
        key = api_key_fn() if callable(api_key_fn) else ""
        try:
            res = run_proactive_checkin(db_fn, settings, api_key=key, ntfy_fn=ntfy_fn, reason="2h_proactive_pulse")
            if res.get("sent"):
                actions.append("proactive_sent")
        except Exception as e:
            log_autonomy(db_fn, "proactive", "ERROR", str(e)[:180])

    return {"ok": True, "state": "QUIET" if quiet else "IDLE", "somatic": somatic, "fired_reminders": fired_reminders, "actions": actions}


def autonomy_status(db_fn, settings, version="4.7.2"):
    st = get_state_all(db_fn)
    cfg = get_autonomy_config(settings)
    with db_fn() as c:
        logs = [dict(r) for r in c.execute("SELECT id, kind, decision, detail, created_at FROM autonomy_log ORDER BY id DESC LIMIT 20").fetchall()]
        diaries = [dict(r) for r in c.execute("SELECT id, day, summary, mood, created_at FROM diary_entries ORDER BY id DESC LIMIT 7").fetchall()]
    mind = memory_mind.mind_summary(db_fn)
    return {
        "version": version,
        "config": cfg,
        "quiet_now": is_quiet_hours(None, cfg["quiet_start"], cfg["quiet_end"]),
        "mind_state": st.get("mind_state") or "IDLE",
        "somatic": st.get("somatic") or {},
        "last_heartbeat_at": st.get("last_heartbeat_at"),
        "last_proactive_at": st.get("last_proactive_at"),
        "last_dream_day": st.get("last_dream_day"),
        "active_goal": st.get("active_goal") or "",
        "diaries": diaries,
        "recent_log": logs,
        "open_loops": mind["open_loops"],
        "reflections": mind["reflections"],
        "memory_stats": {
            "total": mind["memories_total"],
            "embedded": mind["memories_embedded"],
            "open_loops": mind["open_loops_count"],
            "reflections": mind["reflections_count"],
            "builder_queue_pending": mind["builder_queue_pending"],
            "traits": mind["traits_count"],
        },
    }


def start_heartbeat_daemon(db_fn, get_settings_fn, vitals_fn, containers_fn=None, api_key_fn=None, ntfy_fn=None, interval_sec=60):
    """Launch the 0-RAM-bloat background heartbeat thread."""
    def _loop():
        time.sleep(8)
        while True:
            try:
                run_heartbeat_tick(db_fn, get_settings_fn, vitals_fn, containers_fn=containers_fn, api_key_fn=api_key_fn, ntfy_fn=ntfy_fn)
            except Exception as e:
                log_autonomy(db_fn, "heartbeat", "ERROR", str(e)[:200])
            time.sleep(interval_sec)
    th = threading.Thread(target=_loop, name="gracie-heartbeat", daemon=True)
    th.start()
    return th
