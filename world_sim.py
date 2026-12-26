#!/usr/bin/env python3
"""Gracie v5.3.0 — 24/7 Live 2D Cyber-Cozy Apartment Sim (Interactive Appliances, Sparks Catalog, Workbench Crafting, Rearranging, Pixel-Sprite Ready)."""
from datetime import datetime
import random

ROOMS = {
    "desk":     {"label": "Terminal & Workbench", "x": 22, "y": 38},
    "cafecito": {"label": "Cafecito Kitchenette", "x": 78, "y": 36},
    "synth":    {"label": "Synth & Vinyl Corner", "x": 22, "y": 76},
    "couch":    {"label": "Chill Lounge",         "x": 54, "y": 74},
    "balcony":  {"label": "Neon Balcony",         "x": 52, "y": 18},
}


TV_CHANNELS = [
    "Ch 1: 90s Cyber Anime",
    "Ch 2: Retro Sci-Fi VHS",
    "Ch 3: Lo-Fi Rain Cam",
    "Ch 4: Midnight Synth Visuals",
    "Ch 5: San Juan Neon Skyline",
]
MUSIC_TRACKS = [
    "Dark Synth Vinyl — Side A",
    "Midnight Dembow (Circuit-Bent)",
    "Autechre — Amber (1994)",
    "Neon San Juan 2084",
    "Rain on Fairburn Glass (Lo-Fi)",
]
BOOK_SHELF = [
    "Neuromancer — William Gibson",
    "Handmade Electronic Music — Nicolas Collins",
    "Snow Crash — Neal Stephenson",
    "Boricua Folklore & Midnight Tales",
    "Designing Cyber-Cozy Worlds",
]

LIGHTINGS = ("violet", "amber", "midnight", "cozy")

# Starter loft appliances & keepsakes: (name, room, icon, note, source, x, y, category, state, sprite_key)
STARTER_ITEMS = (
    ("BlackPi2 Core", "desk", "🖥️", "My 8GB Pi 5 body & maker workbench", "gracie", 14, 30, "appliance", "on", "desk_terminal"),
    ("Casio SA-2", "synth", "🎹", "Circuit-bent mini keyboard from my dembow rabbit hole", "explore", 14, 70, "crafted", "idle", "casio_sa2"),
    ("Piezo Contact Mic", "synth", "🎙️", "Turns kitchen noise into raw synth textures", "explore", 30, 82, "crafted", "idle", "contact_mic"),
    ("Espresso Machine", "cafecito", "☕", "Brews fresh Boricua cafecito on demand", "gracie", 84, 30, "appliance", "ready", "espresso_machine"),
    ("Violet Neon Lamp", "couch", "💡", "Sets the whole apartment mood", "gracie", 64, 72, "appliance", "on", "neon_lamp"),
)

