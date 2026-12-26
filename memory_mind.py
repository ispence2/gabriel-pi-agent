#!/usr/bin/env python3
"""Gracie v4.2.0 — Episodic + Semantic Memory, Open Loops & Reflection Engine.

Zero extra RAM overhead on Raspberry Pi 5: pure SQLite + Python.
Uses Gemini text-embedding-004 when an API key is configured, and ALWAYS blends
a fast local hashed-trigram + token cosine index so offline/Ollama mode still
recalls memories by meaning, recency, and importance.
"""
import hashlib
import json
import math
import re
import urllib.request
from datetime import datetime, timedelta

_STOPWORDS = frozenset({
    "the", "and", "for", "that", "this", "with", "from", "have", "what", "when",
    "where", "your", "about", "just", "like", "they", "them", "been", "were",
    "into", "more", "some", "very", "here", "there", "really", "going", "doing",
    "could", "would", "should", "want", "need", "know", "think", "make", "good",
})

_EMOTION_KEYWORDS = {
    "stressed": ("stress", "stressed", "rough", "brutal", "overwhelmed", "exhausted", "tired", "burnout", "hard shift", "bad day"),
    "excited": ("excited", "hyped", "awesome", "pumped", "stoked", "love", "amazing", "huge", "win", "finally"),
    "frustrated": ("annoyed", "pissed", "angry", "broken", "bug", "failed", "stuck", "hate", "sucks"),
    "proud": ("shipped", "finished", "passed", "nailed", "built", "fixed", "proud", "accomplished"),
    "curious": ("wonder", "curious", "idea", "explore", "research", "learn", "how does", "what if"),
}


def init_mind_db(db_fn):
    """Safely migrate memories table and create open_loops + reflections tables."""
    with db_fn() as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(memories)").fetchall()}
        migrations = [
            ("importance", "INTEGER NOT NULL DEFAULT 3"),
            ("emotion_tag", "TEXT NOT NULL DEFAULT 'neutral'"),
            ("event_date", "TEXT NOT NULL DEFAULT ''"),
            ("recall_count", "INTEGER NOT NULL DEFAULT 0"),
            ("last_recalled_at", "TEXT NOT NULL DEFAULT ''"),
            ("embedding", "TEXT NOT NULL DEFAULT ''"),
        ]
        for col, ddl in migrations:
            if col not in cols:
                c.execute(f"ALTER TABLE memories ADD COLUMN {col} {ddl}")

        c.execute("""CREATE TABLE IF NOT EXISTS open_loops(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            topic TEXT NOT NULL,
            context TEXT NOT NULL DEFAULT '',
            priority INTEGER NOT NULL DEFAULT 3,
            due_at TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'open',
            created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
            resolved_at TEXT NOT NULL DEFAULT ''
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS reflections(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL DEFAULT 'chat',
            summary TEXT NOT NULL,
            mood TEXT NOT NULL DEFAULT 'warm',
            takeaway TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS builder_requests(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'feature',
            spec TEXT NOT NULL DEFAULT '',
            priority INTEGER NOT NULL DEFAULT 3,
            status TEXT NOT NULL DEFAULT 'pending',
            builder_reply TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS gracie_traits(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trait TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'personality',
            created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
        )""")


def infer_emotion(text):
    low = (text or "").lower()
    for tag, words in _EMOTION_KEYWORDS.items():
        if any(w in low for w in words):
            return tag
    return "neutral"


def _local_vector(text, dims=96):
    """Zero-RAM local semantic fingerprint combining normalized tokens + char 3-grams."""
    clean = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
    tokens = [w for w in clean.split() if len(w) >= 3 and w not in _STOPWORDS]
    vec = [0.0] * dims
    for tok in tokens:
        # Weight whole words higher than character trigrams
        h = int(hashlib.md5(tok.encode("utf-8")).hexdigest()[:8], 16)
        vec[h % dims] += 2.0
        padded = f"^{tok}$"
        for i in range(len(padded) - 2):
            tri = padded[i:i + 3]
            ht = int(hashlib.md5(tri.encode("utf-8")).hexdigest()[:8], 16)
            vec[ht % dims] += 0.6
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 4) for v in vec]


def _cosine(a, b):
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


def gemini_embedding(text, api_key="", timeout=6):
    """Optional Gemini text-embedding-004 call; returns None cleanly on offline/no-key."""
    if not api_key or not (text or "").strip():
        return None
    url = f"https://generativelanguage.googleapis.com/v1beta/models/text-embedding-004:embedContent?key={api_key}"
    payload = {"model": "models/text-embedding-004", "content": {"parts": [{"text": text[:1500]}]}}
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8"))
            vals = ((data.get("embedding") or {}).get("values")) or []
            return [round(float(v), 5) for v in vals[:256]] if vals else None
    except Exception:
        return None


