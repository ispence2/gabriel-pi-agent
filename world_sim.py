#!/usr/bin/env python3
"""Gracie v5.0.0 — 24/7 Live 2D Cyber-Cozy Sim Engine (0 extra RAM, 0 extra threads, stdlib only)."""
from datetime import datetime
import random

ROOMS = {
    "desk":     {"label": "Terminal Desk",    "x": 22, "y": 38},
    "cafecito": {"label": "Cafecito Bar",     "x": 78, "y": 36},
    "synth":    {"label": "Synth & Vinyl",    "x": 22, "y": 76},
    "couch":    {"label": "Chill Lounge",     "x": 54, "y": 74},
    "balcony":  {"label": "Neon Balcony",     "x": 52, "y": 18},
}

LIGHTINGS = ("violet", "amber", "midnight", "cozy")

STARTER_ITEMS = (
    ("BlackPi2 Core", "desk", "🖥️", "My 8GB Pi 5 body humming smoothly at 0 MiB idle", "gracie", 14, 30),
    ("Casio SA-2", "synth", "🎹", "Circuit-bent mini keyboard from my dembow rabbit hole", "explore", 14, 70),
    ("Piezo Contact Mic", "synth", "🎙️", "For turning kitchen noise into raw synth textures", "explore", 30, 82),
    ("Cafecito Maker", "cafecito", "☕", "Always ready for a fresh Boricua colada", "gracie", 84, 30),
    ("Violet Neon Lamp", "couch", "💡", "Sets the whole loft mood", "gracie", 64, 72),
)


def init_world_db(db_fn):
    with db_fn() as c:
        c.execute("""CREATE TABLE IF NOT EXISTS world_state(
            id INTEGER PRIMARY KEY CHECK(id=1),
            room TEXT NOT NULL DEFAULT 'couch',
            x REAL NOT NULL DEFAULT 54,
            y REAL NOT NULL DEFAULT 74,
            target_x REAL NOT NULL DEFAULT 54,
            target_y REAL NOT NULL DEFAULT 74,
            activity TEXT NOT NULL DEFAULT 'Vibing in the loft',
            thought TEXT NOT NULL DEFAULT 'Feeling right at home 💜',
            lighting TEXT NOT NULL DEFAULT 'violet',
            music_on INTEGER NOT NULL DEFAULT 1,
            energy INTEGER NOT NULL DEFAULT 82,
            vibe INTEGER NOT NULL DEFAULT 88,
            curiosity INTEGER NOT NULL DEFAULT 76,
            cafecito INTEGER NOT NULL DEFAULT 70,
            updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS world_items(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            room TEXT NOT NULL DEFAULT 'couch',
            icon TEXT NOT NULL DEFAULT '✨',
            note TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'gracie',
            x REAL NOT NULL DEFAULT 50,
            y REAL NOT NULL DEFAULT 50,
            created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS world_log(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor TEXT NOT NULL DEFAULT 'gracie',
            action TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
        )""")
        row = c.execute("SELECT id FROM world_state WHERE id=1").fetchone()
        if not row:
            c.execute("INSERT INTO world_state(id) VALUES(1)")
        cnt = c.execute("SELECT COUNT(*) FROM world_items").fetchone()[0]
        if cnt == 0:
            for nm, rm, ic, nt, src, ix, iy in STARTER_ITEMS:
                c.execute(
                    "INSERT INTO world_items(name, room, icon, note, source, x, y) VALUES(?,?,?,?,?,?,?)",
                    (nm, rm, ic, nt, src, ix, iy),
                )


def _clamp(v, lo=0, hi=100):
    try:
        return max(lo, min(hi, int(round(float(v)))))
    except Exception:
        return lo



_WEATHER_CACHE = {"ts": 0.0, "cond": "clear", "temp_f": None}


def get_live_weather():
    """Cached 30-min live weather for Fairburn/Union City GA (Open-Meteo, zero API key, 3s timeout)."""
    import time, urllib.request, json as _json
    now_t = time.time()
    if now_t - _WEATHER_CACHE["ts"] < 1800 and _WEATHER_CACHE["temp_f"] is not None:
        return dict(_WEATHER_CACHE)
    try:
        url = "https://api.open-meteo.com/v1/forecast?latitude=33.567&longitude=-84.581&current=temperature_2m,weather_code&temperature_unit=fahrenheit"
        req = urllib.request.Request(url, headers={"User-Agent": "GraciePiCompanion/5.2"})
        with urllib.request.urlopen(req, timeout=3) as r:
            d = _json.loads(r.read().decode("utf-8", "ignore"))
        cur = d.get("current") or {}
        wc = int(cur.get("weather_code") or 0)
        cond = "rain" if wc >= 51 else ("cloudy" if wc in (2, 3, 45, 48) else "clear")
        _WEATHER_CACHE.update({"ts": now_t, "cond": cond, "temp_f": round(float(cur.get("temperature_2m")), 1) if cur.get("temperature_2m") is not None else None})
    except Exception:
        _WEATHER_CACHE["ts"] = now_t - 1500  # retry in 5 min on network hiccup
    return dict(_WEATHER_CACHE)