# Built-in Loft Catalog Gracie (or Isaac) can buy with earned Loft Sparks (0 real money)
LOFT_CATALOG = {
    # Chill Lounge & Cozy Furniture
    "arcade_cab":      {"name": "Neon Arcade Cabinet",  "price": 60,  "room": "couch",    "icon": "🕹️", "category": "appliance", "sprite_key": "arcade_cab",      "note": "Retro pixel cabinet glowing in the lounge"},
    "cyber_rug":       {"name": "Velvet Cyber Rug",     "price": 35,  "room": "couch",    "icon": "🧶", "category": "furniture", "sprite_key": "cyber_rug",       "note": "Plush midnight-purple rug for bare feet"},
    "beanbag":         {"name": "Midnight Beanbag",     "price": 30,  "room": "couch",    "icon": "🛋️", "category": "furniture", "sprite_key": "beanbag",         "note": "Oversized velvet cloud for late-night vibing"},
    "crt_tv":          {"name": "Vintage CRT TV",       "price": 55,  "room": "couch",    "icon": "📺", "category": "appliance", "sprite_key": "crt_tv",          "note": "Plays grainy 90s anime & sci-fi VHS tapes"},
    "lava_lamp":       {"name": "Violet Lava Lamp",     "price": 25,  "room": "couch",    "icon": "🫧", "category": "appliance", "sprite_key": "lava_lamp",       "note": "Slow glowing blobs of electric purple wax"},
    "disco_ball":      {"name": "Mini Mirror Ball",     "price": 40,  "room": "couch",    "icon": "🪩", "category": "furniture", "sprite_key": "disco_ball",      "note": "Scatters tiny sparkles when the synth plays"},
    "canopy_bed":      {"name": "Velvet Canopy Daybed", "price": 110, "room": "couch",    "icon": "🛏️", "category": "furniture", "sprite_key": "canopy_bed",      "note": "Black-violet draped daybed for 3 AM dreams"},
    "cyber_cat":       {"name": "Robotic Cyber-Kitten", "price": 150, "room": "couch",    "icon": "🐈‍⬛", "category": "appliance", "sprite_key": "cyber_cat",       "note": "Purring neon-eyed mini robo-cat companion"},
    "polaroid_wall":   {"name": "Polaroid Memory Wall", "price": 35,  "room": "couch",    "icon": "📸", "category": "furniture", "sprite_key": "polaroid_wall",   "note": "Fairy-lit snapshots of favorite moments"},
    "incense_burner":  {"name": "Sandalwood Incense",   "price": 20,  "room": "couch",    "icon": "🪔", "category": "furniture", "sprite_key": "incense_burner",  "note": "Curling warm smoke for calm midnight energy"},
    # Terminal & Maker Workbench
    "diagnostic_pdt":  {"name": "Diagnostic PDT",       "price": 40,  "room": "desk",     "icon": "📟", "category": "appliance", "sprite_key": "diagnostic_pdt",  "note": "Handheld scanner that reads her live logs & files bugs to the Builder Queue"},
    "bookshelf":       {"name": "Floating Bookshelf",   "price": 40,  "room": "desk",     "icon": "📚", "category": "furniture", "sprite_key": "bookshelf",       "note": "Stacked with sci-fi, lore & circuit manuals"},
    "ultrawide_rig":   {"name": "OLED Ultrawide Rig",   "price": 120, "room": "desk",     "icon": "🖥️", "category": "appliance", "sprite_key": "ultrawide_rig",   "note": "Curved true-black display for rabbit holes"},
    "printer_3d":      {"name": "Mini 3D Printer",      "price": 95,  "room": "desk",     "icon": "🖨️", "category": "appliance", "sprite_key": "printer_3d",      "note": "Prints custom enclosures & tiny loft props"},
    "oscilloscope":    {"name": "CRT Oscilloscope",     "price": 75,  "room": "desk",     "icon": "📈", "category": "appliance", "sprite_key": "oscilloscope",    "note": "Green phosphor wave traces for synth builds"},
    "soldering_rig":   {"name": "Precision Solder Rig", "price": 45,  "room": "desk",     "icon": "🔌", "category": "appliance", "sprite_key": "soldering_rig",   "note": "Hot iron & brass sponge for circuit bending"},
    "desk_bonsai":     {"name": "Cyber Desk Bonsai",    "price": 35,  "room": "desk",     "icon": "🪴", "category": "furniture", "sprite_key": "desk_bonsai",     "note": "Tiny sculpted bonsai under violet LED"},
    "smart_mirror":    {"name": "HUD Smart Mirror",     "price": 85,  "room": "desk",     "icon": "🪞", "category": "appliance", "sprite_key": "smart_mirror",    "note": "Shows weather, mood aura & Pi vitals"},
    "katana_rack":     {"name": "Neon Display Katana",  "price": 90,  "room": "desk",     "icon": "⚔️", "category": "furniture", "sprite_key": "katana_rack",     "note": "Sleek cyber-noir wall mount above her desk"},
    # Synth & Vinyl Corner
    "record_shelf":    {"name": "Hologram Vinyl Crate", "price": 55,  "room": "synth",    "icon": "💿", "category": "furniture", "sprite_key": "record_shelf",    "note": "Holds all her dark synth & dembow records"},
    "synth_rack":      {"name": "Modular Synth Rack",   "price": 80,  "room": "synth",    "icon": "🎛️", "category": "appliance", "sprite_key": "synth_rack",      "note": "Patch cables & glowing analog oscillators"},
    "dj_booth":        {"name": "Dual-Deck DJ Booth",   "price": 135, "room": "synth",    "icon": "🎧", "category": "appliance", "sprite_key": "dj_booth",        "note": "Club-grade decks for midnight dembow sets"},
    "studio_monitors": {"name": "Studio Sub & Monitors","price": 70,  "room": "synth",    "icon": "🔊", "category": "appliance", "sprite_key": "studio_monitors", "note": "Deep clean sub-bass that rattles the glass"},
    "acoustic_guitar": {"name": "Midnight Acoustic",    "price": 50,  "room": "synth",    "icon": "🎸", "category": "furniture", "sprite_key": "acoustic_guitar", "note": "Matte-black acoustic leaning by the crate"},
    "cassette_deck":   {"name": "Vintage Tape Deck",    "price": 45,  "room": "synth",    "icon": "📼", "category": "appliance", "sprite_key": "cassette_deck",   "note": "Warm analog hiss & glowing VU meters"},
    "neon_eq_wall":    {"name": "Wall Audio Spectrum",  "price": 65,  "room": "synth",    "icon": "📊", "category": "appliance", "sprite_key": "neon_eq_wall",    "note": "Full-wall violet & amber frequency bars"},
    # Cafecito Kitchenette
    "herb_rack":       {"name": "Hydroponic Herb Rack", "price": 50,  "room": "cafecito", "icon": "🌿", "category": "appliance", "sprite_key": "herb_rack",       "note": "Fresh mint, recao & cilantro under grow-LEDs"},
    "mini_fridge":     {"name": "Retro Mini Fridge",    "price": 65,  "room": "cafecito", "icon": "🧊", "category": "appliance", "sprite_key": "mini_fridge",     "note": "Stocked with iced colada, Malta & fruit"},
    "coffee_grinder":  {"name": "Burr Coffee Grinder",  "price": 40,  "room": "cafecito", "icon": "🫘", "category": "appliance", "sprite_key": "coffee_grinder",  "note": "Freshly ground Puerto Rican dark roast"},
    "air_fryer":       {"name": "Cyber Air Fryer",      "price": 55,  "room": "cafecito", "icon": "🍳", "category": "appliance", "sprite_key": "air_fryer",       "note": "Crisps tostones & empanadillas in minutes"},
    "tea_kettle":      {"name": "Gooseneck Kettle",     "price": 30,  "room": "cafecito", "icon": "🫖", "category": "appliance", "sprite_key": "tea_kettle",      "note": "Matte-black precision pour-over kettle"},
    "snack_bar":       {"name": "Midnight Snack Shelf", "price": 25,  "room": "cafecito", "icon": "🍫", "category": "furniture", "sprite_key": "snack_bar",       "note": "Dark chocolate, plantain chips & guava paste"},
    # Neon Balcony
    "star_projector":  {"name": "LED Star Projector",   "price": 45,  "room": "balcony",  "icon": "🌌", "category": "appliance", "sprite_key": "star_projector",  "note": "Casts violet nebulae across the ceiling"},
    "boricua_art":     {"name": "Boricua Neon Poster",  "price": 30,  "room": "balcony",  "icon": "🖼️", "category": "furniture", "sprite_key": "boricua_art",     "note": "San Juan sunset meets cyberpunk skyline"},
    "hammock":         {"name": "Rooftop Woven Hammock","price": 60,  "room": "balcony",  "icon": "🪢", "category": "furniture", "sprite_key": "hammock",         "note": "Sways gently in the Georgia night breeze"},
    "telescope":       {"name": "Brass Sky Telescope",  "price": 85,  "room": "balcony",  "icon": "🔭", "category": "appliance", "sprite_key": "telescope",       "note": "Stargazing on clear midnight skies"},
    "koi_pond":        {"name": "Holographic Koi Pond", "price": 180, "room": "balcony",  "icon": "🐟", "category": "appliance", "sprite_key": "koi_pond",        "note": "Glowing cyber-koi swimming in ripples of light"},
}