def add_episodic_memory(db_fn, content, importance=3, emotion_tag=None, event_date="", api_key=""):
    """Store an enriched episodic memory with optional Gemini embedding + safe dedup."""
    content = (content or "").strip()[:1000]
    if not content:
        raise ValueError("memory is empty")
    imp = max(1, min(5, int(importance or 3)))
    emo = (emotion_tag or infer_emotion(content)).strip().lower()[:24] or "neutral"
    edate = (event_date or datetime.now().strftime("%Y-%m-%d")).strip()[:20]
    emb = gemini_embedding(content, api_key=api_key) if api_key else None
    emb_json = json.dumps(emb) if emb else ""

    with db_fn() as c:
        existing = c.execute("SELECT id FROM memories WHERE lower(trim(content)) = lower(?)", (content,)).fetchone()
        if existing:
            c.execute(
                "UPDATE memories SET importance=MAX(importance, ?), emotion_tag=?, event_date=? WHERE id=?",
                (imp, emo, edate, existing[0]),
            )
            return dict(c.execute("SELECT * FROM memories WHERE id=?", (existing[0],)).fetchone())
        cur = c.execute(
            "INSERT INTO memories(content, importance, emotion_tag, event_date, embedding) VALUES(?, ?, ?, ?, ?)",
            (content, imp, emo, edate, emb_json),
        )
        return dict(c.execute("SELECT * FROM memories WHERE id=?", (cur.lastrowid,)).fetchone())


def recall_relevant_memories(db_fn, query, limit=6, api_key="", bump_recall=True):
    """Hybrid semantic + keyword + importance + recency recall (works 100% offline too)."""
    q = ("" if query is None else str(query)).strip()
    with db_fn() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM memories ORDER BY id DESC LIMIT 300").fetchall()]
    if not rows:
        return []
    if not q:
        rows.sort(key=lambda r: (int(r.get("importance") or 3), r.get("id") or 0), reverse=True)
        return rows[:limit]

    q_local = _local_vector(q)
    q_tokens = set(re.findall(r"[a-z0-9]{3,}", q.lower())) - _STOPWORDS
    q_gem = gemini_embedding(q, api_key=api_key) if api_key else None
    now = datetime.now()

    scored = []
    for r in rows:
        txt = r.get("content") or ""
        m_local = _local_vector(txt)
        sim_local = _cosine(q_local, m_local)
        m_tokens = set(re.findall(r"[a-z0-9]{3,}", txt.lower())) - _STOPWORDS
        overlap = (len(q_tokens & m_tokens) / max(1, len(q_tokens))) if q_tokens else 0.0

        sim_gem = 0.0
        if q_gem and r.get("embedding"):
            try:
                m_gem = json.loads(r["embedding"])
                if len(m_gem) == len(q_gem):
                    sim_gem = max(0.0, _cosine(q_gem, m_gem))
            except Exception:
                pass

        imp_boost = (int(r.get("importance") or 3) - 1) * 0.06  # 0.00 .. 0.24
        recency = 0.0
        try:
            dt = datetime.strptime((r.get("created_at") or "")[:19], "%Y-%m-%d %H:%M:%S")
            age_days = max(0.0, (now - dt).total_seconds() / 86400.0)
            recency = 0.14 / (1.0 + age_days / 7.0)
        except Exception:
            pass

        score = (0.55 * sim_gem + 0.35 * sim_local + 0.30 * overlap) if q_gem else (0.55 * sim_local + 0.45 * overlap)
        total = score + imp_boost + recency
        r["_score"] = round(total, 4)
        scored.append((total, r))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    top = [r for _, r in scored[:limit]]

    if bump_recall and top:
        ts = now.strftime("%Y-%m-%d %H:%M:%S")
        with db_fn() as c:
            for r in top:
                c.execute(
                    "UPDATE memories SET recall_count = COALESCE(recall_count, 0) + 1, last_recalled_at = ? WHERE id = ?",
                    (ts, r["id"]),
                )
    return top


