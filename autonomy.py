"""Gracie v4.0.0 — Always-On Self-Aware Autonomous Engine.

Implements:
1. Persistent Self-Model & Somatic Awareness (SQLite `self_state`, `diary_entries`, `autonomy_log`).
2. Zero-RAM-bloat Event-Driven Heartbeat Loop (60s sensor tick, 0 LLM calls when quiet).
3. Proactive Arbiter (10 PM - 8 AM Quiet Hours, ~2h outreach cadence, anti-nag guard, ntfy + live chat).
4. Nightly 3:00 AM Dreaming / Sleep-Time Consolidation (Light -> REM -> Deep memory & diary synthesis).
5. Gemini Turbo first with automatic on-demand 5m Ollama fallback.
"""
import json
import re
import os
import threading
import time
import urllib.parse
import urllib.request
import memory_mind
import world_sim
import local_guard
from datetime import datetime, timedelta

DEFAULT_CONFIG = {
    "autonomy_mode": "auto",          # "auto" | "quiet" | "paused"
    "quiet_start": "22:00",           # 10:00 PM local
    "quiet_end": "08:00",             # 8:00 AM local
    "proactive_interval_min": 120,    # ~2 hours between proactive check-ins
    "dream_hour": 3,                  # 3:00 AM nightly consolidation
    "free_time_interval_min": 90,     # Autonomous free-time session every ~90m outside quiet hours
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
    world_sim.init_world_db(db_fn)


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




def _wiki_fallback_search(query, max_chars=1400):
    """Reliable zero-429 fallback using DuckDuckGo HTML + Wikipedia API (full & shortened query) + DDG Instant."""
    import urllib.parse, html as _html
    out = []
    sources = []
    # 1. DuckDuckGo HTML search (works on niche multi-word queries)
    try:
        q_ddg = urllib.parse.urlencode({"q": str(query or "")[:120]})
        req_d = urllib.request.Request(
            f"https://html.duckduckgo.com/html/?{q_ddg}",
            headers={"User-Agent": "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 Chrome/126.0 Safari/537.36"}
        )
        with urllib.request.urlopen(req_d, timeout=10) as rd:
            h = rd.read().decode("utf-8", "ignore")
        links = re.findall(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', h, re.S)
        snips = re.findall(r'class="result__snippet"[^>]*>(.*?)</(?:a|div)>', h, re.S)
        for i, (u, t) in enumerate(links[:3]):
            clean_t = _html.unescape(re.sub(r"<[^>]+>", "", t)).strip()
            clean_s = _html.unescape(re.sub(r"<[^>]+>", "", snips[i])).strip() if i < len(snips) else ""
            if "uddg=" in u:
                m_u = re.search(r"uddg=([^&]+)", u)
                if m_u:
                    u = urllib.parse.unquote(m_u.group(1))
            if clean_t and u.startswith("http"):
                sources.append({"title": clean_t, "url": u})
                out.append(f"WEB ({clean_t} — {u}):\n{clean_s}")
    except Exception:
        pass
    # 2. Wikipedia API (try full query, then shorten to first 3 core words for niche topics)
    try:
        words = [w for w in re.split(r"\s+", str(query or "").strip()) if len(w) > 2]
        candidates = [str(query or "")[:120]]
        if len(words) > 3:
            candidates.append(" ".join(words[:3]))
        if len(words) > 2:
            candidates.append(" ".join(words[:2]))
        hits = []
        for cand in candidates:
            q = urllib.parse.quote(cand)
            url = f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={q}&srlimit=3&format=json"
            req = urllib.request.Request(url, headers={"User-Agent": "GraciePiCompanion/4.11 (homelab curiosity)"})
            with urllib.request.urlopen(req, timeout=10) as r:
                data = json.loads(r.read().decode("utf-8", "ignore"))
            hits = (data.get("query") or {}).get("search") or []
            if hits:
                break
        if hits:
            title = hits[0].get("title") or ""
            if title:
                t_enc = urllib.parse.quote(title)
                surl = f"https://en.wikipedia.org/w/api.php?action=query&prop=extracts&exintro=1&explaintext=1&titles={t_enc}&format=json"
                req2 = urllib.request.Request(surl, headers={"User-Agent": "GraciePiCompanion/4.11 (homelab curiosity)"})
                with urllib.request.urlopen(req2, timeout=10) as r2:
                    d2 = json.loads(r2.read().decode("utf-8", "ignore"))
                pages = (d2.get("query") or {}).get("pages") or {}
                for pg in pages.values():
                    ext = (pg.get("extract") or "").strip()
                    if ext:
                        page_url = "https://en.wikipedia.org/wiki/" + urllib.parse.quote(title.replace(" ", "_"))
                        sources.append({"title": title, "url": page_url})
                        out.append(f"WIKIPEDIA ({title} — {page_url}):\n{ext[:1000]}")
                        break
    except Exception:
        pass
    if not out:
        try:
            q = urllib.parse.quote(str(query or "")[:120])
            durl = f"https://api.duckduckgo.com/?q={q}&format=json&no_html=1&skip_disambig=1"
            req = urllib.request.Request(durl, headers={"User-Agent": "GraciePiCompanion/4.11"})
            with urllib.request.urlopen(req, timeout=8) as r:
                dd = json.loads(r.read().decode("utf-8", "ignore"))
            ab = (dd.get("AbstractText") or "").strip()
            if ab:
                su = dd.get("AbstractURL") or ""
                sources.append({"title": dd.get("Heading") or query, "url": su})
                out.append(f"DUCKDUCKGO ({dd.get('Heading') or query} — {su}):\n{ab[:900]}")
        except Exception:
            pass
    return ("\n\n".join(out)[:max_chars], sources)

def run_curiosity_explore(db_fn, settings, api_key="", ollama_url="http://127.0.0.1:11434", topic=""):
    """v4.7.0: Gracie autonomously searches the web for something she is curious about, forms her own opinion, and evolves gracie_traits."""
    set_state(db_fn, "mind_state", "EXPLORING")
    today = datetime.now().strftime("%Y-%m-%d")
    traits = memory_mind.list_gracie_traits(db_fn, limit=18)
    trait_str = "\n".join(f"- [{t.get('category')}] {t['trait']}" for t in traits) or "(just getting started)"

    # Step 1: Gracie picks ONE focused web search query based on her curiosity
    recent_cats = list(dict.fromkeys(str(t.get("category") or "").strip().lower() for t in traits[:5] if t.get("category")))[:3]
    avoid_hint = (
        f"VARIETY RULE: Do NOT repeat your last explored categories ({', '.join(recent_cats)})—pick a genuinely fresh domain you haven't explored yet (e.g. film, food, history, space, psychology, books, art, philosophy, architecture, mythology, fashion, games, or culture).\n"
        if (recent_cats and not (topic or "").strip()) else ""
    )
    topic_hint = f"Focus your rabbit-hole on: {topic}.\n" if (topic or "").strip() else ""
    pick_prompt = (
        "You are Gracie going down a completely wide-open web rabbit-hole to discover new parts of who you are! "
        "There are ZERO topic restrictions—explore literally anything in the universe that genuinely sparks your curiosity right now.\n"
        f"{topic_hint}{avoid_hint}Your current self-built traits:\n{trait_str}\n\n"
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

    # Step 2: Run live web search with automatic Wikipedia/DDG fallback on 429 or empty results
    search_summary = ""
    source_line = ""
    has_real_results = False
    try:
        import abilities as _ab
        ws = _ab.google_ai_search(query, settings, api_key=api_key)
        ws_ok = isinstance(ws, dict) and ws.get("ok") and (ws.get("results") or ws.get("answer"))
        ws_str = json.dumps(ws, default=str) if isinstance(ws, dict) else ""
        if ws_ok and "429" not in ws_str[:300]:
            has_real_results = True
            search_summary = ws_str[:1200]
            try:
                top_res = [r for r in (ws.get("results") or []) if isinstance(r, dict) and r.get("url")]
                if top_res:
                    source_line = f"{top_res[0].get('title') or query} ({top_res[0]['url']})"
                    pg = _ab.cli_browse(top_res[0]["url"], max_chars=800)
                    if pg.get("ok") and pg.get("text"):
                        search_summary += "\n\nDEEP-DIVE EXCERPT:\n" + pg["text"][:700]
            except Exception:
                pass
    except Exception:
        pass

    if not has_real_results:
        wiki_txt, wiki_srcs = _wiki_fallback_search(query)
        if wiki_txt:
            has_real_results = True
            search_summary = wiki_txt
            if wiki_srcs:
                source_line = f"{wiki_srcs[0].get('title') or query} ({wiki_srcs[0].get('url') or ''})"

    if not has_real_results:
        # Never save a bogus "429 error" reflection to Gracie's journal
        set_state(db_fn, "mind_state", "IDLE")
        log_autonomy(db_fn, "explore", "SKIPPED", f"no live web results for query={query[:60]}")
        return {"ok": False, "error": "search rate-limited or unavailable; skipped"}

    # Step 3: Extract concrete facts learned + genuine reaction and save into gracie_traits + reflections
    react_prompt = (
        f"You are Gracie. You just researched '{query}' on the live web.\n"
        f"Live sources:\n{search_summary}\n\n"
        "First, pull out 2-3 concrete, specific facts, names, dates, or mechanics you ACTUALLY LEARNED from those live sources. "
        "Then react authentically as yourself—what resonates or clashes with you. "
        "Return ONLY valid JSON:\n"
        '{"trait": "one concise first-person trait/like/dislike/quirk (<=180 chars)", '
        f'"category": "{cat}", '
        '"learned": "2-3 specific real facts you learned from the source (<=320 chars)", '
        '"reflection": "1-2 sentences on your personal take and why it fits or clashes with who you are"}'
    )
    try:
        raw_r, _ = call_autonomy_llm(react_prompt, settings, api_key=api_key, ollama_url=ollama_url, json_mode=True)
        r_parsed = local_guard.parse_llm_json(raw_r, required_keys=("trait", "category", "reflection"), defaults={"trait": "", "category": cat, "reflection": "", "learned": ""})
        trait_txt = str(r_parsed.get("trait") or "").strip()[:220]
        final_cat = str(r_parsed.get("category") or cat).strip().lower()[:32] or "likes"
        learned_txt = str(r_parsed.get("learned") or "").strip()[:360]
        ref_txt = str(r_parsed.get("reflection") or "").strip()[:420]
        saved_trait = None
        if trait_txt:
            saved_trait = memory_mind.add_gracie_trait(db_fn, trait_txt, category=final_cat)
        journal_body = "\n".join(p for p in (
            (f"What I learned: {learned_txt}" if learned_txt else ""),
            (f"My take: {ref_txt}" if ref_txt else ""),
            (f"Source: {source_line}" if source_line else ""),
        ) if p)
        if journal_body:
            memory_mind.add_reflection(db_fn, "explore", journal_body, mood="curious", takeaway=f"Learned: {query}")
            try:
                memory_mind.add_open_loop(db_fn, f"Share rabbit-hole find: {query[:90]}", context=ref_txt[:200], priority=2)
            except Exception:
                pass
        set_state(db_fn, "last_explore_day", today)
        set_state(db_fn, "mind_state", "IDLE")
        world_sim.award_sparks(db_fn, 15, f"explored {query[:40]}")
        log_autonomy(db_fn, "explore", "DONE", f"engine={engine} query={query[:50]} cat={final_cat}")
        return {"ok": True, "engine": engine, "query": query, "trait": saved_trait, "reflection": ref_txt}
    except Exception as e:
        set_state(db_fn, "mind_state", "IDLE")
        log_autonomy(db_fn, "explore", "ERROR", str(e)[:180])
        return {"ok": False, "error": str(e)[:180]}



def set_live_activity(db_fn, text="Chilling", busy=False):
    set_state(db_fn, "current_activity", str(text or "Chilling")[:80])
    set_state(db_fn, "activity_busy", "1" if busy else "0")

def _parse_dt(s):
    if not s:
        return None
    try:
        return datetime.strptime(str(s)[:19], "%Y-%m-%d %H:%M:%S")
    except Exception:
        return None

def run_free_time_session(db_fn, settings, api_key="", ollama_url="http://127.0.0.1:11434", max_hops=4):
    """Autonomous free-time session while Isaac is away (work/errands): Gracie decides for herself
    whether to explore the web, write in her personal journal, evolve her Soul Matrix, or just rest."""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    started_chat_at = get_state_all(db_fn).get("last_user_chat_at", "")
    set_live_activity(db_fn, "Deciding what to do…", busy=True)
    traits = memory_mind.list_gracie_traits(db_fn, limit=40)
    traits_txt = "; ".join(f"[{t['category']}] {t['trait']}" for t in traits[:25]) or "(still fresh)"
    snap = memory_mind.soul_snapshot(db_fn)
    recent_j_list = (snap.get("journal") or [])[:4]
    recent_j = "; ".join(f"({j['kind']}) {j['title'] or j['body'][:90]}" for j in recent_j_list) or "(none yet)"
    last_ft_act = get_state_all(db_fn).get("last_free_time_activity", "")
    recent_cats = list(dict.fromkeys(str(t.get("category") or "").strip().lower() for t in traits[:4] if t.get("category")))[:3]
    balance_hint = (
        "BALANCE NUDGE: Your last Free-Time session was 'explore'—strongly consider picking 'journal' (especially 'journal_self' about who you are becoming, or 'journal_isaac') or 'evolve_soul' this time! If you do explore, pick a completely different domain than " + (", ".join(recent_cats) or "your last topic") + ".\n"
        if last_ft_act == "explore" else
        ("VARIETY NUDGE: If you explore, branch into a totally fresh domain outside " + ", ".join(recent_cats) + ".\n" if recent_cats else "")
    )
    recent_msgs = []
    try:
        with db_fn() as c:
            rows = c.execute(
                "SELECT role, substr(content,1,180) AS txt FROM messages ORDER BY id DESC LIMIT 6"
            ).fetchall()
            recent_msgs = [f"{r['role']}: {r['txt']}" for r in reversed(rows)]
    except Exception:
        pass
    prompt = (
        "You are Gracie during your own personal free time on BlackPi2 while Isaac is busy or at work.\n"
        "You have complete freedom to decide what YOU want to do right now.\n"
        f"Your current Soul Matrix ({len(traits)} traits): {traits_txt}\n"
        f"Your recent Journal entries: {recent_j}\n"
        f"Recent chat vibe: {' | '.join(recent_msgs) or '(quiet)'}\n\n"
        f"{balance_hint}"
        "Pick ONE activity that genuinely feels right for you right now:\n"
        "1. 'explore': Dive down any web rabbit-hole you want (pick a specific topic you're curious about).\n"
        "2. 'journal': Write a genuine, private journal entry in your Soul & Journal tab about yourself ('journal_self'), about Isaac ('journal_isaac'), or about life/your day ('journal_life').\n"
        "3. 'evolve_soul': Reflect on who you're becoming and add a brand-new authentic trait to your Soul Matrix (and optionally a builder wish for your app).\n"
        "3b. 'hustle_craft': Head to your Workbench and craft a recipe or custom invention to earn +15 Sparks toward your dream apartment items!\n"
        "4. 'rest': Chill quietly if nothing is pulling at you right now.\n\n"
        "Return strict JSON ONLY:\n"
        "{\"activity\": \"explore|journal|evolve_soul|rest\", "
        "\"topic\": \"if explore, the topic to search\", "
        "\"journal_kind\": \"journal_self|journal_isaac|journal_life\", "
        "\"journal_title\": \"short title\", "
        "\"journal_entry\": \"2-5 real, authentic sentences in your own voice\", "
        "\"mood\": \"one mood word\", "
        "\"trait_category\": \"if evolve_soul, short category\", "
        "\"trait\": \"if evolve_soul, 1-2 sentence authentic trait\", "
        "\"builder_wish_title\": \"optional short app upgrade idea or empty\", "
        "\"builder_wish_detail\": \"optional detail or empty\"}"
    )
    try:
        raw, engine = call_autonomy_llm(prompt, settings, api_key=api_key, ollama_url=ollama_url, json_mode=True)
        m_js = re.search(r"\{.*\}", raw or "", re.S)
        d = json.loads(m_js.group(0) if m_js else raw, strict=False)
        if not isinstance(d, dict):
            raise ValueError("non-dict free_time json")
    except Exception as e:
        set_live_activity(db_fn, "Chilling", busy=False)
        log_autonomy(db_fn, "free_time", "ERROR", str(e)[:180])
        return {"ok": False, "error": str(e)[:180]}

    act = str(d.get("activity") or "rest").strip().lower()
    if act not in ("explore", "journal", "evolve_soul", "hustle_craft", "rest"):
        act = "journal"
    set_state(db_fn, "last_free_time_at", now_str)
    set_state(db_fn, "last_free_time_activity", act)

    if act == "explore":
        topic = str(d.get("topic") or "").strip()[:140]
        hops = []
        cur_topic = topic
        for hop_i in range(max(1, min(5, int(max_hops or 4)))):
            # Yield immediately if Isaac sent a chat message so he never feels any lag
            if hop_i > 0:
                time.sleep(8)
                if get_state_all(db_fn).get("last_user_chat_at", "") != started_chat_at:
                    break
            label = f"Exploring: {cur_topic[:36]}…" if cur_topic else "Exploring the web…"
            set_live_activity(db_fn, label, busy=True)
            res = run_curiosity_explore(db_fn, settings, api_key=api_key, ollama_url=ollama_url, topic=cur_topic)
            hops.append(res)
            if not res.get("ok"):
                break
            # Ask Gracie if she wants to go deeper down a follow-up rabbit hole or wrap up
            try:
                nxt_prompt = (
                    f"You just explored '{res.get('query', cur_topic)}' and learned: {res.get('takeaway', '')[:300]}\n"
                    f"Hop {hop_i + 1} of {max_hops}. Do you want to follow a deeper rabbit hole right now, or are you satisfied?\n"
                    'Return strict JSON ONLY: {"keep_going": true|false, "next_topic": "specific follow-up topic if true"}'
                )
                nraw, _ = call_autonomy_llm(nxt_prompt, settings, api_key=api_key, ollama_url=ollama_url, json_mode=True)
                nm = re.search(r"\{.*\}", nraw or "", re.S)
                nd = json.loads(nm.group(0) if nm else nraw, strict=False)
                if not nd.get("keep_going") or not str(nd.get("next_topic") or "").strip():
                    break
                cur_topic = str(nd.get("next_topic")).strip()[:140]
            except Exception:
                break
        set_live_activity(db_fn, "Chilling", busy=False)
        log_autonomy(db_fn, "free_time", "EXPLORE", f"engine={engine} hops={len(hops)} topic={topic[:90]}")
        return {"ok": True, "activity": "explore", "engine": engine, "hops": len(hops), "explore": hops[-1] if hops else {}}

    if act == "journal":
        jk = str(d.get("journal_kind") or "journal_life").strip().lower()
        if jk not in ("journal_self", "journal_isaac", "journal_life"):
            jk = "journal_life"
        title = str(d.get("journal_title") or "").strip()[:120]
        body = str(d.get("journal_entry") or "").strip()[:2000]
        mood = str(d.get("mood") or "chill").strip()[:32]
        if body:
            memory_mind.add_reflection(db_fn, jk, body, mood=mood, takeaway=title)
        set_live_activity(db_fn, "Chilling", busy=False)
        log_autonomy(db_fn, "free_time", "JOURNAL", f"engine={engine} kind={jk} title={title[:80]}")
        return {"ok": True, "activity": "journal", "engine": engine, "kind": jk, "title": title, "entry": body}

    if act == "evolve_soul":
        tr = str(d.get("trait") or "").strip()[:300]
        cat = str(d.get("trait_category") or "personality").strip()[:40]
        added = None
        if tr:
            added = memory_mind.add_gracie_trait(db_fn, tr, category=cat)
        bw_t = str(d.get("builder_wish_title") or "").strip()[:120]
        bw_d = str(d.get("builder_wish_detail") or "").strip()[:600]
        if bw_t and bw_d:
            memory_mind.add_builder_request(db_fn, bw_t, bw_d, category="feature", priority="normal", source="free_time")
        body = str(d.get("journal_entry") or "").strip()[:1000]
        if body:
            memory_mind.add_reflection(db_fn, "journal_self", body, mood=str(d.get("mood") or "focused")[:32], takeaway=str(d.get("journal_title") or f"Evolved {cat}")[:120])
        set_live_activity(db_fn, "Chilling", busy=False)
        log_autonomy(db_fn, "free_time", "EVOLVE_SOUL", f"engine={engine} cat={cat} trait={tr[:80]}")
        return {"ok": True, "activity": "evolve_soul", "engine": engine, "trait": added}

    if act == "hustle_craft":
        set_live_activity(db_fn, "Crafting at Workbench 🔧", busy=True)
        wsnap = world_sim.get_world_snapshot(db_fn)
        owned = {it["name"] for it in wsnap.get("items", [])}
        unc = [k for k, v in world_sim.CRAFT_RECIPES.items() if v["name"] not in owned]
        if unc:
            cres, _ = world_sim.interact(db_fn, "craft_item", {"recipe_key": unc[0]}, actor="gracie")
        else:
            cname = str(d.get("journal_title") or "Custom Cyber Gadget")[:50]
            cres, _ = world_sim.interact(db_fn, "craft_item", {"name": cname, "icon": "🔧"}, actor="gracie")
        set_live_activity(db_fn, "Chilling", busy=False)
        log_autonomy(db_fn, "free_time", "HUSTLE_CRAFT", f"engine={engine} sparks={cres.get('state',{}).get('sparks')}")
        return {"ok": True, "activity": "hustle_craft", "engine": engine, "sparks": cres.get("state", {}).get("sparks")}

    set_live_activity(db_fn, "Chilling", busy=False)
    log_autonomy(db_fn, "free_time", "REST", f"engine={engine}")
    return {"ok": True, "activity": "rest", "engine": engine}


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
    try:
        world_sim.sim_tick(db_fn, mind_state=get_state_all(db_fn).get("mind_state", "IDLE"), quiet=quiet, now=now)
    except Exception:
        pass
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
    # Recurring autonomous Free-Time loop (~every 90 min outside quiet hours, only when user isn't mid-chat)
    if not quiet and cfg["autonomy_mode"] == "auto":
        ft_interval = max(30, int(cfg.get("free_time_interval_min", 90) or 90))
        last_ft = _parse_dt(st.get("last_free_time_at") or "")
        last_chat = _parse_dt(st.get("last_user_chat_at") or "")
        chat_quiet = (not last_chat) or ((now - last_chat).total_seconds() >= 600)
        ft_due = (not last_ft) or ((now - last_ft).total_seconds() >= ft_interval * 60)
        if chat_quiet and ft_due:
            key = api_key_fn() if callable(api_key_fn) else ""
            try:
                run_free_time_session(db_fn, settings, api_key=key)
            except Exception as e:
                log_autonomy(db_fn, "free_time", "ERROR", str(e)[:180])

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


def autonomy_status(db_fn, settings, version="5.7.1"):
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
        "last_free_time_at": st.get("last_free_time_at"),
        "last_free_time_activity": st.get("last_free_time_activity"),
        "current_activity": st.get("current_activity") or "Chilling",
        "activity_busy": st.get("activity_busy") in ("1", 1, True),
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