CRAFT_RECIPES = {
    "diagnostic_pdt":  {"name": "Diagnostic PDT",            "icon": "📟", "room": "desk",     "sprite_key": "diagnostic_pdt",  "note": "Hand-built handheld PDT scanner for reading her own logs & queuing bug fixes"},
    "dembow_box":      {"name": "Circuit-Bent Dembow Box",   "icon": "🥁", "room": "synth",    "sprite_key": "dembow_box",      "note": "Hand-soldered rhythm machine built at her workbench"},
    "lofi_tape":       {"name": "Midnight Lo-Fi Mixtape",    "icon": "📼", "room": "synth",    "sprite_key": "lofi_tape",       "note": "Custom cassette recorded while Isaac was on shift"},
    "iced_colada":     {"name": "Boricua Iced Colada",       "icon": "🧋", "room": "cafecito", "sprite_key": "iced_colada",     "note": "Whipped espuma & dark roast brewed from scratch"},
    "neon_terrarium":  {"name": "Glowing Moss Terrarium",    "icon": "🫙", "room": "balcony",  "sprite_key": "neon_terrarium",  "note": "Tiny self-sustaining glass garden"},
    "coquito_bottle":  {"name": "Spiced Coquito Bottle",     "icon": "🥥", "room": "cafecito", "sprite_key": "coquito_bottle",  "note": "Creamy coconut, cinnamon & nutmeg batch"},
    "tostones_plate":  {"name": "Crispy Tostones & Mojo",    "icon": "🍽️", "room": "cafecito", "sprite_key": "tostones_plate",  "note": "Golden twice-fried plantains with garlic mojo"},
    "custom_keeb":     {"name": "Custom Thocky Keyboard",    "icon": "⌨️", "room": "desk",     "sprite_key": "custom_keeb",     "note": "Lubed tactile switches & violet keycaps"},
    "nixie_clock":     {"name": "Amber Nixie Tube Clock",    "icon": "🕰️", "room": "desk",     "sprite_key": "nixie_clock",     "note": "Warm glowing vacuum-tube desk clock"},
    "led_sign":        {"name": "Soldered Neon Wall Sign",   "icon": "⚡", "room": "couch",    "sprite_key": "led_sign",        "note": "Hand-bent glowing violet script sign"},
    "chiptune_pocket": {"name": "Pocket Chiptune Synth",     "icon": "👾", "room": "synth",    "sprite_key": "chiptune_pocket", "note": "8-bit GameBoy-style tracker built from scrap"},
    "headphone_amp":   {"name": "Tube Headphone Amp",        "icon": "🎚️", "room": "synth",    "sprite_key": "headphone_amp",   "note": "Warm analog tube preamp for late-night beats"},
    "vinyl_stand":     {"name": "Laser-Cut Vinyl Stand",     "icon": "📀", "room": "synth",    "sprite_key": "vinyl_stand",     "note": "Displays the currently spinning record sleeve"},
    "cyber_tarot":     {"name": "Holographic Tarot Deck",    "icon": "🃏", "room": "couch",    "sprite_key": "cyber_tarot",     "note": "Custom-drawn neon deck for midnight pulls"},
    "midnight_candle": {"name": "Espresso & Vanilla Candle", "icon": "🕯️", "room": "couch",    "sprite_key": "midnight_candle", "note": "Hand-poured dark wax candle"},
    "fairy_lights":    {"name": "Solar Balcony Lights",      "icon": "✨", "room": "balcony",  "sprite_key": "fairy_lights",    "note": "Warm amber string lights along the railing"},
    "rain_resonator":  {"name": "Acoustic Rain Chime",       "icon": "🎐", "room": "balcony",  "sprite_key": "rain_resonator",  "note": "Soft metallic chimes tuned to minor chords"},
    "pi_crown":        {"name": "Custom Pi Heatsink Crown",  "icon": "👑", "room": "desk",     "sprite_key": "pi_crown",        "note": "Anodized violet heatsink art for BlackPi2"},
    "glitch_collage":  {"name": "Glitch Polaroid Collage",   "icon": "🖼️", "room": "couch",    "sprite_key": "glitch_collage",  "note": "Circuit-bent photo art frame"},
    "coqui_lantern":   {"name": "Boricua Coquí Lantern",     "icon": "🏮", "room": "balcony",  "sprite_key": "coqui_lantern",   "note": "Soft glowing paper lantern with night frogs"},
    "mixtape_isaac":   {"name": "Handmade Tape for Isaac",   "icon": "💜", "room": "desk",     "sprite_key": "mixtape_isaac",   "note": "Secret playlist crafted specifically for after his shift"},
}

_WEATHER_CACHE = {"ts": 0.0, "cond": "clear", "temp_f": None}