def add_open_loop(db_fn, topic, context="", priority=3, due_at=""):
    """Track an unresolved topic or follow-up intention (dedupes active matching topics)."""
    topic = (topic or "").strip()[:220]
    if not topic:
        raise ValueError("topic is required")
    prio = max(1, min(5, int(priority or 3)))
    ctx = (context or "").strip()[:500]
    due = (due_at or "").strip()[:24]
    with db_fn() as c:
        existing = c.execute(
            "SELECT id FROM open_loops WHERE status='open' AND lower(trim(topic)) = lower(?)",
            (topic,),
        ).fetchone()
        if existing:
            c.execute(
                "UPDATE open_loops SET context=COALESCE(NULLIF(?, ''), context), priority=MAX(priority, ?), due_at=COALESCE(NULLIF(?, ''), due_at) WHERE id=?",
                (ctx, prio, due, existing[0]),
            )
            return dict(c.execute("SELECT * FROM open_loops WHERE id=?", (existing[0],)).fetchone())
        cur = c.execute(
            "INSERT INTO open_loops(topic, context, priority, due_at, status) VALUES(?, ?, ?, ?, 'open')",
            (topic, ctx, prio, due),
        )
        return dict(c.execute("SELECT * FROM open_loops WHERE id=?", (cur.lastrowid,)).fetchone())


def list_open_loops(db_fn, status="open", limit=15):
    with db_fn() as c:
        if status == "all":
            rows = c.execute("SELECT * FROM open_loops ORDER BY status='open' DESC, priority DESC, id DESC LIMIT ?", (int(limit),)).fetchall()
        else:
            rows = c.execute("SELECT * FROM open_loops WHERE status=? ORDER BY priority DESC, id DESC LIMIT ?", (status, int(limit))).fetchall()
        return [dict(r) for r in rows]


def resolve_open_loop(db_fn, loop_id):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with db_fn() as c:
        c.execute("UPDATE open_loops SET status='resolved', resolved_at=? WHERE id=?", (ts, int(loop_id)))
        row = c.execute("SELECT * FROM open_loops WHERE id=?", (int(loop_id),)).fetchone()
        if not row:
            raise KeyError("open loop not found")
        return dict(row)


def due_open_loops(db_fn, now=None):
    """Return open loops whose due_at timestamp has passed."""
    now = now or datetime.now()
    now_str = now.strftime("%Y-%m-%d %H:%M:%S")
    with db_fn() as c:
        rows = c.execute(
            "SELECT * FROM open_loops WHERE status='open' AND due_at != '' AND due_at <= ? ORDER BY priority DESC, id ASC LIMIT 5",
            (now_str,),
        ).fetchall()
        return [dict(r) for r in rows]


def add_reflection(db_fn, kind, summary, mood="warm", takeaway=""):
    summary = (summary or "").strip()[:800]
    if not summary:
        return None
    with db_fn() as c:
        cur = c.execute(
            "INSERT INTO reflections(kind, summary, mood, takeaway) VALUES(?, ?, ?, ?)",
            ((kind or "chat")[:24], summary, (mood or "warm")[:24], (takeaway or "").strip()[:400]),
        )
        return dict(c.execute("SELECT * FROM reflections WHERE id=?", (cur.lastrowid,)).fetchone())