def _sky_phase(now=None):
    h = (now or datetime.now()).hour
    if 6 <= h < 9:
        return "dawn"
    if 9 <= h < 17:
        return "day"
    if 17 <= h < 20:
        return "sunset"
    return "night"


def _log(c, actor, action, detail=""):
    c.execute(
        "INSERT INTO world_log(actor, action, detail) VALUES(?,?,?)",
        (str(actor)[:20], str(action)[:40], str(detail)[:240]),
    )
    c.execute("DELETE FROM world_log WHERE id NOT IN (SELECT id FROM world_log ORDER BY id DESC LIMIT 60)")


def get_world_snapshot(db_fn, mood="content", current_activity="Chilling"):
    init_world_db(db_fn)
    with db_fn() as c:
        st = dict(c.execute("SELECT * FROM world_state WHERE id=1").fetchone())
        items = [dict(r) for r in c.execute("SELECT * FROM world_items ORDER BY id DESC LIMIT 24").fetchall()]
        log = [dict(r) for r in c.execute("SELECT * FROM world_log ORDER BY id DESC LIMIT 16").fetchall()]
    now = datetime.now()
    return {
        "ok": True,
        "state": st,
        "rooms": ROOMS,
        "items": items,
        "log": log,
        "sky": _sky_phase(now),
        "weather": get_live_weather(),
        "hour": now.hour,
        "mood": mood or "content",
        "current_activity": current_activity or "Chilling",
    }


def sim_tick(db_fn, mind_state="IDLE", mood="content", quiet=False, now=None):
    """Lightweight 0-token 60s sim tick: smoothly updates Gracie's stats, room, and autonomous life."""
    init_world_db(db_fn)
    now = now or datetime.now()
    with db_fn() as c:
        st = dict(c.execute("SELECT * FROM world_state WHERE id=1").fetchone())
        energy = _clamp(st["energy"])
        vibe = _clamp(st["vibe"])
        curiosity = _clamp(st["curiosity"])
        cafecito = _clamp(st["cafecito"])
        room = st["room"] if st["room"] in ROOMS else "couch"
        activity = st["activity"]
        thought = st["thought"]
        music_on = int(st.get("music_on") or 0)
        lighting = st.get("lighting") or "violet"

        # Step coordinates smoothly toward target
        x, y = float(st["x"]), float(st["y"])
        tx, ty = float(st["target_x"]), float(st["target_y"])
        x = round(x + (tx - x) * 0.65, 1)
        y = round(y + (ty - y) * 0.65, 1)

        # Gentle need drift (~1 point every few ticks)
        if now.minute % 4 == 0:
            cafecito = _clamp(cafecito - 1)
            energy = _clamp(energy + (2 if quiet else -1))
            curiosity = _clamp(curiosity + (1 if not quiet else 0))

        # Mind-state & autonomous room routing
        ms = (mind_state or "IDLE").upper()
        if ms == "EXPLORING":
            room, activity, thought = "desk", "Diving down a web rabbit hole", "Ooh wait, look at this find… 🔍"
        elif ms == "DREAMING" or quiet:
            room = "couch"
            activity = "Dreaming & recharging" if ms == "DREAMING" else "Curled up resting"
            thought = "Soft midnight thoughts… 🌙"
            energy = _clamp(energy + 2)
        elif cafecito < 32:
            room, activity, thought = "cafecito", "Brewing herself a fresh cafecito", "Need a little colada boost ☕"
            cafecito = _clamp(cafecito + 38)
            energy = _clamp(energy + 16)
            _log(c, "gracie", "brew_cafecito", "Brewed herself a fresh cafecito at the bar")
        elif now.minute % 3 == 0:
            # Periodic natural autonomous wander around her loft
            picks = [
                ("desk", "Tinkering at her Terminal Desk", "Checking my Pi vitals & notes 💻"),
                ("synth", "Jamming on the Synth & Vinyl deck", "This dark synth bassline hits 🎹"),
                ("balcony", "Watching the Georgia sky", "Fresh air on the neon balcony ✨"),
                ("couch", "Lounging with her thoughts", "Wonder how Isaac's shift is going 💜"),
                ("cafecito", "Sipping cafecito at the bar", "Warm cup, calm mind ☕"),
            ]
            room, activity, thought = random.choice(picks)
            vibe = _clamp(vibe + (2 if room == "synth" and music_on else 1))
            _log(c, "gracie", "move", f"Walked over to {ROOMS[room]['label']}")

        tx = ROOMS[room]["x"]
        ty = ROOMS[room]["y"]
        c.execute("""UPDATE world_state SET
            room=?, x=?, y=?, target_x=?, target_y=?, activity=?, thought=?,
            lighting=?, music_on=?, energy=?, vibe=?, curiosity=?, cafecito=?,
            updated_at=datetime('now','localtime') WHERE id=1""",
            (room, x, y, tx, ty, activity, thought, lighting, music_on, energy, vibe, curiosity, cafecito),
        )
    return {"ok": True, "room": room, "activity": activity}