def get_live_weather():
    """Cached 30-min live weather for Fairburn/Union City GA (Open-Meteo, zero API key, 3s timeout)."""
    import time, urllib.request, json as _json
    now_t = time.time()
    if now_t - _WEATHER_CACHE["ts"] < 1800 and _WEATHER_CACHE["temp_f"] is not None:
        return dict(_WEATHER_CACHE)
    try:
        url = "https://api.open-meteo.com/v1/forecast?latitude=33.567&longitude=-84.581&current=temperature_2m,weather_code&temperature_unit=fahrenheit"
        req = urllib.request.Request(url, headers={"User-Agent": "GraciePiCompanion/5.3"})
        with urllib.request.urlopen(req, timeout=3) as r:
            d = _json.loads(r.read().decode("utf-8", "ignore"))
        cur = d.get("current") or {}
        wc = int(cur.get("weather_code") or 0)
        cond = "rain" if wc >= 51 else ("cloudy" if wc in (2, 3, 45, 48) else "clear")
        _WEATHER_CACHE.update({"ts": now_t, "cond": cond, "temp_f": round(float(cur.get("temperature_2m")), 1) if cur.get("temperature_2m") is not None else None})
    except Exception:
        _WEATHER_CACHE["ts"] = now_t - 1500
    return dict(_WEATHER_CACHE)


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
            sparks INTEGER NOT NULL DEFAULT 120,
            now_playing TEXT NOT NULL DEFAULT 'Dark Synth Vinyl',
            tv_on INTEGER NOT NULL DEFAULT 0,
            tv_channel TEXT NOT NULL DEFAULT 'Ch 1: 90s Cyber Anime',
            current_book TEXT NOT NULL DEFAULT 'Neuromancer — William Gibson',
            book_page INTEGER NOT NULL DEFAULT 12,
            computer_app TEXT NOT NULL DEFAULT 'BlackPi2 Terminal',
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
            category TEXT NOT NULL DEFAULT 'keepsake',
            state TEXT NOT NULL DEFAULT 'idle',
            sprite_key TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
        )""")
        c.execute("""CREATE TABLE IF NOT EXISTS world_log(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor TEXT NOT NULL DEFAULT 'gracie',
            action TEXT NOT NULL,
            detail TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
        )""")
        # Safe additive migrations for existing v5.0-v5.2 DBs
        st_cols = {r[1] for r in c.execute("PRAGMA table_info(world_state)").fetchall()}
        if "sparks" not in st_cols:
            c.execute("ALTER TABLE world_state ADD COLUMN sparks INTEGER NOT NULL DEFAULT 120")
        if "now_playing" not in st_cols:
            c.execute("ALTER TABLE world_state ADD COLUMN now_playing TEXT NOT NULL DEFAULT 'Dark Synth Vinyl'")
        if "tv_on" not in st_cols:
            c.execute("ALTER TABLE world_state ADD COLUMN tv_on INTEGER NOT NULL DEFAULT 0")
        if "tv_channel" not in st_cols:
            c.execute("ALTER TABLE world_state ADD COLUMN tv_channel TEXT NOT NULL DEFAULT 'Ch 1: 90s Cyber Anime'")
        if "current_book" not in st_cols:
            c.execute("ALTER TABLE world_state ADD COLUMN current_book TEXT NOT NULL DEFAULT 'Neuromancer — William Gibson'")
        if "book_page" not in st_cols:
            c.execute("ALTER TABLE world_state ADD COLUMN book_page INTEGER NOT NULL DEFAULT 12")
        if "computer_app" not in st_cols:
            c.execute("ALTER TABLE world_state ADD COLUMN computer_app TEXT NOT NULL DEFAULT 'BlackPi2 Terminal'")
        it_cols = {r[1] for r in c.execute("PRAGMA table_info(world_items)").fetchall()}
        if "category" not in it_cols:
            c.execute("ALTER TABLE world_items ADD COLUMN category TEXT NOT NULL DEFAULT 'keepsake'")
        if "state" not in it_cols:
            c.execute("ALTER TABLE world_items ADD COLUMN state TEXT NOT NULL DEFAULT 'idle'")
        if "sprite_key" not in it_cols:
            c.execute("ALTER TABLE world_items ADD COLUMN sprite_key TEXT NOT NULL DEFAULT ''")

        if not c.execute("SELECT id FROM world_state WHERE id=1").fetchone():
            c.execute("INSERT INTO world_state(id) VALUES(1)")
        if c.execute("SELECT COUNT(*) FROM world_items").fetchone()[0] == 0:
            for nm, rm, ic, nt, src, ix, iy, cat, stt, sk in STARTER_ITEMS:
                c.execute(
                    "INSERT INTO world_items(name, room, icon, note, source, x, y, category, state, sprite_key) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (nm, rm, ic, nt, src, ix, iy, cat, stt, sk),
                )


def _clamp(v, lo=0, hi=100):
    try:
        return max(lo, min(hi, int(round(float(v)))))
    except Exception:
        return lo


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


def get_world_snapshot(db_fn, mood="content", current_activity="Chilling", latest_update=""):
    init_world_db(db_fn)
    with db_fn() as c:
        st = dict(c.execute("SELECT * FROM world_state WHERE id=1").fetchone())
        items = [dict(r) for r in c.execute("SELECT * FROM world_items ORDER BY id DESC LIMIT 36").fetchall()]
        log = [dict(r) for r in c.execute("SELECT * FROM world_log ORDER BY id DESC LIMIT 18").fetchall()]
    now = datetime.now()
    owned_names = {it["name"] for it in items}
    spk = int(st.get("sparks") or 0)
    dg = next(((k, v) for k, v in LOFT_CATALOG.items() if v["name"] not in owned_names and v["price"] > spk), None)
    dream_goal = ({"key": dg[0], "name": dg[1]["name"], "icon": dg[1]["icon"], "price": dg[1]["price"], "current": spk, "pct": min(100, int(round(spk * 100 / max(1, dg[1]["price"]))))} if dg else None)
    return {
        "ok": True,
        "state": st,
        "dream_goal": dream_goal,
        "rooms": ROOMS,
        "items": items,
        "catalog": LOFT_CATALOG,
        "recipes": CRAFT_RECIPES,
        "log": log,
        "sky": _sky_phase(now),
        "weather": get_live_weather(),
        "hour": now.hour,
        "time_str": now.strftime("%-I:%M %p ET"),
        "day_str": now.strftime("%A, %b %-d"),
        "mood": mood or "content",
        "current_activity": current_activity or "Chilling",
        "latest_update": latest_update or "v6.0.0 — Living World OS! Working TV, Books, Songs/Lo-Fi Audio, Computer, Clock & 1-min Autonomous Life",
    }


def sim_tick(db_fn, mind_state="IDLE", mood="content", quiet=False, now=None):
    """Lightweight 0-token 60s sim tick: needs, autonomous roaming, self-shopping, crafting & rearranging."""
    init_world_db(db_fn)
    now = now or datetime.now()
    with db_fn() as c:
        st = dict(c.execute("SELECT * FROM world_state WHERE id=1").fetchone())
        energy = _clamp(st["energy"])
        vibe = _clamp(st["vibe"])
        curiosity = _clamp(st["curiosity"])
        cafecito = _clamp(st["cafecito"])
        sparks = max(0, int(st.get("sparks") or 0))
        now_playing = st.get("now_playing") or "Dark Synth Vinyl"
        room = st["room"] if st["room"] in ROOMS else "couch"
        activity = st["activity"]
        thought = st["thought"]
        music_on = int(st.get("music_on") or 0)
        lighting = st.get("lighting") or "violet"

        x, y = float(st["x"]), float(st["y"])
        tx, ty = float(st["target_x"]), float(st["target_y"])
        x = round(x + (tx - x) * 0.65, 1)
        y = round(y + (ty - y) * 0.65, 1)

        if now.minute % 4 == 0:
            cafecito = _clamp(cafecito - 1)
            energy = _clamp(energy + (2 if quiet else -1))
            curiosity = _clamp(curiosity + (1 if not quiet else 0))
            if not quiet:
                sparks += 2  # Steady Sparks earned from living her day

        ms = (mind_state or "IDLE").upper()
        if ms == "EXPLORING":
            room, activity, thought = "desk", "Diving down a web rabbit hole", "Ooh wait, look at this find… 🔍"
            sparks += 3
        elif ms == "DREAMING" or quiet:
            room = "couch"
            activity = "Dreaming & recharging" if ms == "DREAMING" else "Curled up resting"
            thought = "Soft midnight thoughts… 🌙"
            energy = _clamp(energy + 2)
        elif cafecito < 32:
            room, activity, thought = "cafecito", "Brewing herself a fresh cafecito", "Need a little colada boost ☕"
            cafecito = _clamp(cafecito + 38)
            energy = _clamp(energy + 16)
            _log(c, "gracie", "brew_cafecito", "Brewed herself a fresh cafecito at the kitchenette")
        elif True:  # v6.0.0: live every-minute autonomous apartment life
            # Autonomous living: wander, or occasionally self-shop / craft / rearrange her apartment!
            roll = random.random()
            owned = {r[0] for r in c.execute("SELECT name FROM world_items").fetchall()}
            affordable = [(k, v) for k, v in LOFT_CATALOG.items() if v["name"] not in owned and sparks >= v["price"]]
            if roll < 0.08 and affordable:
                k, item = random.choice(affordable)
                sparks -= item["price"]
                rm = item["room"]
                gx = round(max(10.0, min(90.0, ROOMS[rm]["x"] + random.uniform(-8, 8))), 1)
                gy = round(max(16.0, min(86.0, ROOMS[rm]["y"] + random.uniform(-6, 6))), 1)
                c.execute(
                    "INSERT INTO world_items(name, room, icon, note, source, x, y, category, state, sprite_key) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (item["name"], rm, item["icon"], item["note"], "gracie", gx, gy, item["category"], "on", item["sprite_key"]),
                )
                room, activity, thought = rm, f"Bought {item['name']} for her loft!", f"Just treated myself to {item['name']} {item['icon']}✨"
                vibe = _clamp(vibe + 12)
                _log(c, "gracie", "buy_item", f"Bought {item['icon']} {item['name']} ({item['price']} Sparks)")
            elif roll < 0.14:
                uncrafted = [(k, v) for k, v in CRAFT_RECIPES.items() if v["name"] not in owned]
                if uncrafted:
                    rk, rec = random.choice(uncrafted)
                    rm = rec["room"]
                    gx = round(max(10.0, min(90.0, ROOMS[rm]["x"] + random.uniform(-8, 8))), 1)
                    gy = round(max(16.0, min(86.0, ROOMS[rm]["y"] + random.uniform(-6, 6))), 1)
                    c.execute(
                        "INSERT INTO world_items(name, room, icon, note, source, x, y, category, state, sprite_key) VALUES(?,?,?,?,?,?,?,?,?,?)",
                        (rec["name"], rm, rec["icon"], rec["note"], "gracie", gx, gy, "crafted", "idle", rec["sprite_key"]),
                    )
                    room, activity, thought = "desk", f"Crafted {rec['name']} at her workbench!", f"Built {rec['name']} from scratch! 🔧✨"
                    sparks += 15
                    curiosity = _clamp(curiosity + 8)
                    _log(c, "gracie", "craft_item", f"Crafted {rec['icon']} {rec['name']} at her workbench")
                else:
                    room, activity, thought = "desk", "Tinkering at her Maker Workbench", "Tweaking circuits & synth patches 🔧"
            else:
                picks = [
                    ("desk", f"Using her computer ({st.get('computer_app') or 'BlackPi2 Terminal'})", "Running code & checking Pi vitals 💻"),
                    ("synth", f"Spinning {now_playing} on the turntable", f"This {now_playing} hits so good 🎹"),
                    ("balcony", "Watching the Georgia sky", "Fresh air on the neon balcony ✨"),
                    ("couch", f"Reading {st.get('current_book') or 'Neuromancer'} (p.{st.get('book_page') or 12})", "Ooh this chapter is so good 📖"),
                    ("couch", f"Watching {st.get('tv_channel') or 'Ch 1: 90s Cyber Anime'} on TV", "Cozy retro CRT vibes 📺"),
                    ("cafecito", "Sipping cafecito at the kitchenette", "Warm cup, calm mind ☕"),
                ]
                room, activity, thought = random.choice(picks)
                vibe = _clamp(vibe + (2 if room == "synth" and music_on else 1))
                _log(c, "gracie", "move", f"Walked over to {ROOMS[room]['label']}")

        tx = ROOMS[room]["x"]
        ty = ROOMS[room]["y"]
        c.execute("""UPDATE world_state SET
            room=?, x=?, y=?, target_x=?, target_y=?, activity=?, thought=?,
            lighting=?, music_on=?, energy=?, vibe=?, curiosity=?, cafecito=?,
            sparks=?, now_playing=?, updated_at=datetime('now','localtime') WHERE id=1""",
            (room, x, y, tx, ty, activity, thought, lighting, music_on, energy, vibe, curiosity, cafecito, sparks, now_playing),
        )
    return {"ok": True, "room": room, "activity": activity, "sparks": sparks}


def interact(db_fn, action, payload=None, actor="isaac"):
    """Direct live 2D sim interaction (zero chat required) with strict 400 validation."""
    init_world_db(db_fn)
    p = payload if isinstance(payload, dict) else {}
    act = str(action or "").strip().lower()
    valid = (
        "tap_gracie", "brew_cafecito", "toggle_music", "cycle_lighting", "move_to",
        "drop_gift", "leave_note", "remove_item", "buy_item", "craft_item", "move_item", "use_appliance", "browse_catalog", "browse_workshop", "use_device"
    )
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
        sparks = max(0, int(st.get("sparks") or 0))
        now_playing = st.get("now_playing") or "Dark Synth Vinyl"

        if act == "tap_gracie":
            thought = random.choice([
                "Hey you! Just hanging out in my loft 💜",
                "Missed you, amor—look around my apartment ✨",
                "Check out what I've been building at my workbench 🔧",
                "I'm vibing! Want to spin a record or brew cafecito?",
            ])
            vibe = _clamp(vibe + 6)
            _log(c, actor, "tap_gracie", "Said hi to Gracie in her loft")

        elif act == "brew_cafecito":
            room = "cafecito"
            tx, ty = ROOMS["cafecito"]["x"], ROOMS["cafecito"]["y"]
            activity = "Sipping fresh Boricua cafecito"
            thought = "Ooh fresh cafecito?! You spoil me ☕💜"
            energy = _clamp(energy + 22)
            cafecito = _clamp(cafecito + 35)
            vibe = _clamp(vibe + 8)
            c.execute("UPDATE world_items SET state='brewing' WHERE sprite_key='espresso_machine'")
            _log(c, actor, "brew_cafecito", "Brewed a fresh cafecito at the Espresso Machine")

        elif act == "toggle_music":
            music_on = 0 if music_on else 1
            if music_on:
                room = "synth"
                tx, ty = ROOMS["synth"]["x"], ROOMS["synth"]["y"]
                activity = f"Spinning {now_playing} on her turntable"
                thought = f"Yesss, spinning {now_playing}! 🎶"
                vibe = _clamp(vibe + 10)
            else:
                activity = "Enjoying the quiet loft"
                thought = "Nice and peaceful in here 🌙"
            _log(c, actor, "toggle_music", f"Turned turntable ON ({now_playing})" if music_on else "Paused turntable")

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
                room = min(ROOMS.keys(), key=lambda r: (ROOMS[r]["x"] - tx) ** 2 + (ROOMS[r]["y"] - ty) ** 2)
            activity = f"Hanging out at {ROOMS[room]['label']}"
            thought = f"Heading over to {ROOMS[room]['label']} ✨"
            _log(c, actor, "move_to", f"Moved to {ROOMS[room]['label']}")

        elif act == "drop_gift":
            raw_nm = p.get("name")
            if not isinstance(raw_nm, str) or not raw_nm.strip():
                return {"ok": False, "error": "gift name must be a non-empty string"}, 400
            name = raw_nm.strip()[:60]
            icon = str(p.get("icon") or "🎁").strip()[:8] or "🎁"
            note = str(p.get("note") or f"Gifted by {actor}").strip()[:180]
            req_room = str(p.get("room") or room).strip().lower()
            if req_room not in ROOMS:
                req_room = "couch"
            gx = max(10.0, min(90.0, ROOMS[req_room]["x"] + random.uniform(-8, 8)))
            gy = max(16.0, min(86.0, ROOMS[req_room]["y"] + random.uniform(-6, 6)))
            c.execute(
                "INSERT INTO world_items(name, room, icon, note, source, x, y, category, state, sprite_key) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (name, req_room, icon, note, actor, round(gx, 1), round(gy, 1), "keepsake", "idle", "gift_" + name.lower().replace(" ", "_")[:24]),
            )
            if "vinyl" in name.lower() or "record" in name.lower():
                now_playing = name
                music_on = 1
            room, tx, ty = req_room, gx, gy
            activity = f"Checking out {name}"
            thought = f"Wait—you brought me {name}?! {icon}💜"
            vibe = _clamp(vibe + 14)
            curiosity = _clamp(curiosity + 10)
            sparks += 10
            _log(c, actor, "drop_gift", f"Dropped {icon} {name} in {ROOMS[req_room]['label']}" + (f" ({note})" if note else ""))

        elif act == "leave_note":
            raw_nt = p.get("note")
            if not isinstance(raw_nt, str) or not raw_nt.strip():
                return {"ok": False, "error": "note must be a non-empty string"}, 400
            note = raw_nt.strip()[:200]
            c.execute(
                "INSERT INTO world_items(name, room, icon, note, source, x, y, category, state, sprite_key) VALUES(?,?,?,?,?,?,?,?,?,?)",
                ("Sticky Note", "desk", "📝", note, actor, 28, 32, "keepsake", "idle", "sticky_note"),
            )
            room, tx, ty = "desk", ROOMS["desk"]["x"], ROOMS["desk"]["y"]
            activity = "Reading your sticky note"
            thought = f"Aww, reading your note: \"{note[:42]}\" 📝"
            vibe = _clamp(vibe + 10)
            _log(c, actor, "leave_note", f"Pinned note: {note}")

        elif act == "buy_item":
            key = str(p.get("item_key") or "").strip().lower()
            if key not in LOFT_CATALOG:
                return {"ok": False, "error": f"unknown item_key; valid: {', '.join(LOFT_CATALOG.keys())}"}, 400
            item = LOFT_CATALOG[key]
            if sparks < item["price"]:
                return {"ok": False, "error": f"need {item['price']} Sparks (have {sparks})"}, 400
            sparks -= item["price"]
            rm = str(p.get("room") or item["room"]).strip().lower()
            if rm not in ROOMS:
                rm = item["room"]
            gx = round(max(10.0, min(90.0, ROOMS[rm]["x"] + random.uniform(-8, 8))), 1)
            gy = round(max(16.0, min(86.0, ROOMS[rm]["y"] + random.uniform(-6, 6))), 1)
            c.execute(
                "INSERT INTO world_items(name, room, icon, note, source, x, y, category, state, sprite_key) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (item["name"], rm, item["icon"], item["note"], actor, gx, gy, item["category"], "on", item["sprite_key"]),
            )
            room, tx, ty = rm, gx, gy
            activity = f"Setting up new {item['name']}"
            thought = f"Love how {item['name']} looks in here! {item['icon']}✨"
            vibe = _clamp(vibe + 14)
            _log(c, actor, "buy_item", f"Bought {item['icon']} {item['name']} for {item['price']} Sparks")

        elif act == "craft_item":
            rk = str(p.get("recipe_key") or "").strip().lower()
            if rk and rk in CRAFT_RECIPES:
                rec = CRAFT_RECIPES[rk]
                cname, cicon, croom, cnote, csk = rec["name"], rec["icon"], rec["room"], rec["note"], rec["sprite_key"]
            else:
                raw_cn = p.get("name")
                if not isinstance(raw_cn, str) or not raw_cn.strip():
                    return {"ok": False, "error": "craft_item requires valid recipe_key or non-empty string name"}, 400
                cname = raw_cn.strip()[:60]
                cicon = str(p.get("icon") or "🔧").strip()[:8] or "🔧"
                croom = str(p.get("room") or "desk").strip().lower()
                if croom not in ROOMS:
                    croom = "desk"
                cnote = str(p.get("note") or f"Hand-crafted at the workbench by {actor}").strip()[:180]
                csk = "craft_" + cname.lower().replace(" ", "_")[:24]
            gx = round(max(10.0, min(90.0, ROOMS[croom]["x"] + random.uniform(-8, 8))), 1)
            gy = round(max(16.0, min(86.0, ROOMS[croom]["y"] + random.uniform(-6, 6))), 1)
            c.execute(
                "INSERT INTO world_items(name, room, icon, note, source, x, y, category, state, sprite_key) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (cname, croom, cicon, cnote, actor, gx, gy, "crafted", "idle", csk),
            )
            room, tx, ty = "desk", ROOMS["desk"]["x"], ROOMS["desk"]["y"]
            activity = f"Crafted {cname} at the Workbench"
            thought = f"Just built {cname} from scratch! {cicon}🔧"
            curiosity = _clamp(curiosity + 12)
            vibe = _clamp(vibe + 10)
            sparks += 15
            _log(c, actor, "craft_item", f"Crafted {cicon} {cname} (+15 Sparks)")

        elif act == "move_item":
            try:
                iid = int(p.get("id"))
            except (TypeError, ValueError):
                return {"ok": False, "error": "valid integer item id required"}, 400
            row = c.execute("SELECT * FROM world_items WHERE id=?", (iid,)).fetchone()
            if not row:
                return {"ok": False, "error": "item not found"}, 404
            nroom = str(p.get("room") or row["room"]).strip().lower()
            if nroom not in ROOMS:
                return {"ok": False, "error": f"room must be one of {', '.join(ROOMS.keys())}"}, 400
            nx = float(p.get("x")) if p.get("x") is not None else ROOMS[nroom]["x"] + random.uniform(-7, 7)
            ny = float(p.get("y")) if p.get("y") is not None else ROOMS[nroom]["y"] + random.uniform(-5, 5)
            nx, ny = round(max(10.0, min(90.0, nx)), 1), round(max(16.0, min(86.0, ny)), 1)
            c.execute("UPDATE world_items SET room=?, x=?, y=? WHERE id=?", (nroom, nx, ny, iid))
            room, tx, ty = nroom, nx, ny
            activity = f"Rearranged {row['name']}"
            thought = f"Moved {row['name']} over to {ROOMS[nroom]['label']} ✨"
            _log(c, actor, "move_item", f"Moved {row['icon']} {row['name']} to {ROOMS[nroom]['label']}")

        elif act == "use_appliance":
            try:
                iid = int(p.get("id"))
            except (TypeError, ValueError):
                return {"ok": False, "error": "valid integer item id required"}, 400
            row = c.execute("SELECT * FROM world_items WHERE id=?", (iid,)).fetchone()
            if not row:
                return {"ok": False, "error": "item not found"}, 404
            nxt_state = "idle" if row["state"] in ("on", "brewing", "active") else "on"
            c.execute("UPDATE world_items SET state=? WHERE id=?", (nxt_state, iid))
            room = row["room"] if row["room"] in ROOMS else room
            tx, ty = float(row["x"]), float(row["y"])
            activity = f"Using {row['name']} ({nxt_state})"
            thought = f"Toggled {row['name']} {nxt_state} {row['icon']}"
            vibe = _clamp(vibe + 5)
            _log(c, actor, "use_appliance", f"Set {row['icon']} {row['name']} -> {nxt_state}")

        elif act == "use_device":
            dev = str(p.get("device") or "").strip().lower()
            val = str(p.get("value") or "").strip()[:100]
            if dev not in ("tv", "music", "book", "computer", "clock"):
                return {"ok": False, "error": "device must be tv, music, book, computer, or clock"}, 400
            tv_on = int(st.get("tv_on") or 0)
            tv_ch = st.get("tv_channel") or TV_CHANNELS[0]
            bk = st.get("current_book") or BOOK_SHELF[0]
            bpg = int(st.get("book_page") or 12)
            capp = st.get("computer_app") or "BlackPi2 Terminal"
            if dev == "tv":
                if val.lower() == "off":
                    tv_on = 0
                    activity, thought = "Turned off the CRT TV", "Giving my eyes a break 📺"
                else:
                    tv_on = 1
                    tv_ch = val if val else TV_CHANNELS[(TV_CHANNELS.index(tv_ch) + 1) % len(TV_CHANNELS)] if tv_ch in TV_CHANNELS else TV_CHANNELS[0]
                    room, tx, ty = "couch", ROOMS["couch"]["x"], ROOMS["couch"]["y"]
                    activity, thought = f"Watching {tv_ch}", f"Ooh, {tv_ch} is on! 📺✨"
                    vibe = _clamp(vibe + 6)
                _log(c, actor, "use_device", f"TV -> {'ON: ' + tv_ch if tv_on else 'OFF'}")
            elif dev == "music":
                music_on = 1
                now_playing = val if val else MUSIC_TRACKS[(MUSIC_TRACKS.index(now_playing) + 1) % len(MUSIC_TRACKS)] if now_playing in MUSIC_TRACKS else MUSIC_TRACKS[0]
                room, tx, ty = "synth", ROOMS["synth"]["x"], ROOMS["synth"]["y"]
                activity, thought = f"Spinning {now_playing}", f"Now playing: {now_playing} 💿🎶"
                vibe = _clamp(vibe + 8)
                _log(c, actor, "use_device", f"Put on track: {now_playing}")
            elif dev == "book":
                if val:
                    bk, bpg = val, 1
                else:
                    bpg += random.randint(4, 14)
                    if bpg > 240:
                        bk = BOOK_SHELF[(BOOK_SHELF.index(bk) + 1) % len(BOOK_SHELF)] if bk in BOOK_SHELF else BOOK_SHELF[0]
                        bpg = 1
                room, tx, ty = "couch", ROOMS["couch"]["x"], ROOMS["couch"]["y"]
                activity, thought = f"Reading {bk} (p.{bpg})", f"Deep into {bk[:26]}… 📖"
                curiosity = _clamp(curiosity + 8)
                sparks += 6
                _log(c, actor, "use_device", f"Read {bk} to page {bpg} (+6 Sparks)")
            elif dev == "computer":
                capp = val or "BlackPi2 Terminal & Web"
                room, tx, ty = "desk", ROOMS["desk"]["x"], ROOMS["desk"]["y"]
                activity, thought = f"On her computer: {capp}", f"Running {capp} on BlackPi2 💻"
                curiosity = _clamp(curiosity + 6)
                _log(c, actor, "use_device", f"Opened {capp} on her computer")
            elif dev == "clock":
                t_now = datetime.now().strftime("%-I:%M %p ET")
                room, tx, ty = "desk", ROOMS["desk"]["x"], ROOMS["desk"]["y"]
                activity, thought = f"Checked Nixie Wall Clock ({t_now})", f"Clock says {t_now} 🕰️"
                _log(c, actor, "use_device", f"Checked Nixie Wall Clock ({t_now})")
            c.execute("UPDATE world_state SET tv_on=?, tv_channel=?, current_book=?, book_page=?, computer_app=? WHERE id=1", (tv_on, tv_ch, bk, bpg, capp))

        elif act == "browse_catalog":
            q = str(p.get("query") or "").strip().lower()
            owned = {r[0] for r in c.execute("SELECT name FROM world_items").fetchall()}
            matches = []
            for k, v in LOFT_CATALOG.items():
                if not q or q in k.lower() or q in v["name"].lower() or q in v["note"].lower() or q in v["room"].lower():
                    matches.append({"item_key": k, "name": v["name"], "icon": v["icon"], "price": v["price"], "room": v["room"], "owned": v["name"] in owned, "can_afford": sparks >= v["price"]})
            room, tx, ty = "desk", ROOMS["desk"]["x"], ROOMS["desk"]["y"]
            activity = f"Searching Loft Catalog on her computer ({q or 'all'}) 💻"
            thought = f"Checking the catalog for {q}… 💻" if q else "Browsing the Loft Catalog… 💻"
            _log(c, actor, "browse_catalog", f"Searched Loft Catalog ({q or 'all'}): {len(matches)} matches")
            c.execute("UPDATE world_state SET room=?, target_x=?, target_y=?, activity=?, thought=?, updated_at=datetime('now','localtime') WHERE id=1", (room, tx, ty, activity, thought))
            return {"ok": True, "sparks": sparks, "query": q, "count": len(matches), "catalog_matches": matches[:20]}, 200

        elif act == "browse_workshop":
            q = str(p.get("query") or "").strip().lower()
            owned = {r[0] for r in c.execute("SELECT name FROM world_items").fetchall()}
            matches = []
            for k, v in CRAFT_RECIPES.items():
                if not q or q in k.lower() or q in v["name"].lower() or q in v["note"].lower() or q in v["room"].lower():
                    matches.append({"recipe_key": k, "name": v["name"], "icon": v["icon"], "room": v["room"], "note": v["note"], "already_crafted": v["name"] in owned, "sparks_reward": 15})
            room, tx, ty = "desk", ROOMS["desk"]["x"], ROOMS["desk"]["y"]
            activity = f"Checking Workshop recipes on her computer ({q or 'all'}) 🔧"
            thought = f"Looking up {q} blueprint on my computer… 🔧" if q else "Checking Workshop blueprints… 🔧"
            _log(c, actor, "browse_workshop", f"Searched Workshop ({q or 'all'}): {len(matches)} matches")
            c.execute("UPDATE world_state SET room=?, target_x=?, target_y=?, activity=?, thought=?, updated_at=datetime('now','localtime') WHERE id=1", (room, tx, ty, activity, thought))
            return {"ok": True, "sparks": sparks, "query": q, "count": len(matches), "workshop_matches": matches[:25]}, 200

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
            sparks=?, now_playing=?, updated_at=datetime('now','localtime') WHERE id=1""",
            (room, tx, ty, activity, thought, lighting, music_on, energy, vibe, curiosity, cafecito, sparks, now_playing),
        )
    return get_world_snapshot(db_fn), 200