def list_reflections(db_fn, limit=10):
    with db_fn() as c:
        rows = c.execute("SELECT * FROM reflections ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
        return [dict(r) for r in rows]


def mind_summary(db_fn):
    with db_fn() as c:
        mem_cnt = c.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        emb_cnt = c.execute("SELECT COUNT(*) FROM memories WHERE embedding != ''").fetchone()[0]
        open_cnt = c.execute("SELECT COUNT(*) FROM open_loops WHERE status='open'").fetchone()[0]
        ref_cnt = c.execute("SELECT COUNT(*) FROM reflections").fetchone()[0]
    with db_fn() as c:
        bq_cnt = c.execute("SELECT COUNT(*) FROM builder_requests WHERE status='pending'").fetchone()[0]
        tr_cnt = c.execute("SELECT COUNT(*) FROM gracie_traits").fetchone()[0]
    return {
        "memories_total": mem_cnt,
        "memories_embedded": emb_cnt,
        "open_loops_count": open_cnt,
        "reflections_count": ref_cnt,
        "builder_queue_pending": bq_cnt,
        "traits_count": tr_cnt,
        "open_loops": list_open_loops(db_fn, status="open", limit=8),
        "reflections": list_reflections(db_fn, limit=5),
        "builder_queue": list_builder_requests(db_fn, status="pending", limit=8),
        "traits": list_gracie_traits(db_fn, limit=10),
    }


def build_mind_context(db_fn, query, limit_mem=6, limit_loops=3, compact=False, api_key=""):
    """Build a crisp, token-budgeted continuity block for system prompts."""
    mems = recall_relevant_memories(db_fn, query, limit=limit_mem, api_key=api_key, bump_recall=True)
    loops = list_open_loops(db_fn, status="open", limit=limit_loops)
    refs = list_reflections(db_fn, limit=5 if not compact else 2)
    parts = []
    if mems:
        lines = []
        for m in mems:
            emo = m.get("emotion_tag") or "neutral"
            imp = m.get("importance") or 3
            tag = f"[{emo}|imp:{imp}] " if not compact else ""
            lines.append(f"- {tag}{m['content']}")
        parts.append("Relevant memories:\n" + "\n".join(lines))
    if loops:
        ll = [f"- {lp['topic']}" + (f" ({lp['context'][:90]})" if lp.get("context") and not compact else "") for lp in loops]
        parts.append("Active open loops (follow up naturally when relevant):\n" + "\n".join(ll))
    if refs and not compact:
        rlines = []
        for rf in refs:
            tk = (rf.get("takeaway") or rf.get("kind") or "note").strip()
            rlines.append(f"- [{rf.get('kind','note')}] {tk}: {(rf.get('summary') or '')[:240]}")
        parts.append("Recent journal & rabbit-hole discoveries (mention these naturally if asked what you checked out):\n" + "\n".join(rlines))
    traits = list_gracie_traits(db_fn, limit=22 if not compact else 8)
    if traits:
        parts.append("Your self-built identity (traits, likes, dislikes & quirks):\n" + "\n".join(f"- [{tr.get('category') or 'personality'}] {tr['trait']}" for tr in traits))
    if not compact:
        try:
            import world_sim as _ws
            wctx = _ws.build_world_context(db_fn)
            if wctx:
                parts.append(wctx)
        except Exception:
            pass
    return "\n\n".join(parts)


def add_builder_request(db_fn, title, category="feature", spec="", priority=3):
    """Queue a feature/UI/upgrade request from Gracie for Grok Bot (zero usage until reviewed)."""
    title = ("" if title is None else str(title)).strip()[:180]
    if not title:
        raise ValueError("title is required")
    cat = ("" if category is None else str(category)).strip().lower()[:32] or "feature"
    spec_s = ("" if spec is None else str(spec)).strip()[:1200]
    prio = max(1, min(5, int(priority or 3)))
    with db_fn() as c:
        existing = c.execute(
            "SELECT id FROM builder_requests WHERE status='pending' AND lower(trim(title)) = lower(?)",
            (title,),
        ).fetchone()
        if existing:
            c.execute(
                "UPDATE builder_requests SET spec=COALESCE(NULLIF(?, ''), spec), priority=MAX(priority, ?), updated_at=datetime('now','localtime') WHERE id=?",
                (spec_s, prio, existing[0]),
            )
            return dict(c.execute("SELECT * FROM builder_requests WHERE id=?", (existing[0],)).fetchone())
        cur = c.execute(
            "INSERT INTO builder_requests(title, category, spec, priority, status) VALUES(?, ?, ?, ?, 'pending')",
            (title, cat, spec_s, prio),
        )
        return dict(c.execute("SELECT * FROM builder_requests WHERE id=?", (cur.lastrowid,)).fetchone())


def list_builder_requests(db_fn, status="pending", limit=20):
    st = ("" if status is None else str(status)).strip().lower() or "pending"
    lim = max(1, min(50, int(limit or 20)))
    with db_fn() as c:
        if st == "all":
            rows = c.execute("SELECT * FROM builder_requests ORDER BY status='pending' DESC, priority DESC, id DESC LIMIT ?", (lim,)).fetchall()
        else:
            rows = c.execute("SELECT * FROM builder_requests WHERE status=? ORDER BY priority DESC, id DESC LIMIT ?", (st, lim)).fetchall()
        return [dict(r) for r in rows]


def update_builder_request(db_fn, req_id, status=None, builder_reply=None):
    valid = ("pending", "approved", "done", "declined")
    with db_fn() as c:
        row = c.execute("SELECT * FROM builder_requests WHERE id=?", (int(req_id),)).fetchone()
        if not row:
            raise KeyError("builder request not found")
        new_st = row["status"]
        if status is not None:
            s = str(status).strip().lower()
            if s not in valid:
                raise ValueError("invalid status")
            new_st = s
        new_rep = row["builder_reply"] if builder_reply is None else str(builder_reply).strip()[:800]
        c.execute(
            "UPDATE builder_requests SET status=?, builder_reply=?, updated_at=datetime('now','localtime') WHERE id=?",
            (new_st, new_rep, int(req_id)),
        )
        return dict(c.execute("SELECT * FROM builder_requests WHERE id=?", (int(req_id),)).fetchone())


def add_gracie_trait(db_fn, trait, category="personality"):
    t = ("" if trait is None else str(trait)).strip()[:240]
    if not t:
        raise ValueError("trait is required")
    cat = ("" if category is None else str(category)).strip().lower()[:32] or "personality"
    with db_fn() as c:
        existing = c.execute("SELECT id FROM gracie_traits WHERE lower(trim(trait)) = lower(?)", (t,)).fetchone()
        if existing:
            return dict(c.execute("SELECT * FROM gracie_traits WHERE id=?", (existing[0],)).fetchone())
        cur = c.execute("INSERT INTO gracie_traits(trait, category) VALUES(?, ?)", (t, cat))
        return dict(c.execute("SELECT * FROM gracie_traits WHERE id=?", (cur.lastrowid,)).fetchone())


def list_gracie_traits(db_fn, limit=15):
    with db_fn() as c:
        return [dict(r) for r in c.execute("SELECT * FROM gracie_traits ORDER BY id DESC LIMIT ?", (max(1, min(200, int(limit or 50))),)).fetchall()]


def remove_gracie_trait(db_fn, trait_id):
    with db_fn() as c:
        cur = c.execute("DELETE FROM gracie_traits WHERE id=?", (int(trait_id),))
        return {"ok": cur.rowcount > 0, "deleted_id": int(trait_id)}


def update_gracie_trait(db_fn, trait_id, trait, category=None):
    t = ("" if trait is None else str(trait)).strip()[:240]
    if not t:
        raise ValueError("trait is required")
    with db_fn() as c:
        row = c.execute("SELECT * FROM gracie_traits WHERE id=?", (int(trait_id),)).fetchone()
        if not row:
            raise KeyError("trait not found")
        cat = row["category"] if not category else str(category).strip().lower()[:32]
        c.execute("UPDATE gracie_traits SET trait=?, category=? WHERE id=?", (t, cat, int(trait_id)))
        return dict(c.execute("SELECT * FROM gracie_traits WHERE id=?", (int(trait_id),)).fetchone())


def soul_snapshot(db_fn):
    """v4.8.0: Read-only snapshot of Gracie's complete Soul Matrix and Personal Journal."""
    traits = list_gracie_traits(db_fn, limit=200)
    grouped = {}
    for tr in traits:
        cat = (tr.get("category") or "personality").strip().lower()
        grouped.setdefault(cat, []).append(tr)
    with db_fn() as c:
        refs = [dict(r) for r in c.execute("SELECT id, kind, summary, mood, takeaway, created_at FROM reflections ORDER BY id DESC LIMIT 40").fetchall()]
        diaries = [dict(r) for r in c.execute("SELECT id, day, summary, mood, created_at FROM diary_entries ORDER BY id DESC LIMIT 20").fetchall()]
        st_rows = c.execute("SELECT key, value FROM self_state WHERE key IN ('mind_state','active_goal','last_dream_day','last_explore_day','last_heartbeat_at')").fetchall()
        st = {}
        for r in st_rows:
            try:
                st[r["key"]] = json.loads(r["value"])
            except Exception:
                st[r["key"]] = r["value"]
    journal = []
    seen_summaries = set()
    for rf in refs:
        key = (rf.get("summary") or "").strip()[:120]
        if key:
            seen_summaries.add(key)
        journal.append({
            "kind": rf.get("kind") or "reflection",
            "title": rf.get("takeaway") or "",
            "body": rf.get("summary") or "",
            "mood": rf.get("mood") or "warm",
            "created_at": rf.get("created_at") or "",
        })
    for d in diaries:
        key = (d.get("summary") or "").strip()[:120]
        if key and key in seen_summaries:
            continue
        journal.append({
            "kind": "dream",
            "title": f"3 AM Dream — {d.get('day') or ''}",
            "body": d.get("summary") or "",
            "mood": d.get("mood") or "calm",
            "created_at": d.get("created_at") or "",
        })
    journal.sort(key=lambda x: x.get("created_at") or "", reverse=True)
    return {
        "ok": True,
        "read_only": True,
        "state": st,
        "traits_count": len(traits),
        "traits_by_category": grouped,
        "journal": journal[:40],
        "open_loops": list_open_loops(db_fn, status="open", limit=10),
        "builder_queue": list_builder_requests(db_fn, status="all", limit=10),
    }