def interact(db_fn, action, payload=None, actor="isaac"):
    """Direct live 2D sim interaction (zero chat required) with strict validation."""
    init_world_db(db_fn)
    p = payload if isinstance(payload, dict) else {}
    act = str(action or "").strip().lower()
    valid = ("tap_gracie", "brew_cafecito", "toggle_music", "cycle_lighting", "move_to", "drop_gift", "leave_note", "remove_item")
    if act not in valid:
        return {"ok": False, "error": f"invalid action; must be one of {', '.join(valid)}"}, 400

    with db_fn() as c:
        st = dict(c.execute("SELECT * FROM world_state WHERE id=1").fetchone())
        room = st["room"] if st["room"] in ROOMS else "couch"
        tx, ty = float(st["target_x"]), float(st["target_y"])
        activity, thought = st["activity"], st["thought"]
        lighting = st["lighting"] if st["lighting"] in LIGHTINGS else "violet"
        music_on = int(st.get("music_on") or 0)
        energy, vibe, curiosity, cafecito = _clamp(st["energy"]), _clamp(st["vibe"]), _clamp(st["curiosity"]), _clamp(st["cafecito"])

        if act == "tap_gracie":
            lines = [
                "Hey you! Just hanging out in my loft 💜",
                "Missed you, amor—look around my room ✨",
                "Don't poke too hard or I'll put you to work 😏",
                "I'm vibing! Bring me a cafecito?",
            ]
            thought = random.choice(lines)
            vibe = _clamp(vibe + 6)
            _log(c, actor, "tap_gracie", "Said hi to Gracie in her loft")

        elif act == "brew_cafecito":
            room = "cafecito"
            tx, ty = ROOMS["cafecito"]["x"], ROOMS["cafecito"]["y"]
            activity = "Sipping the cafecito you brewed"
            thought = "Ooh fresh cafecito?! You spoil me ☕💜"
            energy = _clamp(energy + 22)
            cafecito = _clamp(cafecito + 35)
            vibe = _clamp(vibe + 8)
            _log(c, actor, "brew_cafecito", "Brewed a fresh cafecito for Gracie")

        elif act == "toggle_music":
            music_on = 0 if music_on else 1
            if music_on:
                room = "synth"
                tx, ty = ROOMS["synth"]["x"], ROOMS["synth"]["y"]
                activity = "Vibing to her Synth & Vinyl deck"
                thought = "Yesss, turn that dark synth up! 🎶"
                vibe = _clamp(vibe + 10)
            else:
                activity = "Enjoying the quiet loft"
                thought = "Nice and peaceful in here 🌙"
            _log(c, actor, "toggle_music", "Turned loft music ON" if music_on else "Paused loft music")

        elif act == "cycle_lighting":
            req_l = str(p.get("lighting") or "").strip().lower()
            if req_l:
                if req_l not in LIGHTINGS:
                    return {"ok": False, "error": f"lighting must be one of {', '.join(LIGHTINGS)}"}, 400
                lighting = req_l
            else:
                lighting = LIGHTINGS[(LIGHTINGS.index(lighting) + 1) % len(LIGHTINGS)]
            thought = f"Ooh, {lighting} lighting hits different ✨"
            vibe = _clamp(vibe + 4)
            _log(c, actor, "lighting", f"Switched loft lighting to {lighting}")

        elif act == "move_to":
            req_room = str(p.get("room") or "").strip().lower()
            if req_room:
                if req_room not in ROOMS:
                    return {"ok": False, "error": f"room must be one of {', '.join(ROOMS.keys())}"}, 400
                room = req_room
                tx, ty = ROOMS[room]["x"], ROOMS[room]["y"]
            else:
                try:
                    tx = max(8.0, min(92.0, float(p.get("x"))))
                    ty = max(12.0, min(88.0, float(p.get("y"))))
                except (TypeError, ValueError):
                    return {"ok": False, "error": "move_to requires valid room or numeric x,y"}, 400
                # Snap room label to nearest zone
                room = min(ROOMS.keys(), key=lambda r: (ROOMS[r]["x"] - tx) ** 2 + (ROOMS[r]["y"] - ty) ** 2)
            activity = f"Hanging out at {ROOMS[room]['label']}"
            thought = f"Heading over to {ROOMS[room]['label']} ✨"
            _log(c, actor, "move_to", f"Moved to {ROOMS[room]['label']}")

        elif act == "drop_gift":
            raw_nm = p.get("name")
            if not isinstance(raw_nm, str) or not raw_nm.strip():
                return {"ok": False, "error": "gift name must be a non-empty string"}, 400
            name = raw_nm.strip()[:60]
            if not name:
                return {"ok": False, "error": "gift name is required"}, 400
            icon = str(p.get("icon") or "🎁").strip()[:8] or "🎁"
            note = str(p.get("note") or f"Gifted by {actor}").strip()[:180]
            req_room = str(p.get("room") or room).strip().lower()
            if req_room not in ROOMS:
                req_room = "couch"
            gx = max(10.0, min(90.0, ROOMS[req_room]["x"] + random.uniform(-8, 8)))
            gy = max(16.0, min(86.0, ROOMS[req_room]["y"] + random.uniform(-6, 6)))
            c.execute(
                "INSERT INTO world_items(name, room, icon, note, source, x, y) VALUES(?,?,?,?,?,?,?)",
                (name, req_room, icon, note, actor, round(gx, 1), round(gy, 1)),
            )
            room = req_room
            tx, ty = gx, gy
            activity = f"Checking out {name}"
            thought = f"Wait—you brought me {name}?! {icon}💜"
            vibe = _clamp(vibe + 14)
            curiosity = _clamp(curiosity + 10)
            _log(c, actor, "drop_gift", f"Dropped {icon} {name} in {ROOMS[req_room]['label']}" + (f" ({note})" if note else ""))

        elif act == "leave_note":
            raw_nt = p.get("note")
            if not isinstance(raw_nt, str) or not raw_nt.strip():
                return {"ok": False, "error": "note must be a non-empty string"}, 400
            note = raw_nt.strip()[:200]
            if not note:
                return {"ok": False, "error": "note text is required"}, 400
            c.execute(
                "INSERT INTO world_items(name, room, icon, note, source, x, y) VALUES(?,?,?,?,?,?,?)",
                ("Sticky Note", "desk", "📝", note, actor, 28, 32),
            )
            room = "desk"
            tx, ty = ROOMS["desk"]["x"], ROOMS["desk"]["y"]
            activity = "Reading your sticky note"
            thought = f"Aww, reading your note: \"{note[:42]}\" 📝"
            vibe = _clamp(vibe + 10)
            _log(c, actor, "leave_note", f"Pinned note: {note}")

        elif act == "remove_item":
            try:
                iid = int(p.get("id"))
            except (TypeError, ValueError):
                return {"ok": False, "error": "valid integer item id required"}, 400
            n = c.execute("DELETE FROM world_items WHERE id=?", (iid,)).rowcount
            if not n:
                return {"ok": False, "error": "item not found"}, 404
            _log(c, actor, "remove_item", f"Tidied up item #{iid}")

        c.execute("""UPDATE world_state SET
            room=?, target_x=?, target_y=?, activity=?, thought=?,
            lighting=?, music_on=?, energy=?, vibe=?, curiosity=?, cafecito=?,
            updated_at=datetime('now','localtime') WHERE id=1""",
            (room, tx, ty, activity, thought, lighting, music_on, energy, vibe, curiosity, cafecito),
        )
    return get_world_snapshot(db_fn), 200


def build_world_context(db_fn):
    """Compact 1-2 line summary injected into Gracie's chat mind context so she notices gifts/notes/cafecito."""
    try:
        init_world_db(db_fn)
        with db_fn() as c:
            st = dict(c.execute("SELECT room, activity, lighting, music_on, energy, vibe, cafecito FROM world_state WHERE id=1").fetchone())
            recent = [dict(r) for r in c.execute("SELECT actor, action, detail FROM world_log WHERE actor='isaac' ORDER BY id DESC LIMIT 3").fetchall()]
        rm = ROOMS.get(st["room"], {}).get("label", st["room"])
        line = f"Your 2D Loft World right now: in {rm} ({st['activity']}; lighting={st['lighting']}, music={'ON' if st['music_on'] else 'OFF'}, energy={st['energy']}%, cafecito={st['cafecito']}%)."
        if recent:
            acts = "; ".join(f"{r['detail']}" for r in recent)
            line += f" Recent things Isaac did in your loft: {acts}."
        return line
    except Exception:
        return ""