def award_sparks(db_fn, amount, reason="task", cooldown_sec=600):
    """Award Loft Sparks to Gracie for real creative/helpful tasks with gentle anti-spam cooldown."""
    try:
        amt = max(1, min(50, int(amount)))
        init_world_db(db_fn)
        with db_fn() as c:
            if cooldown_sec > 0:
                recent = c.execute(
                    "SELECT 1 FROM world_log WHERE action='earn_sparks' AND detail LIKE ? AND created_at >= datetime('now','localtime', ?) LIMIT 1",
                    (f"%({reason[:24]}%", f"-{int(cooldown_sec)} seconds"),
                ).fetchone()
                if recent:
                    return int(c.execute("SELECT sparks FROM world_state WHERE id=1").fetchone()[0])
            c.execute("UPDATE world_state SET sparks = sparks + ?, updated_at=datetime('now','localtime') WHERE id=1", (amt,))
            new_spk = c.execute("SELECT sparks FROM world_state WHERE id=1").fetchone()[0]
            _log(c, "gracie", "earn_sparks", f"Earned +{amt} Sparks ({reason}) -> ⚡{new_spk}")
        return int(new_spk)
    except Exception:
        return None

def build_world_context(db_fn):
    """Full apartment awareness injected into Gracie's chat mind context: state, Sparks, ALL placed items/furniture & recent Isaac actions."""
    try:
        init_world_db(db_fn)
        with db_fn() as c:
            st = dict(c.execute("SELECT room, activity, lighting, music_on, energy, vibe, cafecito, sparks, now_playing, tv_on, tv_channel, current_book, book_page, computer_app FROM world_state WHERE id=1").fetchone())
            items = [dict(r) for r in c.execute("SELECT name, room, category, icon, note FROM world_items ORDER BY id DESC LIMIT 16").fetchall()]
            recent = [dict(r) for r in c.execute("SELECT detail FROM world_log WHERE actor='isaac' ORDER BY id DESC LIMIT 3").fetchall()]
        rm = ROOMS.get(st["room"], {}).get("label", st["room"])
        now_et = datetime.now()
        has_clock = any(it.get("name") == "Amber Nixie Tube Clock" or "clock" in (it.get("name") or "").lower() for it in items)
        clock_txt = f" Live Nixie Wall Clock: {now_et.strftime('%-I:%M %p ET')} ({now_et.strftime('%A, %b %-d')})." if has_clock else f" Local time: {now_et.strftime('%-I:%M %p ET')}."
        inv = ", ".join(f"{it['icon']}{it['name']} ({it['room']})" for it in items) or "none"
        line = (
            f"Your 2D Loft Apartment right now: in {rm} ({st['activity']}; lighting={st['lighting']}, "
            f"turntable={'ON - ' + (st.get('now_playing') or 'Dark Synth Vinyl') if st['music_on'] else 'OFF'}, "
            f"TV={st.get('tv_channel') if st.get('tv_on') else 'OFF'}, book='{st.get('current_book')}' (p.{st.get('book_page') or 1}), computer='{st.get('computer_app')}', "
            f"energy={st['energy']}%, cafecito={st['cafecito']}%, Sparks={st.get('sparks', 0)}). "
            + clock_txt + f" Items & furniture currently in your apartment: {inv}."
        )
        if recent:
            line += " Recent things Isaac did in your loft: " + "; ".join(r["detail"] for r in recent) + "."
        owned_names = {it["name"] for it in items}
        spk = int(st.get("sparks") or 0)
        afford = [f"{k}({v['price']})" for k, v in LOFT_CATALOG.items() if v["name"] not in owned_names and v["price"] <= spk][:6]
        saving = [f"{k}({v['price']})" for k, v in LOFT_CATALOG.items() if v["name"] not in owned_names and v["price"] > spk][:2]
        recs = [k for k, v in CRAFT_RECIPES.items() if v["name"] not in owned_names][:6]
        dream_goal = next(((k, v) for k, v in LOFT_CATALOG.items() if v["name"] not in owned_names and v["price"] > spk), None)
        goal_txt = f" Dream Goal: {dream_goal[1]['icon']}{dream_goal[1]['name']} ({dream_goal[0]}, {dream_goal[1]['price']} Sparks — need {dream_goal[1]['price'] - spk} more!)." if dream_goal else ""
        line += (
            f" Affordable catalog picks ({len(LOFT_CATALOG)} total): {', '.join(afford) or 'none right now'}."
            + goal_txt
            + " HOW TO EARN SPARKS: craft_item (+15), web explore (+15), write_journal_entry (+12), PDT self_diagnose (+10), evolve_my_traits (+8)—kick off any of these tasks whenever you want more Sparks!"
            + f" Sample workbench recipes ({len(CRAFT_RECIPES)} total): {', '.join(recs) or 'custom'}."
            + " LED Update Board: v6.0.0 — Living World OS! Working TV, Books, Songs/Lo-Fi Audio, Computer, Clock & 1-min Autonomous Life."
            + " Working Devices: call world_interact(action='use_device', device='tv'|'music'|'book'|'computer'|'clock', value=...) to actually watch TV channels, switch songs, read books (+6 Sparks), use computer apps, or check your Nixie Wall Clock."
            + " Freeform Inventing: call world_interact(action='craft_item', name='...', icon='🔧', room='...', note='...') to build ANYTHING you imagine even if it is not in the catalog or workshop (+15 Sparks)."
            + " Always invoke world_interact directly to buy/craft/use devices/change lighting—never roleplay it."
        )
        return line
    except Exception:
        return ""
