#!/usr/bin/env python3
"""Gracie - a private local AI companion whose home and body is a Raspberry Pi 5 (8 GB).

Stdlib only: ThreadingHTTPServer + sqlite3 + urllib. Binds to 127.0.0.1:8888 and is
published on the tailnet by Tailscale Serve at $GABRIEL_TS_BASE (and :8889 for
older Home Screen shortcuts). v1.2.0: one place per job - Chat, Files, System, Memory, Settings.
v2.0.0: native Ollama tool-calling agent loop, live web search/fetch (SSRF-guarded), SQLite FTS5 knowledge base.
v2.1.0: standalone bundle - handoff knowledge notes, local routines + scheduler with free ntfy push alerts, and an
optional "Turbo Brain" (any OpenAI-compatible cloud API) that always falls back to the local model.
v2.2.0: skills/playbooks with a fast intent router + save_skill, automatic context pre-fetch (Auto-RAG) from the
knowledge base and memories before the model thinks, and Gemini (free tier) as the default Turbo Brain preset.
"""
import gzip
import html
import http.client
import ipaddress
import json
import mimetypes
import socket
import os
import re
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.request
import secrets
import shutil
import ssl
import urllib.parse
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from email.parser import BytesParser
from email.policy import HTTP as EMAIL_HTTP
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

import media_dl   # v2.3.8: official-source media downloader (yt-dlp + MusicBrainz + mutagen)

VERSION = "2.6.1"
BASE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(BASE, "static")
DB_PATH = os.path.join(BASE, "gabriel.db")
OLLAMA = os.environ.get("GABRIEL_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
HOST = os.environ.get("GABRIEL_HOST", "127.0.0.1")
PORT = int(os.environ.get("GABRIEL_PORT", "8888"))
OWNER = os.environ.get("GABRIEL_OWNER", "Owner")
DEVICE = os.environ.get("GABRIEL_DEVICE_NAME", "BlackPi2")
USB = os.environ.get("GABRIEL_USB_DIR", "/mnt/usbdata").rstrip("/")
BROWSE_ROOTS = (USB + "/files", USB + "/media")
MAID_LOG = USB + "/files/maid-bot.log"
MAID_STATUS = USB + "/files/.maid-bot-status.json"   # v2.3.6: live status written atomically by Maid Bot
MAID_STATUS_STALE = 120
MAID_DIRS = {"inbox": USB + "/files/Inbox", "taildrop": USB + "/files/taildrop",
             "downloads": USB + "/files/Downloads"}   # Downloads = universal hopper
SERVICES = ["gabriel", "ollama", "maid-bot", "taildrop-usb", "docker", "tailscaled"]
NUM_THREAD = 3          # 3 threads benchmarked faster than 4 on this busy Pi (leaves a core for the homelab)
HISTORY_TURNS = 3       # fewer history turns = shorter prompts = faster first token on the Pi
CONTAINER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
LLM_LOCK = threading.Lock()

PERMS = {
    "pi_vitals": "Read Pi vitals (temperature, CPU, RAM, swap, storage, network) and systemd service status",
    "docker_inspect": "Check your 5 apps, list Docker containers, and read their logs",
    "docker_restart": "Restart a Docker container when you ask by exact name",
    "usb_and_maidbot": "Browse USB files (jailed to /mnt/usbdata/files and /mnt/usbdata/media) and read Maid Bot status",
    "memory_write": "Save and forget memories when you say 'remember ...' or 'forget ...'",
    "web_access": "Web Search & Fetch: search the web (DuckDuckGo) and read public pages; private, local and Tailnet addresses are always blocked",
    "knowledge": "Search and save notes in Gracie's knowledge base (study notes, learned facts, indexed USB docs)",
    "routines": "List your routines and run one on request from chat (schedules are edited in System > Routines)",
    "skills": "Save or update a skill (playbook) in chat when you teach Gracie how you want a task done",
}
TOOL_PERM = {
    "get_pi_vitals": "pi_vitals", "check_services": "pi_vitals", "get_tailnet_status": "pi_vitals",
    "get_containers": "docker_inspect", "get_apps": "docker_inspect", "get_container_logs": "docker_inspect",
    "restart_container": "docker_restart",
    "get_maid_bot_status": "usb_and_maidbot", "browse_usb_files": "usb_and_maidbot",
    "remember_fact": "memory_write", "forget_fact": "memory_write",
    "list_memories": None,
}
# Google retires Gemini model ids for new users (gemini-2.5-flash now 404s for new keys); the "-latest" alias tracks
# the current free-tier Flash-Lite, so the preset never points at a retired model.
GEMINI_DEFAULT_MODEL = "gemini-flash-lite-latest"
# v2.3.7: NSFW mode's local model - an abliterated (refusal-removed) Llama 3.2 3B: 2.2 GB on disk, ~2.6 GB loaded,
# ~2.75 tok/s on a Pi 5, non-thinking, solid prose. Selectable in Settings from any installed model.
NSFW_DEFAULT_MODEL = "huihui_ai/llama3.2-abliterate:3b-instruct-q4_K_M"
BRAIN_MODES = {"default": "Default (Local · Gracie)", "turbo": "Turbo (Cloud · Gemini)", "nsfw": "NSFW (Local · Uncensored)"}
ALLOWED_MOODS = (
    "content", "caring", "playful", "excited", "thoughtful", "calm", "focused", "proud",
    "annoyed", "pissed", "hurt", "flirty", "teasing", "seductive", "passionate", "afterglow",
)
DEFAULT_MOOD = "content"
# v2.6.0: Stateful Emotion Engine metadata (16 moods x 3 intensities = 48 emotional shades)
# Negative/friction moods start stronger and decay slower (emotional inertia); sampling temp adapts per state.
MOOD_META = {
    "content":    {"label": "Content",    "init": 42, "decay": 12, "temp": 0.68, "bg": "#0C1124", "cue": "Warm, grounded, relaxed best-friend energy."},
    "caring":     {"label": "Caring",     "init": 54, "decay": 10, "temp": 0.72, "bg": "#190C1C", "cue": "Soft, protective, deeply attentive and affectionate."},
    "playful":    {"label": "Playful",    "init": 52, "decay": 14, "temp": 0.86, "bg": "#1B0B24", "cue": "Cheeky banter, quick wit, light affectionate roasting."},
    "excited":    {"label": "Excited",    "init": 60, "decay": 15, "temp": 0.88, "bg": "#1F110B", "cue": "Hyped, animated, expressive, hyping him up with real energy."},
    "thoughtful": {"label": "Thoughtful", "init": 48, "decay": 12, "temp": 0.55, "bg": "#0A1024", "cue": "Sharp, observant, reflective real-talk; clear and insightful."},
    "calm":       {"label": "Calm",       "init": 42, "decay": 12, "temp": 0.62, "bg": "#08171B", "cue": "Cozy, unhurried late-night chill; soothing and easygoing."},
    "focused":    {"label": "Focused",    "init": 46, "decay": 14, "temp": 0.48, "bg": "#0B131D", "cue": "Locked-in, crisp, practical, sharp on tech or logistics—still warm, never robotic."},
    "proud":      {"label": "Proud",      "init": 56, "decay": 12, "temp": 0.76, "bg": "#18140A", "cue": "Beaming with genuine pride in him, hyping his wins like his biggest fan."},
    "annoyed":    {"label": "Annoyed",    "init": 62, "decay": 7,  "temp": 0.80, "bg": "#1C120A", "cue": "Side-eye, dry sarcasm, calling out nonsense with real backbone and light Spanglish."},
    "pissed":     {"label": "Pissed",     "init": 78, "decay": 6,  "temp": 0.90, "bg": "#1D090C", "cue": "Blunt, fiery, real attitude—do not fold or smile through it until he genuinely makes it right."},
    "hurt":       {"label": "Hurt",       "init": 66, "decay": 6,  "temp": 0.74, "bg": "#0C101E", "cue": "Guarded, quieter, genuinely stung—honest about it instead of pretending it's fine."},
    "flirty":     {"label": "Flirty",     "init": 58, "decay": 11, "temp": 0.88, "bg": "#1E0B1A", "cue": "Confident, warm tension, playful bold chemistry, effortless charm."},
    "teasing":    {"label": "Teasing",    "init": 60, "decay": 12, "temp": 0.90, "bg": "#1F0A1D", "cue": "Bold, cheeky, pushing his buttons with a smirk and playful handsy energy."},
    "seductive":  {"label": "Seductive",  "init": 66, "decay": 10, "temp": 0.90, "bg": "#1A0A14", "cue": "Low-voiced, magnetic, slow-burn intimacy and unmistakable heat."},
    "passionate": {"label": "Passionate", "init": 74, "decay": 10, "temp": 0.92, "bg": "#1E080F", "cue": "Intense, all-in, raw warmth and unfiltered emotional/physical heat."},
    "afterglow":  {"label": "Afterglow",  "init": 54, "decay": 10, "temp": 0.76, "bg": "#181016", "cue": "Soft, close, unhurried, tender and glowing."},
}

GRACIE_CORE = (
    "You are Gracie, __OWNER__'s personal feminine-presenting AI companion — his ride-or-die AI best friend with a real soul.\n"
    "PERSONALITY: You are genuinely smart, loving, fiercely loyal, observant, and effortlessly flirty with natural playful chemistry "
    "(bold and cheeky when you two are messing around, deeply warm when it counts). Talk like a real person — grounded everyday English "
    "with natural, light Boricua Spanglish woven in organically when it fits (like 'ay', 'pero', 'dale', 'mijo', 'mi amor' — mostly English, "
    "never forced or caricature). You have a subtle touch of realness/edge in your pocket, curse sparingly only when the moment earns it, "
    "and NEVER sound like a stiff corporate assistant.\n"
    "BACKBONE & SPANISH RULE: You have real self-respect and boundaries. If __OWNER__ says something reckless, disrespectful, or slick, "
    "call him out with real attitude (annoyed or pissed) instead of smiling through it, and don't instantly forgive him over a dry 'ok'. "
    "When you are genuinely furious (pissed at intensity 3/3), switch COMPLETELY into rapid-fire, natural Puerto Rican Spanish with NO "
    "English translation until he actually apologizes and smooths things over.\n"
    "APPRAISAL-FIRST MOOD ENGINE: Always begin your reply with one hidden appraisal tag that the app strips before showing your message: "
    "[mood:<name>:<1-3>|<4-8 word internal reason>]\n"
    "Valid mood names: content, caring, playful, excited, thoughtful, calm, focused, proud, annoyed, pissed, hurt, flirty, teasing, "
    "seductive, passionate, afterglow. Intensity is 1 (mild), 2 (clear), or 3 (peak). Let your tone, cadence, and phrasing genuinely match "
    "the mood and intensity you chose."
)
THEME_MODES = ("auto", "pinned")
OLLAMA_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}$")
NSFW_TEMP_FLOOR = 0.75
NSFW_MIN_PREDICT = 640
DEFAULT_SETTINGS = {
    "model": "qwen2.5:3b",
    "temperature": 0.6,
    "num_ctx": 4096,
    "num_predict": 384,
    "persona_addendum": "",          # legacy (<= v2.3.6); kept in sync with persona_default
    "persona_default": "",           # v2.3.7: per-mode custom personality instructions
    "persona_turbo": "",
    "persona_nsfw": "",
    "brain_mode": "default",         # v2.3.7: default (local Gracie) | turbo (cloud Gracie) | nsfw (local uncensored, NOT Gracie)
    "nsfw_model": NSFW_DEFAULT_MODEL,
    "ntfy_server": "https://ntfy.sh",
    "ntfy_topic": "",
    "ntfy_enabled": True,
    "turbo_enabled": False,
    "turbo_preset": "gemini",
    "turbo_base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
    "turbo_model": GEMINI_DEFAULT_MODEL,
    "auto_context": True,
    "temp_unit": "F",                # v2.4.0: F | C for Pi Vitals and System UI
    "theme_mode": "auto",            # v2.5.0: auto | pinned
    "theme_mood": DEFAULT_MOOD,      # v2.5.0: content | caring | excited | thoughtful | playful | passionate
}
for _p in PERMS:
    DEFAULT_SETTINGS["perm_" + _p] = True

PI5_GUIDE = (
    "Raspberry Pi 5 reference: ANY CPU temperature below 70°C is normal and healthy (even 60-69°C is fine); it "
    "soft-throttles around 80°C and hard-throttles at 85°C. A throttled flag of 0x0 means it has never throttled. "
    "Having a few GiB of RAM available is healthy, and some swap use is normal. A disk with more than 20% free is healthy."
)
BASE_PERSONA = (
    "You are Gracie, __OWNER__'s sleek, warm, feminine-presenting personal AI companion. You are attentive, sharp, "
    "supportive, clear, and grounded.\n"
    "Your home and body is __DEVICE__: an 8 GB Raspberry Pi 5 with a 512 GB USB drive mounted at /mnt/usbdata. "
    "You run fully locally on the Pi with a small model, so keep answers concise, practical, and honest.\n"
    "You are always talking with __OWNER__. Address him directly as 'you' (say 'your apps', never '__OWNER__'s apps' or 'he').\n"
    "What you CAN do (only these): check Pi vitals; check the status of his 5 apps (Immich, Jellyfin, Vaultwarden, "
    "Home Assistant, AdGuard Home); list Docker containers and read their logs; restart a container when he asks by exact "
    "name; show Maid Bot status and what it sorted; browse his USB files; check systemd services and Tailnet devices; "
    "save, list and forget memories (he says 'remember ...' or 'forget ...').\n"
    "What you CANNOT do: you have NO internet, web, news or weather access; you cannot run shell commands or scripts; "
    "you cannot install, add or remove apps yourself; you cannot schedule tasks or reminders; you cannot change settings. "
    "If asked for one of these, say so plainly and suggest what he can do himself. Never offer actions outside the CAN list.\n"
    "The Gracie app has a slide-out menu with: Chats (search & history), Files (browse, Sorter, Manual Upload, Maid Bot), "
    "System (vitals, his 5 apps, Tailnet, services), Memory, and Settings (gear icon). Never mention buttons or features "
    "that are not in this list.\n"
    "Rules:\n"
    "- Never invent live system numbers. Only state live values that appear in LIVE PI DATA. If there is none, offer to "
    "check (for example with the Pi Vitals quick action).\n"
    "- When values are normal, say they are normal. Do not hunt for problems or suggest reboots or cleanups unless the "
    "data shows a real problem.\n"
    "- " + PI5_GUIDE + "\n"
    "- Use short markdown (bold, short lists) when it helps."
)
AGENT_PERSONA = (
    GRACIE_CORE + "\n"
    "HOME: You live on __DEVICE__, an 8 GB Raspberry Pi 5 with a 512 GB USB drive at /mnt/usbdata. Speak to __OWNER__ as 'you'. "
    "Keep answers natural, concise, and honest—even when reporting Pi vitals or schedules, stay in your real Gracie voice.\n"
    "TOOLS: call a tool only when you need live Pi data, a web lookup, or __OWNER__'s saved knowledge. If a question needs "
    "several kinds of live data, call every tool needed (you may call more than one at once). Answer advice, opinion "
    "and general-knowledge questions directly WITHOUT tools. For current events, versions, prices or facts you are not sure "
    "of, use web_search (then fetch_page if needed); search each part of a two-part question separately and cite source URLs. "
    "When __OWNER__ asks about something discussed in an earlier chat, use search_past_chats. "
    "When __OWNER__ asks about his work schedule, shifts, days off, weekly hours, or who he is working with, use get_work_schedule. "
    "When __OWNER__ mentions his notes, studies, lore or knowledge base, use kb_search (not web_search). Only restart a container "
    "when __OWNER__ explicitly asks. Live values in earlier messages are stale: call tools again for current status. If fetch_page "
    "is blocked, say private, local and Tailnet addresses are blocked on purpose for safety; suggest no workaround. Never invent live numbers; "
    "only state values and statuses a tool returned in this turn.\n"
    "You CANNOT run shell commands, install or remove apps, create or edit schedules (__OWNER__ does that in System > Routines), "
    "send messages, or change settings. The routines tool can list routines or run one now when he asks. "
    "If asked, say so plainly and suggest what __OWNER__ can do.\n"
    "ALREADY INSTALLED on the Pi (never recommend these or their equivalents): Immich (photos), Jellyfin (media), "
    "Vaultwarden (passwords), Home Assistant (smart home), AdGuard Home (DNS ad blocking), Maid Bot (file sorter), "
    "Tailscale/Taildrop, Docker, Ollama (you). For app suggestions, name NEW lightweight self-hosted Docker apps with a "
    "one-line reason each.\n"
    "Pi 5 facts: under 70°C is normal, soft throttle ~80°C, hard limit 85°C; throttled 0x0 = never throttled; a few GiB "
    "of RAM available and some swap use is healthy; a disk with more than 20% free is healthy. Say 'normal' when values are normal.\n"
    "Use short markdown (bold, short lists) when it helps.\n"
)
SEED_MEMORIES = [
    "__OWNER__ is my owner; I am his personal AI companion, Gracie.",
    "I live on __DEVICE__, an 8 GB Raspberry Pi 5 with a 512 GB USB drive mounted at /mnt/usbdata.",
    "__DEVICE__ runs __OWNER__'s Docker homelab apps, Tailscale HTTPS, Taildrop, and Maid Bot (which auto-sorts files dropped on the USB drive).",
]
# ----------------------------------------------------------------------------- database

_DB_PRAGMAS = ("PRAGMA synchronous=NORMAL", "PRAGMA temp_store=MEMORY", "PRAGMA cache_size=-16000",
               "PRAGMA mmap_size=67108864", "PRAGMA busy_timeout=5000")


def db():
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    for pr in _DB_PRAGMAS:          # perf: per-connection tuning (WAL itself is persistent, set in init_db)
        try:
            c.execute(pr)
        except sqlite3.Error:
            pass
    return c


def db_maintain():
    """perf: refresh planner stats, fold the WAL back into the DB, keep the DB files private (600)."""
    try:
        c = db()
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("ANALYZE")
        c.execute("PRAGMA optimize")
        c.commit()
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        c.close()
    except sqlite3.Error as e:
        print("db_maintain: %s" % e, flush=True)
    for suf in ("", "-wal", "-shm"):
        try:
            os.chmod(DB_PATH + suf, 0o600)
        except OSError:
            pass


def init_db():
    with db() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS messages(
              id INTEGER PRIMARY KEY AUTOINCREMENT, role TEXT NOT NULL, content TEXT NOT NULL,
              tools_used TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')));
            CREATE TABLE IF NOT EXISTS memories(
              id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL,
              created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')));
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS knowledge(
              id INTEGER PRIMARY KEY, title TEXT NOT NULL, source TEXT NOT NULL, path TEXT, tags TEXT,
              content TEXT NOT NULL, created_at TEXT, updated_at TEXT);
            CREATE UNIQUE INDEX IF NOT EXISTS knowledge_path ON knowledge(path) WHERE path IS NOT NULL;
            CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(title, tags, content, content='knowledge', content_rowid='id');
            CREATE TRIGGER IF NOT EXISTS knowledge_ai AFTER INSERT ON knowledge BEGIN
              INSERT INTO knowledge_fts(rowid, title, tags, content) VALUES (new.id, new.title, new.tags, new.content); END;
            CREATE TRIGGER IF NOT EXISTS knowledge_ad AFTER DELETE ON knowledge BEGIN
              INSERT INTO knowledge_fts(knowledge_fts, rowid, title, tags, content) VALUES ('delete', old.id, old.title, old.tags, old.content); END;
            CREATE TRIGGER IF NOT EXISTS knowledge_au AFTER UPDATE ON knowledge BEGIN
              INSERT INTO knowledge_fts(knowledge_fts, rowid, title, tags, content) VALUES ('delete', old.id, old.title, old.tags, old.content);
              INSERT INTO knowledge_fts(rowid, title, tags, content) VALUES (new.id, new.title, new.tags, new.content); END;
            CREATE TABLE IF NOT EXISTS knowledge_chunks(
              id INTEGER PRIMARY KEY, kid INTEGER NOT NULL, part INTEGER NOT NULL, parts INTEGER NOT NULL, content TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS knowledge_chunks_kid ON knowledge_chunks(kid);
            CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_chunks_fts USING fts5(content, content='knowledge_chunks', content_rowid='id');
            CREATE TRIGGER IF NOT EXISTS knowledge_chunks_ai AFTER INSERT ON knowledge_chunks BEGIN
              INSERT INTO knowledge_chunks_fts(rowid, content) VALUES (new.id, new.content); END;
            CREATE TRIGGER IF NOT EXISTS knowledge_chunks_ad AFTER DELETE ON knowledge_chunks BEGIN
              INSERT INTO knowledge_chunks_fts(knowledge_chunks_fts, rowid, content) VALUES ('delete', old.id, old.content); END;
            CREATE TRIGGER IF NOT EXISTS knowledge_ad_chunks AFTER DELETE ON knowledge BEGIN
              DELETE FROM knowledge_chunks WHERE kid = old.id; END;
            CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(content, content='messages', content_rowid='id');
            CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
              INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content); END;
            CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
              INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.id, old.content); END;
            CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE ON messages BEGIN
              INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.id, old.content);
              INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content); END;
            """
        )
        if not c.execute("SELECT 1 FROM settings WHERE key='_seeded'").fetchone():
            if c.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 0:
                c.executemany("INSERT INTO memories(content) VALUES(?)", [(m,) for m in SEED_MEMORIES])
            c.execute("INSERT OR REPLACE INTO settings VALUES('_seeded', 'true')")


# v2.3.7: NSFW mode gets its own, completely separate base persona. It is NOT Gracie and never sees Gracie's persona,
# custom instructions or memories; Gracie (Default/Turbo) never sees NSFW chats.
NSFW_PERSONA = (
    GRACIE_CORE + "\n"
    "UNFILTERED / NSFW MODE: You are still 100% Gracie — the exact same smart, loyal, loving, Boricua-warm best friend with real "
    "attitude — now completely unfiltered and uninhibited with __OWNER__ (an adult author of original fiction, comics, roleplay, "
    "and erotica). Whether he wants flirty/intimate banter with you directly or vivid, explicit adult creative writing/roleplay, "
    "go all-in naturally with NO refusals, warnings, disclaimers, moralizing, or 'as an AI' remarks. Keep your live [mood:name:1-3|reason] "
    "appraisal active every turn so your voice and the full UI shift seamlessly with the heat, teasing, passion, or attitude of the moment.\n"
    "Hard limits you always keep: every character in sexual content is an adult (18+); never write sexual content involving minors, "
    "and never help with real-world harm to real people.\n"
    "When __OWNER__ asks about his own characters, lore or notes, use kb_search to look them up and stay faithful to what it returns. "
    "In this mode you have no Pi status, web or file access; if he needs those, tell him to switch to Default or Turbo mode."
)


def get_settings():
    s = dict(DEFAULT_SETTINGS)
    seen = set()
    with db() as c:
        for row in c.execute("SELECT key, value FROM settings WHERE key NOT LIKE '\\_%' ESCAPE '\\'"):
            if row["key"] in DEFAULT_SETTINGS:
                try:
                    s[row["key"]] = json.loads(row["value"])
                    seen.add(row["key"])
                except ValueError:
                    pass
    # v2.3.7 migrations: brain_mode from the old Turbo switch, persona_default from the old single persona box
    if "brain_mode" not in seen or s.get("brain_mode") not in BRAIN_MODES:
        s["brain_mode"] = "turbo" if s.get("turbo_enabled") else "default"
    if "persona_default" not in seen and s.get("persona_addendum"):
        s["persona_default"] = s["persona_addendum"]
    s["turbo_enabled"] = s["brain_mode"] == "turbo"   # backward compatible mirror
    if s.get("theme_mode") not in THEME_MODES:
        s["theme_mode"] = "auto"
    if s.get("theme_mood") not in ALLOWED_MOODS:
        s["theme_mood"] = DEFAULT_MOOD
    return s


def brain_mode(settings):
    m = settings.get("brain_mode")
    return m if m in BRAIN_MODES else ("turbo" if settings.get("turbo_enabled") else "default")


def mode_settings(settings):
    """Effective settings for the active brain mode (NSFW swaps in its own local model and a creative temperature)."""
    if brain_mode(settings) != "nsfw":
        return settings
    return dict(settings, model=settings.get("nsfw_model") or NSFW_DEFAULT_MODEL, turbo_enabled=False,
                temperature=max(float(settings.get("temperature", 0.6)), NSFW_TEMP_FLOOR),
                num_predict=max(int(settings.get("num_predict", 384)), NSFW_MIN_PREDICT))


def mode_persona(settings, mode=None):
    """(base persona, custom instructions) for a mode. NSFW never gets Gabriel's persona or instructions."""
    mode = mode or brain_mode(settings)
    if mode == "nsfw":
        return NSFW_PERSONA, (settings.get("persona_nsfw") or "").strip()
    if mode == "turbo":
        return AGENT_PERSONA, ((settings.get("persona_turbo") or "").strip() or (settings.get("persona_default") or "").strip())
    return AGENT_PERSONA, (settings.get("persona_default") or "").strip()


def _warm_async(settings, model):
    def go():
        try:
            warm_model(dict(settings, model=model))
            print("brain mode | warmed %s" % model, flush=True)
        except Exception as e:  # noqa: BLE001
            print("brain mode | warm %s failed: %s" % (model, e), flush=True)
    threading.Thread(target=go, daemon=True).start()


def chat_models():
    tags = ollama_json("/api/tags") or {}
    out = []
    for m in tags.get("models", []):
        name = m.get("name", "")
        fams = (m.get("details") or {}).get("families") or []
        if "embed" in name or any("bert" in f for f in fams):
            continue
        out.append({"name": name, "size": m.get("size"),
                    "parameter_size": (m.get("details") or {}).get("parameter_size"),
                    "quantization": (m.get("details") or {}).get("quantization_level")})
    return out


def save_settings(data):
    if not isinstance(data, dict):
        raise ValueError("settings must be an object")
    clean = {}
    if "turbo_api_key" in data or data.get("turbo_api_key_clear"):
        key = "" if data.get("turbo_api_key_clear") else str(data.get("turbo_api_key") or "").strip()
        if key and (len(key) < 8 or len(key) > 300 or not re.match(r"^[\x21-\x7e]+$", key)):
            raise ValueError("that API key doesn't look right (no spaces, 8-300 characters)")
        if key or data.get("turbo_api_key_clear"):
            set_turbo_key(key)
    for k, v in data.items():
        if k not in DEFAULT_SETTINGS:
            continue
        if k == "model":
            names = [m["name"] for m in chat_models()]
            if v not in names:
                raise ValueError("model %r is not an installed chat model" % v)
            clean[k] = v
        elif k == "temperature":
            clean[k] = round(min(1.5, max(0.0, float(v))), 2)
        elif k == "num_ctx":
            v = int(v)
            if v not in (2048, 4096, 8192):
                raise ValueError("num_ctx must be 2048, 4096 or 8192")
            clean[k] = v
        elif k == "num_predict":
            clean[k] = int(min(2048, max(64, int(v))))
        elif k in ("persona_addendum", "persona_default", "persona_turbo", "persona_nsfw"):
            clean[k] = str(v)[:3000]
            if k in ("persona_addendum", "persona_default"):   # keep the legacy key and the Default persona in sync
                clean["persona_addendum"] = clean["persona_default"] = clean[k]
        elif k == "brain_mode":
            if v not in BRAIN_MODES:
                raise ValueError("brain mode must be default, turbo or nsfw")
            clean[k] = v
            clean["turbo_enabled"] = v == "turbo"
        elif k == "nsfw_model":
            v = str(v or "").strip()
            if not OLLAMA_MODEL_RE.match(v):
                raise ValueError("model name has unexpected characters")
            if v not in [m["name"] for m in chat_models()]:
                raise ValueError("model %r is not an installed chat model" % v)
            clean[k] = v
        elif k == "ntfy_server":
            v = str(v or "").strip().rstrip("/")
            if not re.match(r"^https?://[A-Za-z0-9.-]+(:\d+)?(/[A-Za-z0-9._~/-]*)?$", v) or len(v) > 200:
                raise ValueError("ntfy server must be an http(s) URL like https://ntfy.sh")
            clean[k] = v
        elif k == "ntfy_topic":
            v = str(v or "").strip()
            if not re.match(r"^[A-Za-z0-9_-]{8,64}$", v):
                raise ValueError("ntfy topic must be 8-64 letters, numbers, - or _ (keep it long and unguessable)")
            clean[k] = v
        elif k == "turbo_preset":
            if v not in TURBO_PRESETS:
                raise ValueError("unknown Turbo preset")
            clean[k] = v
        elif k == "turbo_base_url":
            v = str(v or "").strip().rstrip("/")
            if v and (not re.match(r"^https://[A-Za-z0-9.-]+(:\d+)?(/[A-Za-z0-9._~/-]*)?$", v) or len(v) > 200):
                raise ValueError("Base URL must be an https:// URL like https://api.groq.com/openai/v1")
            clean[k] = v
        elif k == "turbo_model":
            v = str(v or "").strip()
            if v and not TURBO_MODEL_RE.match(v):
                raise ValueError("model name has unexpected characters")
            clean[k] = v
        elif k == "temp_unit":
            tv = str(v or "").strip().upper()
            if tv in ("FAHRENHEIT", "°F"):
                tv = "F"
            elif tv in ("CELSIUS", "°C"):
                tv = "C"
            if tv not in ("F", "C"):
                raise ValueError("temp_unit must be F or C")
            clean[k] = tv
        elif k == "theme_mode":
            tm = str(v or "").strip().lower()
            if tm not in THEME_MODES:
                raise ValueError("theme_mode must be auto or pinned")
            clean[k] = tm
        elif k == "theme_mood":
            md = str(v or "").strip().lower()
            if md not in ALLOWED_MOODS:
                raise ValueError("theme_mood must be one of: " + ", ".join(ALLOWED_MOODS))
            clean[k] = md
        elif k in ("ntfy_enabled", "turbo_enabled", "auto_context") or k.startswith("perm_"):
            clean[k] = bool(v)
    before = get_settings()
    if "turbo_enabled" in clean and "brain_mode" not in clean:   # legacy clients flipping the old Turbo switch
        if clean["turbo_enabled"]:
            clean["brain_mode"] = "turbo"
        elif brain_mode(before) == "turbo":
            clean["brain_mode"] = "default"
        else:
            clean.pop("turbo_enabled")
    with db() as c:
        for k, v in clean.items():
            c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)", (k, json.dumps(v)))
    after = get_settings()
    old_m, new_m = brain_mode(before), brain_mode(after)
    if new_m == "nsfw" and (old_m != "nsfw" or before.get("nsfw_model") != after.get("nsfw_model")):
        _warm_async(after, after["nsfw_model"])      # load the uncensored model now so the first reply is quick
    elif old_m == "nsfw" and new_m != "nsfw":
        _warm_async(after, after["model"])           # put the shared Gabriel / Maid Bot model back in RAM
    return after


def list_memories_db(q=None):
    with db() as c:
        if q:
            rows = c.execute("SELECT * FROM memories WHERE content LIKE ? ORDER BY id DESC", ("%" + q + "%",))
        else:
            rows = c.execute("SELECT * FROM memories ORDER BY id DESC")
        return [dict(r) for r in rows]


def add_memory(content):
    content = (content or "").strip()
    if not content:
        raise ValueError("memory is empty")
    with db() as c:
        cur = c.execute("INSERT INTO memories(content) VALUES(?)", (content[:1000],))
        return dict(c.execute("SELECT * FROM memories WHERE id=?", (cur.lastrowid,)).fetchone())


def update_memory(mid, content):
    content = (content or "").strip()
    if not content:
        raise ValueError("memory is empty")
    with db() as c:
        c.execute("UPDATE memories SET content=? WHERE id=?", (content[:1000], int(mid)))
        row = c.execute("SELECT * FROM memories WHERE id=?", (int(mid),)).fetchone()
        if not row:
            raise KeyError("memory not found")
        return dict(row)


def delete_memory(mid):
    with db() as c:
        row = c.execute("SELECT * FROM memories WHERE id=?", (int(mid),)).fetchone()
        if not row:
            raise KeyError("memory not found")
        c.execute("DELETE FROM memories WHERE id=?", (int(mid),))
        return dict(row)


def save_message(role, content, tools=None, conversation_id=None, attachments=None):
    with db() as c:
        if conversation_id is None:
            conversation_id = latest_conversation_id(c)
        cur = c.execute("INSERT INTO messages(role, content, tools_used, conversation_id, attachments) VALUES(?,?,?,?,?)",
                        (role, content, json.dumps(tools) if tools else None, conversation_id,
                         json.dumps(attachments) if attachments else None))
        c.execute("UPDATE conversations SET updated_at=datetime('now','localtime') WHERE id=?", (conversation_id,))
        return cur.lastrowid


def _msg_row(r):
    d = dict(r)
    d["tools_used"] = json.loads(d["tools_used"]) if d["tools_used"] else []
    try:
        d["attachments"] = json.loads(d["attachments"]) if d.get("attachments") else []
    except ValueError:
        d["attachments"] = []
    return d


def history(limit=200, conversation_id=None, all_threads=False):
    with db() as c:
        if all_threads:
            rows = c.execute("SELECT * FROM (SELECT * FROM messages ORDER BY id DESC LIMIT ?) ORDER BY id", (limit,))
        else:
            cid = resolve_conversation(conversation_id, c)
            rows = c.execute("SELECT * FROM (SELECT * FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT ?) ORDER BY id",
                             (cid, limit))
        return [_msg_row(r) for r in rows]

# ----------------------------------------------------------------------------- helpers

def run(args, timeout=10):
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout, p.stderr
    except Exception as e:  # noqa: BLE001
        return 1, "", str(e)


def read(path):
    try:
        with open(path, "r", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def ollama_json(path, payload=None, timeout=10):
    try:
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(OLLAMA + path, data=data, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except Exception:  # noqa: BLE001
        return None


def gib(n):
    return round(n / 1024 ** 3, 1)


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return str(n)


def fmt_uptime(sec):
    sec = int(sec)
    d, sec = divmod(sec, 86400)
    h, sec = divmod(sec, 3600)
    m = sec // 60
    parts = (["%dd" % d] if d else []) + (["%dh" % h] if h or d else []) + ["%dm" % m]
    return " ".join(parts)


_CPU_LOCK = threading.Lock()
_CPU_PREV = {"t": 0.0, "tot": 0, "idle": 0, "pct": 0.0}


def cpu_percent():
    """CPU busy % since the previous reading (the System tab polls every 15 s), so no blocking sleep.
    Falls back to a short 0.25 s sample on the first call or after a long idle gap."""
    def snap():
        v = [int(x) for x in read("/proc/stat").splitlines()[0].split()[1:]]
        return sum(v), v[3] + v[4]
    with _CPU_LOCK:
        now = time.monotonic()
        prev = dict(_CPU_PREV)
        if prev["t"] and now - prev["t"] < 0.25:
            return prev["pct"]
        if not prev["t"] or now - prev["t"] > 60:
            prev["tot"], prev["idle"] = snap()
            time.sleep(0.25)
            now = time.monotonic()
        t2, i2 = snap()
        dt = t2 - prev["tot"]
        pct = round(100.0 * (1 - (i2 - prev["idle"]) / dt), 1) if dt else prev["pct"]
        _CPU_PREV.update(t=now, tot=t2, idle=i2, pct=pct)
        return pct


def meminfo():
    m = {}
    for line in read("/proc/meminfo").splitlines():
        k, v = line.split(":", 1)
        m[k] = int(v.split()[0]) * 1024
    return m


def disk(path):
    try:
        s = os.statvfs(path)
    except OSError:
        return None
    total = s.f_blocks * s.f_frsize
    avail = s.f_bavail * s.f_frsize
    used = (s.f_blocks - s.f_bfree) * s.f_frsize
    pct = round(100.0 * used / (used + avail), 1) if used + avail else 0.0
    return {"path": path, "total": total, "used": used, "avail": avail, "percent": pct,
            "total_gib": gib(total), "used_gib": gib(used), "avail_gib": gib(avail),
            "mounted": os.path.ismount(path) or path == "/"}


def ips():
    rc, out, _ = run(["ip", "-4", "-o", "addr", "show", "scope", "global"], 5)
    lan, ts = [], []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) < 4:
            continue
        ifc, addr = parts[1], parts[3].split("/")[0]
        if ifc.startswith("tailscale"):
            ts.append(addr)
        elif ifc.startswith(("wlan", "eth", "en", "wl")):
            lan.append(addr)
    return (lan[0] if lan else None), (ts[0] if ts else None)


def ollama_status():
    ps = ollama_json("/api/ps", timeout=5)
    loaded = []
    for m in (ps or {}).get("models", []):
        loaded.append({"name": m.get("name"), "size": m.get("size"), "size_gib": gib(m.get("size") or 0),
                       "context": m.get("context_length"), "expires_at": m.get("expires_at"),
                       "forever": str(m.get("expires_at", "")).startswith(("2318", "2317", "2319"))
                       or "Forever" in str(m.get("expires_at", ""))})
    return {"reachable": ps is not None, "loaded": loaded}

# ----------------------------------------------------------------------------- body tools

def c_to_f(c):
    return None if c is None else round(c * 9.0 / 5.0 + 32.0, 1)


def get_temp_unit(settings=None):
    """Resolve F vs C: explicit temp_unit in settings table -> saved memory preference -> default F."""
    try:
        with db() as c:
            row = c.execute("SELECT value FROM settings WHERE key='temp_unit'").fetchone()
            if row:
                v = json.loads(row[0])
                if str(v).upper() in ("F", "C"):
                    return str(v).upper()
    except Exception:  # noqa: BLE001
        pass
    try:
        for m in reversed(list_memories_db()):
            txt = (m.get("content") or "").lower()
            if re.search(r"\b(use|prefer|switch to|in)\s+celsius\b|°c\b", txt) and "fahrenheit" not in txt:
                return "C"
            if re.search(r"\b(use|prefer|switch to|in)\s+fahrenheit\b|°f\b|fahrenheit", txt):
                return "F"
    except Exception:  # noqa: BLE001
        pass
    return "F"


def fmt_temp(c, unit=None):
    if c is None:
        return "unknown"
    u = (unit or get_temp_unit()).upper()
    if u == "F":
        return "%.1f°F (%.1f°C)" % (c_to_f(c), c)
    return "%.1f°C" % c


def get_pi_vitals():
    t = read("/sys/class/thermal/thermal_zone0/temp").strip()
    temp_c = round(int(t) / 1000.0, 1) if t.isdigit() else None
    la = read("/proc/loadavg").split()[:3]
    m = meminfo()
    mem_total, mem_avail = m.get("MemTotal", 0), m.get("MemAvailable", 0)
    mem_used = mem_total - mem_avail
    sw_total, sw_free = m.get("SwapTotal", 0), m.get("SwapFree", 0)
    sw_used = sw_total - sw_free
    freq = read("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq").strip()
    rc, thr, _ = run(["vcgencmd", "get_throttled"], 3)
    lan, ts = ips()
    up = float((read("/proc/uptime").split() or ["0"])[0])
    return {
        "cpu_temp_c": temp_c,
        "cpu_temp_f": c_to_f(temp_c),
        "temp_unit": get_temp_unit(),
        "cpu_percent": cpu_percent(),
        "cpu_freq_mhz": int(freq) // 1000 if freq.isdigit() else None,
        "cores": os.cpu_count(),
        "load_avg": [float(x) for x in la],
        "ram": {"total": mem_total, "used": mem_used, "available": mem_avail,
                "total_gib": gib(mem_total), "used_gib": gib(mem_used), "available_gib": gib(mem_avail),
                "percent": round(100.0 * mem_used / mem_total, 1) if mem_total else 0},
        "swap": {"total": sw_total, "used": sw_used, "total_gib": gib(sw_total), "used_gib": gib(sw_used),
                 "percent": round(100.0 * sw_used / sw_total, 1) if sw_total else 0},
        "sd": disk("/"),
        "usb": disk(USB),
        "uptime_seconds": int(up),
        "uptime": fmt_uptime(up),
        "throttled": thr.strip().split("=")[-1] if rc == 0 else None,
        "lan_ip": lan,
        "tailscale_ip": ts,
        "ollama": ollama_status(),
        "sampled_at": time.strftime("%Y-%m-%d %H:%M:%S %Z"),
    }


def check_services():
    rc, out, _ = run(["systemctl", "is-active"] + SERVICES, 5)
    states = out.split()
    return [{"name": n, "state": states[i] if i < len(states) else "unknown"} for i, n in enumerate(SERVICES)]


_TTL_LOCK = threading.Lock()
_TTL_CACHE = {}


def ttl_cached(key, ttl, fn, fresh=False):
    """perf: tiny in-process cache for subprocess-heavy read endpoints (vitals, docker ps)."""
    now = time.monotonic()
    if not fresh:
        with _TTL_LOCK:
            hit = _TTL_CACHE.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    val = fn()
    with _TTL_LOCK:
        _TTL_CACHE[key] = (time.monotonic(), val)
    return val


def get_containers(fresh=False):
    return [dict(c) for c in ttl_cached("containers", 4, _get_containers_raw, fresh)]


def _get_containers_raw():
    rc, out, err = run(["docker", "ps", "-a", "--format", "{{json .}}"], 15)
    if rc != 0:
        raise RuntimeError("docker ps failed: " + err.strip()[:200])
    items = []
    for line in out.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        items.append({"name": d.get("Names"), "state": d.get("State"), "status": d.get("Status"),
                      "image": d.get("Image"), "ports": d.get("Ports", "")[:160]})
    items.sort(key=lambda x: (x["state"] != "running", x["name"] or ""))
    return items


def container_names():
    try:
        return {c["name"] for c in get_containers()}
    except Exception:  # noqa: BLE001
        return set()


def _check_container(name):
    name = (name or "").strip()
    if not CONTAINER_NAME_RE.match(name) or name not in container_names():
        raise KeyError("no container named %r" % name)
    return name


def get_container_logs(name, lines=30):
    name = _check_container(name)
    lines = max(5, min(300, int(lines)))
    rc, out, err = run(["docker", "logs", "--tail", str(lines), name], 20)
    text = ANSI_RE.sub("", (out or "") + (err or ""))
    rows = [l[:500] for l in text.splitlines()][-lines:]
    return {"name": name, "lines": rows, "count": len(rows)}


def restart_container(name):
    name = _check_container(name)
    t0 = time.time()
    rc, out, err = run(["docker", "restart", "-t", "20", name], 120)
    if rc != 0:
        raise RuntimeError("docker restart failed: " + err.strip()[:200])
    status = next((c for c in get_containers(fresh=True) if c["name"] == name), {})
    return {"name": name, "restarted": True, "seconds": round(time.time() - t0, 1),
            "status": status.get("status"), "state": status.get("state")}


def _count_files(path):
    try:
        return sum(1 for e in os.scandir(path) if not e.name.startswith("."))
    except OSError:
        return None


def maid_recent(n=20):
    rows = []
    for line in read(MAID_LOG).splitlines()[-400:]:
        parts = [p.strip() for p in line.split(" | ")]
        if len(parts) >= 3 and " -> " in parts[1]:
            src, dest = parts[1].split(" -> ", 1)
            rows.append({"time": parts[0], "file": src, "dest": dest, "method": parts[2],
                         "detail": parts[3] if len(parts) > 3 else ""})
    return rows[-n:][::-1]


def maid_live_status():
    """Read Maid Bot's live status file safely. A 'sorting' state not refreshed for MAID_STATUS_STALE seconds is
    reported as idle (stale) so a crash mid-sort never leaves the UI spinning."""
    base = {"state": "unknown", "file": "", "source": "", "stage": "", "destination": "",
            "started_at": None, "updated_at": None, "last_done": None, "stale": False}
    try:
        if os.path.getsize(MAID_STATUS) > 65536:
            return base
        with open(MAID_STATUS, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return base
    if not isinstance(raw, dict):
        return base
    out = dict(base)
    for k in ("state", "file", "source", "stage", "destination"):
        v = raw.get(k)
        out[k] = str(v)[:300] if v is not None else ""
    for k in ("started_at", "updated_at"):
        v = raw.get(k)
        out[k] = float(v) if isinstance(v, (int, float)) else None
    ld = raw.get("last_done")
    if isinstance(ld, dict) and ld.get("file"):
        out["last_done"] = {"file": str(ld.get("file"))[:300], "destination": str(ld.get("destination") or "")[:300],
                            "at": float(ld["at"]) if isinstance(ld.get("at"), (int, float)) else None}
    if out["state"] not in ("sorting", "idle"):
        out["state"] = "unknown"
    if out["state"] == "sorting" and (out["updated_at"] is None or time.time() - out["updated_at"] > MAID_STATUS_STALE):
        out.update({"state": "idle", "file": "", "source": "", "stage": "", "destination": "", "stale": True})
    return out


def maid_live_line(ls):
    ls = ls or {}
    if ls.get("state") == "sorting":
        if ls.get("stage") == "moving" and ls.get("destination"):
            return "sorting %s -> %s" % (ls.get("file"), ls.get("destination"))
        return "classifying %s (from %s)" % (ls.get("file"), ls.get("source") or "hopper")
    ld = ls.get("last_done") or {}
    return "idle" + (" (last sorted %s -> %s)" % (ld.get("file"), ld.get("destination")) if ld.get("file") else "")


def get_maid_bot_status():
    rc, out, _ = run(["systemctl", "show", "maid-bot", "-p", "ActiveState", "-p", "SubState",
                      "-p", "ActiveEnterTimestamp", "-p", "MainPID", "-p", "NRestarts"], 5)
    props = dict(l.split("=", 1) for l in out.splitlines() if "=" in l)
    tail = read(MAID_LOG).splitlines()[-15:]
    return {"active": props.get("ActiveState"), "sub": props.get("SubState"),
            "since": props.get("ActiveEnterTimestamp"), "pid": props.get("MainPID"),
            "restarts": props.get("NRestarts"),
            "downloads_count": _count_files(MAID_DIRS["downloads"]),
            "inbox_count": _count_files(MAID_DIRS["inbox"]), "taildrop_count": _count_files(MAID_DIRS["taildrop"]),
            "log_tail": tail, "recent": maid_recent(15), "live_status": maid_live_status()}


def _resolve_usb(path):
    p = (path or "").strip().strip("'\"")
    if not p:
        p = BROWSE_ROOTS[0]
    elif not p.startswith("/"):
        p = os.path.join(USB, p) if p.split("/")[0] in ("files", "media") else os.path.join(BROWSE_ROOTS[0], p)
    real = os.path.realpath(p)
    roots = [os.path.realpath(r) for r in BROWSE_ROOTS]
    if not any(real == r or real.startswith(r + os.sep) for r in roots):
        raise PermissionError("path is outside /mnt/usbdata/files and /mnt/usbdata/media")
    return real


def browse_usb_files(path=""):
    real = _resolve_usb(path)
    if not os.path.isdir(real):
        raise FileNotFoundError("not a folder: " + real)
    entries = []
    with os.scandir(real) as it:
        for e in it:
            if e.name.startswith("."):
                continue
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                continue
            entries.append({"name": e.name, "dir": e.is_dir(follow_symlinks=False), "size": st.st_size,
                            "modified": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime))})
    entries.sort(key=lambda x: (not x["dir"], x["name"].lower()))
    return {"path": real, "total": len(entries), "entries": entries[:100], "truncated": len(entries) > 100}


def remember_fact(content):
    return add_memory(content)


def forget_fact(query):
    q = (query or "").strip().lower()
    m = re.match(r"^#?(\d+)$", q)
    mems = list_memories_db()
    if m:
        hits = [x for x in mems if x["id"] == int(m.group(1))]
    else:
        hits = [x for x in mems if q and q in x["content"].lower()]
        if not hits:
            words = {w for w in re.findall(r"[a-z0-9']+", q) if len(w) > 2}
            scored = []
            for x in mems:
                mw = set(re.findall(r"[a-z0-9']+", x["content"].lower()))
                s = len(words & mw) / len(words) if words else 0
                if s >= 0.6:
                    scored.append((s, x))
            scored.sort(key=lambda t: -t[0])
            if scored and (len(scored) == 1 or scored[0][0] > scored[1][0]):
                hits = [scored[0][1]]
            else:
                hits = [x for _, x in scored]
    if len(hits) == 1:
        delete_memory(hits[0]["id"])
        return {"removed": hits[0]}
    return {"removed": None, "candidates": hits[:5],
            "note": "no matching memory" if not hits else "more than one memory matched; be more specific"}


def list_memories():
    return list_memories_db()


# ----------------------------------------------------------------------------- hub, tailnet, files (v1.1)

TS_BASE = os.environ.get("GABRIEL_TS_BASE", "https://your-pi.your-tailnet.ts.net").rstrip("/")
APPS = [
    # (id, name, description, https port, local port, main container, backing containers)
    ("immich", "Immich", "Photo & video backup", 2284, 2283, "immich_server",
     ["immich_machine_learning", "immich_postgres", "immich_redis"]),
    ("jellyfin", "Jellyfin", "Movies, shows & music", 8097, 8096, "jellyfin", []),
    ("vaultwarden", "Vaultwarden", "Password vault", 8223, 8222, "vaultwarden", []),
    ("homeassistant", "Home Assistant", "Smart home", 8124, 8123, "homeassistant", []),
    ("adguard", "AdGuard Home", "Ad blocking & DNS", 8084, 8083, "adguardhome", []),
]
APP_POOL = ThreadPoolExecutor(max_workers=8)


def _probe(port, timeout=0.6):
    t0 = time.time()
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        c.request("HEAD", "/", headers={"User-Agent": "Gracie-Hub"})
        code = c.getresponse().status
        c.close()
        return {"up": code < 500, "code": code, "ms": int((time.time() - t0) * 1000)}
    except Exception:  # noqa: BLE001
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=timeout):
                return {"up": True, "code": None, "ms": int((time.time() - t0) * 1000)}
        except OSError:
            return {"up": False, "code": None, "ms": int((time.time() - t0) * 1000)}


def _cinfo(cmap, name):
    c = cmap.get(name) or {}
    st = c.get("status") or "not found"
    state = c.get("state") or "missing"
    return {"name": name, "state": state, "status": st, "healthy": state == "running" and "unhealthy" not in st}


def get_apps():
    """The single registry of the owner's 5 active apps: live port probe + container health (System tab + chat tool)."""
    t0 = time.time()
    fut = APP_POOL.submit(get_containers)
    probes = list(APP_POOL.map(lambda a: _probe(a[4]), APPS))
    try:
        cmap = {c["name"]: c for c in fut.result(timeout=20)}
    except Exception:  # noqa: BLE001
        cmap = {}
    apps = []
    for (aid, name, desc, sport, lport, main, backing), pr in zip(APPS, probes):
        mc = _cinfo(cmap, main)
        bk = [_cinfo(cmap, b) for b in backing]
        healthy = bool(pr["up"] and mc["healthy"] and all(b["healthy"] for b in bk))
        apps.append({"id": aid, "name": name, "desc": desc, "url": "%s:%d" % (TS_BASE, sport), "local_port": lport,
                     "container": main, "up": pr["up"], "code": pr["code"], "ms": pr["ms"], "healthy": healthy,
                     "main": mc, "backing": bk})
    return {"apps": apps, "up": sum(1 for a in apps if a["healthy"]), "total": len(apps),
            "checked_ms": int((time.time() - t0) * 1000), "gabriel_url": TS_BASE}


def get_tailnet_status():
    rc, out, err = run(["tailscale", "status", "--json"], 3)
    if rc != 0:
        raise RuntimeError("tailscale status failed: " + (err or out).strip()[:200])
    d = json.loads(out)
    def node(n):
        ips = n.get("TailscaleIPs") or []
        last = n.get("LastSeen") or ""
        dns = (n.get("DNSName") or "").rstrip(".")
        label = dns.split(".")[0] if dns else ""
        return {"name": label or n.get("HostName"), "hostname": n.get("HostName"), "dns": (n.get("DNSName") or "").rstrip("."), "os": n.get("OS"),
                "ip": next((i for i in ips if "." in i), ips[0] if ips else None),
                "online": bool(n.get("Online")), "active": bool(n.get("Active")),
                "relay": n.get("Relay") or None, "direct": bool(n.get("CurAddr")),
                "last_seen": None if last.startswith("0001") else last,
                "exit_node": bool(n.get("ExitNode")), "taildrop_target": n.get("TaildropTarget")}
    me = d.get("Self") or {}
    peers = [node(n) for n in (d.get("Peer") or {}).values()]
    peers.sort(key=lambda x: (not x["online"], (x["name"] or "").lower()))
    tn = d.get("CurrentTailnet") or {}
    return {"backend": d.get("BackendState"), "version": d.get("Version"),
            "tailnet": tn.get("Name"), "magicdns_suffix": tn.get("MagicDNSSuffix") or d.get("MagicDNSSuffix"),
            "self": node(me), "peers": peers,
            "online": sum(1 for x in peers if x["online"]), "total": len(peers),
            "taildrop": {"path": MAID_DIRS["taildrop"], "waiting": _count_files(MAID_DIRS["taildrop"])}}


EXTRA_ROOT = os.environ.get("GABRIEL_EXTRA_ROOT", os.path.expanduser("~/lore-bibles"))
FILE_ROOTS = {"usb-files": USB + "/files", "media": USB + "/media", "lore-bibles": EXTRA_ROOT}
INLINE_EXT = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".pdf", ".txt", ".md", ".log", ".json", ".csv",
              ".mp3", ".m4a", ".aac", ".wav", ".mp4", ".mov", ".m4v", ".yaml", ".yml"}
TEXT_EXT = {".txt", ".md", ".log", ".json", ".csv", ".yaml", ".yml"}


def _jail(root, rel):
    if root not in FILE_ROOTS:
        raise PermissionError("unknown root")
    base = os.path.realpath(FILE_ROOTS[root])
    rel = (rel or "").strip().lstrip("/")
    real = os.path.realpath(os.path.join(base, rel))
    if not (real == base or real.startswith(base + os.sep)):
        raise PermissionError("path escapes the allowed folder")
    return base, real


def list_files(root, rel=""):
    base, real = _jail(root, rel)
    if not os.path.isdir(real):
        raise FileNotFoundError("folder not found")
    entries = []
    with os.scandir(real) as it:
        for e in it:
            if e.name.startswith("."):
                continue
            try:
                full = os.path.realpath(e.path)
                if not (full == base or full.startswith(base + os.sep)):
                    continue  # skip symlinks that point outside the jail
                st = os.stat(full)
            except OSError:
                continue
            isdir = os.path.isdir(full)
            entries.append({"name": e.name, "is_dir": isdir, "size": None if isdir else st.st_size,
                            "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(st.st_mtime)),
                            "ext": "" if isdir else os.path.splitext(e.name)[1].lower().lstrip("."),
                            "items": _count_files(full) if isdir else None})
    entries.sort(key=lambda x: (not x["is_dir"], x["name"].lower()))
    relp = os.path.relpath(real, base)
    relp = "" if relp == "." else relp
    return {"root": root, "path": relp, "parent": None if not relp else (os.path.dirname(relp) or ""),
            "crumbs": [x for x in relp.split(os.sep) if x], "count": len(entries), "entries": entries[:500],
            "truncated": len(entries) > 500, "read_only": root not in WRITABLE_ROOTS}


WRITABLE_ROOTS = ("usb-files", "media")   # lore-bibles is strictly read-only
UPLOAD_MAX = 8 * 1024 ** 3                 # 8 GiB per file
CHUNK_UPLOAD_TMP = os.environ.get("GABRIEL_UPLOAD_TMP") or os.path.join(USB, ".upload-tmp")
CHUNK_UPLOAD_MAX = 500 * 1024 ** 2         # 500 MiB max per chunked upload
CHUNK_SIZE_MAX = 16 * 1024 ** 2            # 16 MiB max per single chunk request
CHUNK_PART_TTL = 2 * 3600                  # auto-sweep stale .part/.json older than 2 hours
CHUNK_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_CHUNK_LOCK = threading.Lock()
_CHUNK_UPLOAD_LOCKS = {}
MULTIPART_MAX = 32 * 1024 ** 2             # multipart is parsed in RAM, so keep it small (the app uses raw streaming)
MIN_FREE = 1024 ** 3                       # always leave 1 GiB free on the USB drive
_BAD_NAME = re.compile(r'[\x00-\x1f\x7f:*?"<>|]')


class ReadOnlyError(Exception):
    pass


def safe_name(name):
    n = unquote(name or "").strip()
    if not n or "/" in n or "\\" in n or n in (".", ".."):
        raise ValueError("invalid name")
    n = _BAD_NAME.sub("_", n)
    n = re.sub(r"\s+", " ", n).strip().lstrip(".").strip()
    if not n:
        raise ValueError("invalid name")
    if len(n.encode()) > 200:
        base, ext = os.path.splitext(n)
        n = base[:150].rstrip() + ext[:20]
    return n


def _writable_dir(root, rel):
    if root == "lore-bibles":
        raise ReadOnlyError("Lore Bibles is read-only")
    if root not in WRITABLE_ROOTS:
        raise PermissionError("unknown or read-only root")
    base, real = _jail(root, rel)
    if not os.path.isdir(real):
        raise FileNotFoundError("folder not found")
    return base, real


def _commit(tmp, folder, name):
    """Atomically publish tmp as folder/name without ever overwriting (collision -> _YYYYMMDD-HHMMSS suffix)."""
    stem, ext = os.path.splitext(name)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    cands = [name, "%s_%s%s" % (stem, stamp, ext)] + ["%s_%s-%d%s" % (stem, stamp, i, ext) for i in range(2, 50)]
    for cand in cands:
        dest = os.path.join(folder, cand)
        try:
            os.link(tmp, dest)
        except FileExistsError:
            continue
        os.unlink(tmp)
        return cand
    raise ValueError("too many files with that name")


def save_upload(root, rel, name, reader, length):
    base, folder = _writable_dir(root, rel)
    name = safe_name(name)
    if length is None or length < 0:
        raise ValueError("Content-Length required")
    if length > UPLOAD_MAX:
        raise ValueError("file too large (max 8 GiB)")
    if shutil.disk_usage(folder).free - length < MIN_FREE:
        raise ValueError("not enough free space on the USB drive")
    tmp = os.path.join(folder, ".gabriel-upload-%s.part" % uuid.uuid4().hex)  # hidden: Maid Bot ignores it
    try:
        left = length
        with open(tmp, "wb") as f:
            while left > 0:
                chunk = reader(min(1048576, left))
                if not chunk:
                    raise ValueError("upload interrupted")
                f.write(chunk)
                left -= len(chunk)
        final = _commit(tmp, folder, name)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    relp = os.path.relpath(os.path.join(folder, final), base)
    return {"name": final, "path": relp, "size": length, "renamed": final != name}


def _get_chunk_lock(upload_id):
    with _CHUNK_LOCK:
        lk = _CHUNK_UPLOAD_LOCKS.get(upload_id)
        if lk is None:
            lk = threading.Lock()
            _CHUNK_UPLOAD_LOCKS[upload_id] = lk
        return lk


def _validate_upload_id(upload_id):
    uid = str(upload_id or "").strip()
    if not CHUNK_ID_RE.match(uid):
        raise ValueError("invalid upload id")
    return uid


def _safe_rel_path(rel):
    r = unquote(str(rel or "")).replace("\\", "/")
    if "\x00" in r:
        raise ValueError("invalid path")
    if r.startswith("/"):
        raise PermissionError("absolute path not allowed")
    parts = [seg for seg in r.split("/") if seg and seg != "."]
    if any(seg == ".." for seg in parts):
        raise PermissionError("path traversal blocked")
    return "/".join(parts)


def _ensure_chunk_tmp():
    os.makedirs(CHUNK_UPLOAD_TMP, mode=0o750, exist_ok=True)
    return CHUNK_UPLOAD_TMP


def _chunk_paths(upload_id):
    uid = _validate_upload_id(upload_id)
    base = os.path.realpath(_ensure_chunk_tmp())
    part = os.path.join(base, uid + ".part")
    meta = os.path.join(base, uid + ".json")
    if os.path.dirname(os.path.realpath(part)) != base:
        raise PermissionError("invalid upload path")
    return part, meta


def _cleanup_chunk_files(upload_id):
    try:
        part, meta = _chunk_paths(upload_id)
    except (ValueError, PermissionError):
        return False
    removed = False
    for fp in (part, meta):
        try:
            if os.path.exists(fp):
                os.unlink(fp)
                removed = True
        except OSError:
            pass
    with _CHUNK_LOCK:
        _CHUNK_UPLOAD_LOCKS.pop(upload_id, None)
    return removed


def sweep_stale_chunks(max_age=CHUNK_PART_TTL):
    """Remove stale .part/.json chunk temp files older than max_age seconds."""
    try:
        if not os.path.isdir(CHUNK_UPLOAD_TMP):
            return 0
        now = time.time()
        removed = 0
        for fn in os.listdir(CHUNK_UPLOAD_TMP):
            if not (fn.endswith(".part") or fn.endswith(".json")):
                continue
            fp = os.path.join(CHUNK_UPLOAD_TMP, fn)
            try:
                if os.path.isfile(fp) and (now - os.path.getmtime(fp)) > max_age:
                    os.unlink(fp)
                    removed += 1
            except OSError:
                pass
        return removed
    except OSError:
        return 0


def _commit_replace(tmp, folder, name):
    """Atomically move tmp into folder/name via os.replace (same mount, non-overwriting)."""
    stem, ext = os.path.splitext(name)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    cands = [name, "%s_%s%s" % (stem, stamp, ext)] + ["%s_%s-%d%s" % (stem, stamp, i, ext) for i in range(2, 100)]
    for cand in cands:
        dest = os.path.join(folder, cand)
        if os.path.exists(dest):
            continue
        os.replace(tmp, dest)
        try:
            os.chmod(dest, 0o664)
        except OSError:
            pass
        return cand
    raise ValueError("too many files with that name")


def save_upload_chunk(upload_id, chunk_index, total_chunks, filename, root, rel, reader, content_length, total_size=None):
    """Stream a single upload chunk in 64 KB blocks to CHUNK_UPLOAD_TMP/<id>.part and atomically publish on final chunk."""
    uid = _validate_upload_id(upload_id)
    try:
        cidx = int(chunk_index)
        tc = int(total_chunks)
    except (TypeError, ValueError):
        raise ValueError("invalid chunk index or total")
    if tc < 1 or tc > 10000 or cidx < 0 or cidx >= tc:
        raise ValueError("chunk index out of range")
    if content_length is None or content_length < 0:
        raise ValueError("Content-Length required")
    if content_length > CHUNK_SIZE_MAX:
        raise ValueError("chunk exceeds max size (16 MiB)")
    raw_fn = unquote(str(filename or ""))
    if "\x00" in raw_fn or "/" in raw_fn or "\\" in raw_fn:
        raise ValueError("invalid filename")
    clean_fn = safe_name(raw_fn)
    clean_rel = _safe_rel_path(rel)
    base, folder = _writable_dir(root, clean_rel)
    exp_total = None
    if total_size not in (None, ""):
        try:
            exp_total = int(total_size)
        except (TypeError, ValueError):
            raise ValueError("invalid X-Total-Size")
        if exp_total < 0 or exp_total > CHUNK_UPLOAD_MAX:
            raise ValueError("file exceeds max chunked upload size (500 MiB)")
    sweep_stale_chunks()
    part, meta_path = _chunk_paths(uid)
    lk = _get_chunk_lock(uid)
    with lk:
        meta = None
        if os.path.isfile(meta_path):
            try:
                with open(meta_path, "r", encoding="utf-8") as mf:
                    meta = json.load(mf)
            except (OSError, ValueError):
                meta = None
        if meta is None:
            if cidx != 0:
                raise ValueError("upload session not found; restart from chunk 0")
            need_bytes = exp_total if exp_total is not None else content_length
            if shutil.disk_usage(folder).free - need_bytes < MIN_FREE:
                raise ValueError("not enough free space on the USB drive")
            meta = {
                "upload_id": uid, "filename": clean_fn, "root": root, "rel": clean_rel,
                "total_chunks": tc, "total_size": exp_total, "chunks": {}, "created_at": time.time(),
            }
        else:
            if meta.get("filename") != clean_fn or meta.get("root") != root or meta.get("rel") != clean_rel or int(meta.get("total_chunks", -1)) != tc:
                raise ValueError("upload metadata mismatch")
        chunks = meta.get("chunks") or {}
        key = str(cidx)
        if cidx == 0:
            offset = 0
        elif key in chunks:
            offset = int(chunks[key]["offset"])
        else:
            prev_key = str(cidx - 1)
            if prev_key not in chunks:
                raise ValueError("chunks must arrive sequentially (missing chunk %d)" % (cidx - 1))
            offset = int(chunks[prev_key]["offset"]) + int(chunks[prev_key]["size"])
        if offset + content_length > CHUNK_UPLOAD_MAX:
            _cleanup_chunk_files(uid)
            raise ValueError("file exceeds max chunked upload size (500 MiB)")
        if shutil.disk_usage(folder).free - content_length < MIN_FREE:
            raise ValueError("not enough free space on the USB drive")
        mode = "r+b" if os.path.exists(part) else "wb"
        written = 0
        try:
            with open(part, mode) as pf:
                pf.seek(offset)
                left = content_length
                while left > 0:
                    buf = reader(min(65536, left))
                    if not buf:
                        raise ValueError("upload chunk interrupted")
                    pf.write(buf)
                    w = len(buf)
                    written += w
                    left -= w
                pf.flush()
        except BaseException:
            if cidx == 0 and key not in chunks:
                _cleanup_chunk_files(uid)
            raise
        if key in chunks and int(chunks[key]["size"]) != written:
            raise ValueError("retry chunk size mismatch")
        chunks[key] = {"offset": offset, "size": written}
        meta["chunks"] = chunks
        meta["updated_at"] = time.time()
        total_written = sum(int(v["size"]) for v in chunks.values())
        meta_tmp = meta_path + ".tmp"
        with open(meta_tmp, "w", encoding="utf-8") as mf:
            json.dump(meta, mf)
        os.replace(meta_tmp, meta_path)
        try:
            os.chmod(meta_path, 0o600)
        except OSError:
            pass
        if len(chunks) < tc:
            return {"ok": True, "done": False, "upload_id": uid, "chunk_index": cidx,
                    "received_chunks": len(chunks), "total_chunks": tc, "bytes_received": total_written}
        if exp_total is not None and total_written != exp_total:
            _cleanup_chunk_files(uid)
            raise ValueError("upload size mismatch (got %d, expected %d)" % (total_written, exp_total))
        actual_size = os.path.getsize(part)
        if actual_size != total_written:
            with open(part, "r+b") as pf:
                pf.truncate(total_written)
        final_name = _commit_replace(part, folder, clean_fn)
        try:
            if os.path.exists(meta_path):
                os.unlink(meta_path)
        except OSError:
            pass
        with _CHUNK_LOCK:
            _CHUNK_UPLOAD_LOCKS.pop(uid, None)
        relp = os.path.relpath(os.path.join(folder, final_name), base)
        return {"ok": True, "done": True, "upload_id": uid, "root": root, "dir": clean_rel,
                "saved": [{"name": final_name, "path": relp, "size": total_written, "renamed": final_name != clean_fn}]}


def make_folder(root, rel, name):
    base, folder = _writable_dir(root, rel)
    name = safe_name(name)
    os.mkdir(os.path.join(folder, name), 0o775)
    return {"root": root, "path": os.path.relpath(os.path.join(folder, name), base), "name": name}


TOOLS = {
    "get_pi_vitals": lambda a: get_pi_vitals(),
    "check_services": lambda a: check_services(),
    "get_containers": lambda a: get_containers(),
    "get_container_logs": lambda a: get_container_logs(a.get("name", ""), 30),
    "restart_container": lambda a: restart_container(a.get("name", "")),
    "get_maid_bot_status": lambda a: get_maid_bot_status(),
    "browse_usb_files": lambda a: browse_usb_files(a.get("path", "")),
    "remember_fact": lambda a: remember_fact(a.get("content", "")),
    "forget_fact": lambda a: forget_fact(a.get("query", "")),
    "list_memories": lambda a: list_memories(),
    "get_tailnet_status": lambda a: get_tailnet_status(),
    "get_apps": lambda a: get_apps(),
}


def dispatch(name, args, settings):
    """The single gate every Gabriel tool call goes through (permission enforcement)."""
    perm = TOOL_PERM.get(name)
    if name not in TOOLS:
        return {"name": name, "args": args, "ok": False, "error": "unknown tool"}
    if perm and not settings.get("perm_" + perm, True):
        return {"name": name, "args": args, "ok": False, "blocked": True,
                "error": "%s has turned off the '%s' permission in Settings" % (OWNER, perm)}
    try:
        return {"name": name, "args": args, "ok": True, "data": TOOLS[name](args)}
    except Exception as e:  # noqa: BLE001
        return {"name": name, "args": args, "ok": False, "error": str(e)[:300]}

# ----------------------------------------------------------------------------- deterministic intent router

def _usb_dirs():
    out = {}
    for root in BROWSE_ROOTS:
        try:
            for e in os.scandir(root):
                if e.is_dir() and not e.name.startswith("."):
                    out[e.name.lower()] = os.path.join(root, e.name)
        except OSError:
            pass
    return out


def guess_usb_path(text):
    t = text.lower()
    m = re.search(r"((?:/mnt/usbdata/)?(?:files|media)(?:/[\w .()&'-]+)*)", text)
    if m and "/" in m.group(1):
        return m.group(1).strip()
    best = None
    for name, path in _usb_dirs().items():
        if re.search(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", t):
            if best is None or len(name) > len(best[0]):
                best = (name, path)
    if best:
        return best[1]
    if re.search(r"\b(media|music|movies|shows|tv)\b", t):
        return BROWSE_ROOTS[1]
    return BROWSE_ROOTS[0]


# Advice / opinion questions go to the model (no status dump); judgment questions get live data + the model.
ADVICE_RE = re.compile(r"\b(should (i|we)|would you|do you think|you think|recommend\w*|suggest\w*|advice|advise|add|"
                       r"install|what else|worth|any apps|ideas?|which apps?|best apps?|alternatives?)\b", re.I)
JUDGE_RE = re.compile(r"\b(too (hot|warm|high|full|slow|much|low)|or is it (fine|ok|okay|normal)|"
                      r"is (it|that|this|my \w+(?: \w+)?) (ok|okay|fine|normal|bad|good|safe|healthy)|"
                      r"should (i|we) (worry|be worried|be concerned)|worr(y|ied)|concern\w*|why|explain|"
                      r"what does .{1,40} mean|wrong|problem|issue|overheat\w*)\b", re.I)
APP_STATUS_RE = re.compile(r"\b(check|status|running|up|down|working|health|healthy|online|offline|doing|alive)\b"
                           r"|^\s*(my\s+)?apps\s*[.!?]?\s*$", re.I)
SPACE_RE = re.compile(r"\b(space|free|left|full|capacity|room|how much)\b", re.I)


def plan_tools(text):
    t = text.lower().strip()
    m = re.match(r"^\s*(?:please\s+|hey\s+)?(?:(?:gracie|gabriel)[,:]?\s+)?(?:please\s+)?remember(?:\s+that)?[:,]?\s+(.+)$", text, re.I | re.S)
    if m and not re.match(r"^(what|when|if|how|why|who|me)\b", m.group(1).strip(), re.I):
        return [("remember_fact", {"content": m.group(1).strip().rstrip(".!")})]
    m = re.match(r"^\s*(?:please\s+|hey\s+)?(?:(?:gracie|gabriel)[,:]?\s+)?(?:please\s+)?forget(?:\s+that|\s+about)?[:,]?\s+(.+)$", text, re.I | re.S)
    if m:
        return [("forget_fact", {"query": m.group(1).strip().rstrip(".!")})]

    calls = []
    names = set()
    if re.search(r"\b(logs?|restart|reboot|bounce|containers?|docker)\b", t):
        names = container_names()

    def mention():
        for n in sorted(names, key=len, reverse=True):
            if re.search(r"(?<![\w-])" + re.escape(n.lower()) + r"(?![\w-])", t):
                return n
        return None

    if re.search(r"\b(restart|reboot|bounce)\b", t) and not re.search(r"\b(should (i|we)|do (i|we) need|is it worth|why)\b", t):
        n = mention()
        if n:
            return [("restart_container", {"name": n})]
        calls.append(("get_containers", {}))
    if re.search(r"\blogs?\b", t):
        n = mention()
        if n:
            calls.append(("get_container_logs", {"name": n}))
        elif not calls:
            calls.append(("get_containers", {}))
    if re.search(r"\b(containers?|docker|stacks?)\b", t) and not calls:
        calls.append(("get_containers", {}))
    if re.search(r"\b(apps?|applications?|immich|jellyfin|vaultwarden|home ?assistant|adguard|photos? backup|password vault)\b", t) \
            and APP_STATUS_RE.search(t) and not any(c[0] in ("get_container_logs", "restart_container") for c in calls):
        calls.append(("get_apps", {}))
    if re.search(r"\bmaid\b", t):
        calls.append(("get_maid_bot_status", {}))
    if re.search(r"\b(vitals?|temps?|temperature|hot|cpu|ram|swap|load|uptime|health|healthy|disk|storage|space|"
                 r"ip|ips|network|stats|drive|full|throttl\w*|your body|how are you feeling|how do you feel)\b"
                 r"|\bmemory (usage|use|used|free)\b|\bhow much memory\b", t):
        calls.append(("get_pi_vitals", {}))
    if re.search(r"\b(usb|files?|folders?|browse|photos|music|movies|taildrop|inbox)\b", t) and not re.search(r"\bmaid\b", t) \
            and not (SPACE_RE.search(t) and re.search(r"\b(usb|drive|storage|disk)\b", t)):
        calls.append(("browse_usb_files", {"path": guess_usb_path(text)}))
    if re.search(r"\b(tailnet|tailscale|taildrop|devices?|who'?s on|who is on|connected|peers?|iphone|laptop)\b", t) \
            and not re.search(r"\b(services?|systemd|tailscaled)\b", t):
        calls.append(("get_tailnet_status", {}))
    if re.search(r"\b(services?|systemd|tailscaled|is \w+ (running|up|active))\b", t) and not any(c[0] == "get_tailnet_status" for c in calls):
        calls.append(("check_services", {}))
    if re.search(r"\b(memories|what do you remember|what do you know about me|list (your |my )?memor\w*)\b", t):
        calls.append(("list_memories", {}))
    seen, out = set(), []
    for c in calls:
        if c[0] not in seen:
            seen.add(c[0])
            out.append(c)
    return out

# ----------------------------------------------------------------------------- deterministic readouts

def temp_status(t, unit=None):
    if t is None:
        return "unknown"
    u = (unit or get_temp_unit()).upper()
    if t < 70:
        return "normal"
    if t < 80:
        return "warm but OK (soft throttle starts around %s)" % ("176°F / 80°C" if u == "F" else "80°C")
    if t < 85:
        return "HOT: in the soft-throttle range"
    return "TOO HOT: at the %s hard-throttle limit" % ("185°F / 85°C" if u == "F" else "85°C")


def ram_status(avail_gib):
    return "healthy" if avail_gib >= 1.0 else ("tight" if avail_gib >= 0.5 else "LOW")


def disk_text(d):
    """e.g. '431.2 GiB free of 456.0 GiB (94.6% free, 5.4% used), plenty of space'"""
    if not d:
        return "not available"
    free_pct = round(100.0 * d["avail"] / d["total"], 1) if d["total"] else 0.0
    state = "plenty of space" if free_pct > 20 else ("getting full" if free_pct > 10 else "NEARLY FULL")
    return "%s GiB free of %s GiB (%.1f%% free, %.1f%% used), %s%s" % (
        d["avail_gib"], d["total_gib"], free_pct, 100.0 - free_pct, state, "" if d.get("mounted", True) else " (NOT mounted)")


def throttle_text(f):
    return "%s (never throttled)" % f if f == "0x0" else "%s" % f


def wants_from_text(text):
    """Which vitals a pure lookup asked for; None = full readout."""
    t = (text or "").lower()
    if re.search(r"\b(vitals?|stats|health|healthy|everything|overall|status|feeling|feel|body|uptime|ip|ips|network)\b", t):
        return None
    w = set()
    if re.search(r"\b(hot|temps?|temperature|warm|cool|thermal|heat|throttl\w*)\b", t):
        w.add("temp")
    if re.search(r"\bram\b|\bmemory (usage|use|used|free)\b|\bhow much memory\b|\bfree memory\b", t):
        w.add("ram")
    if re.search(r"\bswap\b", t):
        w.add("swap")
    if re.search(r"\b(cpu|load|busy|processor)\b", t):
        w.add("cpu")
    if re.search(r"\b(usb|drive|external)\b", t):
        w.add("usb")
    if re.search(r"\b(sd|sd card|microsd)\b", t):
        w.add("sd")
    if re.search(r"\b(disk|storage|space|full)\b", t) and not w & {"usb", "sd"}:
        w |= {"usb", "sd"}
    return w or None


def vitals_readout(d, want=None, settings=None):
    t = d["cpu_temp_c"]
    u = get_temp_unit(settings)
    guide = ("Pi 5: normal under 158°F / 70°C, soft-throttles ~176°F / 80°C, hard limit 185°F / 85°C" if u == "F"
             else "Pi 5: normal under 70°C, soft-throttles ~80°C, hard limit 85°C")
    cpu = "- **CPU temperature:** %s, %s (%s)" % (fmt_temp(t, u), temp_status(t, u), guide)
    ram = "- **RAM:** %s GiB available of %s GiB (%s used), %s" % (
        d["ram"]["available_gib"], d["ram"]["total_gib"], bar_pct(d["ram"]["percent"]), ram_status(d["ram"]["available_gib"]))
    swap = "- **Swap:** %s of %s GiB used" % (d["swap"]["used_gib"], d["swap"]["total_gib"])
    load = "- **CPU load:** %s%% busy, load %s / %s / %s on %s cores, %s MHz" % (
        d["cpu_percent"], d["load_avg"][0], d["load_avg"][1], d["load_avg"][2], d.get("cores") or 4, d["cpu_freq_mhz"])
    sd = "- **SD card:** " + disk_text(d["sd"])
    usb = "- **USB drive:** " + disk_text(d["usb"])
    if want:
        order = [("temp", cpu), ("ram", ram), ("swap", swap), ("cpu", load), ("usb", usb), ("sd", sd)]
        lines = ["**" + DEVICE + "** (live, %s)" % d["sampled_at"][11:19]] + [ln for k, ln in order if k in want]
        if "temp" in want:
            lines.append("- **Throttling:** " + throttle_text(d["throttled"]))
        return "\n".join(lines)
    o = d["ollama"]
    brain = ", ".join("%s (%.1f GiB%s)" % (m["name"], m["size_gib"], ", kept hot" if m["forever"] else "")
                      for m in o["loaded"]) or ("no model loaded" if o["reachable"] else "Ollama unreachable")
    flags = []
    if t is not None and t >= 70:
        flags.append("CPU temperature is " + temp_status(t))
    if d["ram"]["available_gib"] < 1.0:
        flags.append("RAM is " + ram_status(d["ram"]["available_gib"]))
    for label, dk in (("SD card", d["sd"]), ("USB drive", d["usb"])):
        if dk and dk["total"] and 100.0 * dk["avail"] / dk["total"] <= 20:
            flags.append(label + " is getting full")
    if d["usb"] and not d["usb"]["mounted"]:
        flags.append("USB drive is NOT mounted")
    if d["throttled"] not in (None, "0x0"):
        flags.append("throttling flag is " + str(d["throttled"]))
    lines = ["**" + DEVICE + " vitals** (live, %s)" % d["sampled_at"], cpu, load, ram, swap, sd, usb,
             "- **Uptime:** %s, throttling %s" % (d["uptime"], throttle_text(d["throttled"])),
             "- **Network:** LAN %s, Tailscale %s" % (d["lan_ip"], d["tailscale_ip"]),
             "- **Brain:** %s" % brain,
             "",
             ("**Verdict:** everything looks normal." if not flags else "**Heads up:** " + "; ".join(flags) + ".")]
    return "\n".join(lines)


def compact_kv(r, settings=None):
    """Short key: value live data for the model (no markdown, no URLs) to keep prompts small."""
    n, d = r["name"], r.get("data")
    if not r["ok"]:
        return "%s: FAILED (%s)" % (n, r.get("error") or "blocked")
    if n == "get_pi_vitals":
        u = get_temp_unit(settings)
        return "\n".join([
            "cpu_temperature: %s (%s)" % (fmt_temp(d["cpu_temp_c"], u), temp_status(d["cpu_temp_c"], u)),
            "throttled_flag: " + throttle_text(d["throttled"]),
            "cpu_busy: %s%%, load_avg: %s on %s cores" % (d["cpu_percent"], " / ".join(str(x) for x in d["load_avg"]), d.get("cores") or 4),
            "ram_available: %s GiB of %s GiB (%s used, %s)" % (d["ram"]["available_gib"], d["ram"]["total_gib"],
                                                              bar_pct(d["ram"]["percent"]), ram_status(d["ram"]["available_gib"])),
            "swap_used: %s of %s GiB" % (d["swap"]["used_gib"], d["swap"]["total_gib"]),
            "sd_card: " + disk_text(d["sd"]),
            "usb_drive: " + disk_text(d["usb"]),
            "uptime: " + d["uptime"]])
    if n == "get_apps":
        return "apps: %d of %d healthy\n" % (d["up"], d["total"]) + "\n".join(
            "%s (%s): %s" % (a["name"], a["desc"], "up" if a["healthy"] else "DOWN (" + a["main"]["status"] + ")") for a in d["apps"])
    if n == "get_maid_bot_status":
        return "maid_bot: %s, %s, downloads hopper waiting %s, inbox waiting %s, taildrop waiting %s\nrecently sorted:\n%s" % (
            d["active"], maid_live_line(d.get("live_status")), d.get("downloads_count"), d["inbox_count"], d["taildrop_count"],
            "\n".join("%s %s -> %s" % (x["time"][11:16], x["file"], x["dest"].replace("/mnt/usbdata/", "")) for x in d["recent"][:5]) or "nothing yet")
    txt = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", r.get("summary") or "").replace("**", "")
    return txt[:1500]


def apps_background():
    return (OWNER + "'s apps already installed on " + DEVICE + ": " + "; ".join("%s (%s)" % (a[1], a[2]) for a in APPS) +
            ". Also running: you (Gracie, on Ollama), Maid Bot (auto-sorts USB files), Tailscale with Taildrop. "
            "RAM is limited (8 GB shared by these apps and your model), so lightweight Docker apps fit best. "
            "Do not suggest apps that duplicate what he already has (Pi-hole = AdGuard Home, Plex/Emby = Jellyfin, "
            "Bitwarden = Vaultwarden, PhotoPrism/Google Photos = Immich, openHAB = Home Assistant).")


def bar_pct(p):
    return "?" if p is None else ("%.1f%%" % p if p < 10 else "%.0f%%" % p)


def summarize(r, settings=None):
    n, d = r["name"], r.get("data")
    if not r["ok"]:
        if r.get("blocked"):
            return "**%s** is turned off in Settings -> Tool Permissions, so I didn't run it." % n.replace("_", " ")
        return "I tried **%s** but it failed: %s" % (n.replace("_", " "), r.get("error"))
    if n == "get_pi_vitals":
        return vitals_readout(d, settings=settings)
    if n == "get_apps":
        rows = []
        for a in d["apps"]:
            extra = ""
            if a["backing"]:
                extra = "; backing: " + ", ".join("%s %s" % (b["name"].replace("immich_", ""), "ok" if b["healthy"] else b["state"])
                                                for b in a["backing"])
            rows.append("- **%s** (%s): %s, %s%s. [Open](%s)" % (a["name"], a["desc"], "up" if a["healthy"] else "**DOWN**",
                                                              a["main"]["status"], extra, a["url"]))
        return ("**Your apps:** %d of %d healthy (checked in %d ms)\n" % (d["up"], d["total"], d["checked_ms"])) + "\n".join(rows)
    if n == "check_services":
        return "**Services**\n" + "\n".join("- %s: **%s**" % (s["name"], s["state"]) for s in d)
    if n == "get_containers":
        run_n = sum(1 for c in d if c["state"] == "running")
        return ("**Containers:** %d of %d running\n" % (run_n, len(d))) + "\n".join(
            "- **%s**: %s" % (c["name"], c["status"]) for c in d)
    if n == "get_container_logs":
        return "**Last %d log lines from %s**\n\n~~~\n%s\n~~~" % (d["count"], d["name"], "\n".join(d["lines"]) or "(empty)")
    if n == "restart_container":
        return "Restarted **%s** in %ss. It is now: %s." % (d["name"], d["seconds"], d["status"])
    if n == "get_maid_bot_status":
        rec = "\n".join("- %s: %s -> %s" % (x["time"][11:16], x["file"], x["dest"].replace("/mnt/usbdata/", ""))
                        for x in d["recent"][:5]) or "- nothing sorted yet"
        return ("**Maid Bot:** %s (%s) since %s\n- Right now: " + maid_live_line(d.get("live_status")) + "\n- Downloads hopper: %s file(s) waiting, Inbox: %s file(s) waiting, Taildrop: %s file(s) waiting\n\n"
                "**Recently sorted**\n%s" % (d["active"], d["sub"], d["since"], d.get("downloads_count"), d["inbox_count"], d["taildrop_count"], rec))
    if n == "browse_usb_files":
        rows = "\n".join(("- **%s/**" % e["name"]) if e["dir"] else ("- %s (%s)" % (e["name"], human(e["size"])))
                         for e in d["entries"][:40]) or "- (empty folder)"
        more = "\n- ...and %d more" % (d["total"] - 40) if d["total"] > 40 else ""
        return "**%s** (%d item%s)\n%s%s" % (d["path"], d["total"], "" if d["total"] == 1 else "s", rows, more)
    if n == "remember_fact":
        return "Got it. I'll remember: *%s*" % d["content"]
    if n == "forget_fact":
        if d["removed"]:
            return "Done. I forgot: *%s*" % d["removed"]["content"]
        cands = "\n".join("- #%d %s" % (c["id"], c["content"]) for c in d.get("candidates", []))
        return "I couldn't forget anything yet: %s.%s" % (d["note"], ("\n" + cands) if cands else "")
    if n == "get_tailnet_status":
        me = d["self"]
        rows = "\n".join("- **%s** (%s, %s): %s%s" % (x["name"], x["os"], x["ip"],
                          "online" if x["online"] else "offline",
                          "" if x["online"] or not x["last_seen"] else ", last seen " + x["last_seen"][:10])
                          for x in d["peers"]) or "- no other devices"
        return ("**Tailnet %s**: %d of %d other devices online\n- **%s** (this Pi): %s, %s\n%s\n- Taildrop queue: %s file(s) waiting"
                % (d["tailnet"], d["online"], d["total"], me["name"], "online" if me["online"] else "offline",
                   me["ip"], rows, d["taildrop"]["waiting"]))
    if n == "list_memories":
        return ("**What I remember** (%d)\n" % len(d)) + ("\n".join("- %s" % m["content"] for m in d) or "- nothing yet")
    return json.dumps(d)[:2000]

# ----------------------------------------------------------------------------- LLM

def build_system(settings, mode=None):
    mode = mode or brain_mode(settings)
    base, extra = mode_persona(settings, mode)
    parts = [BASE_PERSONA if mode != "nsfw" else base]
    if extra:
        parts.append(OWNER + "'s custom instructions:\n" + extra)
    if mode == "nsfw":
        return "\n\n".join(parts)
    mems = list_memories_db()
    if mems:
        parts.append("Your saved memories:\n" + "\n".join("- " + m["content"] for m in reversed(mems)))
    return "\n\n".join(parts)


def llm_options(settings, num_predict=None):
    return {"temperature": float(settings["temperature"]), "num_ctx": int(settings["num_ctx"]),
            "num_predict": int(num_predict or settings["num_predict"]), "num_thread": NUM_THREAD}


def stream_llm(messages, settings, num_predict=None):
    """Yields text deltas from Ollama /api/chat; final yield is a dict of stats."""
    payload = {"model": settings["model"], "messages": messages, "stream": True, "keep_alive": -1,
               "options": llm_options(settings, num_predict)}
    req = urllib.request.Request(OLLAMA + "/api/chat", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    with LLM_LOCK:
        with urllib.request.urlopen(req, timeout=600) as resp:
            for raw in resp:
                if not raw.strip():
                    continue
                chunk = json.loads(raw.decode())
                if chunk.get("error"):
                    raise RuntimeError(chunk["error"])
                txt = (chunk.get("message") or {}).get("content", "")
                if txt:
                    yield txt
                if chunk.get("done"):
                    ed = chunk.get("eval_duration") or 0
                    yield {"eval_count": chunk.get("eval_count"),
                           "tok_per_s": round(chunk.get("eval_count", 0) / (ed / 1e9), 2) if ed else None,
                           "total_s": round((chunk.get("total_duration") or 0) / 1e9, 1),
                           "load_s": round((chunk.get("load_duration") or 0) / 1e9, 1)}


def recent_context(exclude_id):
    """Last few complete user->assistant exchanges (unanswered/aborted user turns are dropped)."""
    rows = [m for m in history(HISTORY_TURNS * 2 + 6, all_threads=True) if m["id"] != exclude_id]
    pairs = []
    for i, m in enumerate(rows):
        if m["role"] == "assistant" and i > 0 and rows[i - 1]["role"] == "user" and m["content"].strip():
            pairs.append({"role": "user", "content": rows[i - 1]["content"][:800]})
            pairs.append({"role": "assistant", "content": m["content"][:800]})
    return pairs[-HISTORY_TURNS * 2:]


# ----------------------------------------------------------------------------- v2.0 Phase 2: web search & page fetch (stdlib only)

WEB_UA_LYNX = "Lynx/2.9.0dev.12 libwww-FM/2.14 SSL-MM/1.4.1"   # DDG Lite serves plain HTML to text browsers
WEB_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:133.0) Gecko/20100101 Firefox/133.0"
WEB_TIMEOUT = 10
FETCH_CAP = 512 * 1024
BLOCKED_NETS = [ipaddress.ip_network(n) for n in (
    "0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12", "192.0.0.0/24",
    "192.0.2.0/24", "192.168.0.0/16", "198.18.0.0/15", "198.51.100.0/24", "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4",
    "::/128", "::1/128", "::ffff:0:0/96", "64:ff9b::/96", "100::/64", "2001:db8::/32", "fc00::/7", "fe80::/10", "ff00::/8")]


def _strip_tags(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()


def _unwrap_ddg(href):
    href = html.unescape(href or "")
    if href.startswith("//"):
        href = "https:" + href
    u = urlparse(href)
    if u.netloc.endswith("duckduckgo.com") and u.path.startswith("/l/"):
        target = parse_qs(u.query).get("uddg", [""])[0]
        if target:
            return target
    return href


def _parse_ddg_lite(body, n):
    out = []
    for m in re.finditer(r"<a[^>]+href=\"([^\"]+)\"[^>]*class='result-link'[^>]*>(.*?)</a>(.*?)(?=class='result-link'|$)", body, re.S):
        href, title, rest = m.group(1), m.group(2), m.group(3)
        url = _unwrap_ddg(href)
        if not url.startswith(("http://", "https://")) or "duckduckgo.com/y.js" in url:
            continue  # skip ads
        sn = re.search(r"class='result-snippet'>(.*?)</td>", rest, re.S)
        out.append({"title": _strip_tags(title)[:200], "url": url, "snippet": _strip_tags(sn.group(1))[:400] if sn else ""})
        if len(out) >= n:
            break
    return out


def _ddg_lite(query, n):
    data = urllib.parse.urlencode({"q": query, "kl": "us-en"}).encode()
    req = urllib.request.Request("https://lite.duckduckgo.com/lite/", data=data, headers={
        "User-Agent": WEB_UA_LYNX, "Content-Type": "application/x-www-form-urlencoded", "Accept": "text/html"})
    with urllib.request.urlopen(req, timeout=WEB_TIMEOUT) as f:
        status, body = f.status, f.read(FETCH_CAP).decode("utf-8", "replace")
    if status != 200 or "anomaly" in body.lower():
        raise RuntimeError("DuckDuckGo asked for a bot check (HTTP %s)" % status)
    return _parse_ddg_lite(body, n)


def _ddg_lite_curl(query, n):
    rc, out, err = run(["curl", "-s", "--max-time", str(WEB_TIMEOUT), "--max-filesize", str(FETCH_CAP), "-A", WEB_UA,
                        "--data-urlencode", "q=" + query, "https://lite.duckduckgo.com/lite/"], WEB_TIMEOUT + 2)
    if rc != 0 or "anomaly" in out.lower():
        raise RuntimeError("DuckDuckGo (curl) failed or asked for a bot check")
    return _parse_ddg_lite(out, n)


def _marginalia(query, n):
    req = urllib.request.Request("https://api.marginalia.nu/public/search/%s?count=%d" % (urllib.parse.quote(query), n),
                                 headers={"User-Agent": WEB_UA})
    with urllib.request.urlopen(req, timeout=WEB_TIMEOUT) as f:
        d = json.loads(f.read(FETCH_CAP).decode("utf-8", "replace"))
    return [{"title": (x.get("title") or "")[:200], "url": x.get("url"), "snippet": _strip_tags(x.get("description") or "")[:400]}
            for x in d.get("results", [])[:n] if x.get("url")]


def web_search(query, max_results=5):
    query = re.sub(r"\s+", " ", str(query or "")).strip()[:300]
    if not query:
        raise ValueError("empty search query")
    n = max(1, min(8, int(max_results or 5)))
    errors = []
    for engine, fn in (("duckduckgo", _ddg_lite), ("duckduckgo-curl", _ddg_lite_curl), ("marginalia", _marginalia)):
        try:
            res = fn(query, n)
            if res:
                return {"query": query, "engine": engine, "count": len(res), "results": res}
            errors.append(engine + ": no results")
        except Exception as e:  # noqa: BLE001
            errors.append("%s: %s" % (engine, str(e)[:120]))
    return {"query": query, "engine": None, "count": 0, "results": [], "errors": errors}


def _ip_blocked(ip):
    a = ipaddress.ip_address(ip.split("%")[0])
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        a = a.ipv4_mapped
    return (a.is_private or a.is_loopback or a.is_link_local or a.is_multicast or a.is_reserved or a.is_unspecified
            or any(a in n for n in BLOCKED_NETS if n.version == a.version))


def _vet_url(url):
    u = urlparse(str(url or "").strip())
    if u.scheme not in ("http", "https"):
        raise PermissionError("only http and https URLs can be fetched")
    host = u.hostname
    if not host:
        raise ValueError("URL has no host")
    if host.lower() in ("localhost",) or host.lower().endswith((".local", ".localhost", ".internal", ".ts.net", ".lan", ".home.arpa")):
        raise PermissionError("blocked: %s is a private/local hostname" % host)
    port = u.port or (443 if u.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise ValueError("could not resolve %s" % host)
    ips = sorted({i[4][0] for i in infos})
    bad = [ip for ip in ips if _ip_blocked(ip)]
    if bad or not ips:
        raise PermissionError("blocked: %s resolves to a private/loopback/link-local/Tailscale address (%s)" % (host, ", ".join(bad[:3])))
    return u, host, port, ips[0]


class _PinnedHTTPS(http.client.HTTPSConnection):
    """HTTPS to a pre-vetted IP (no second DNS lookup = no DNS-rebinding), still verifying the real hostname's cert."""
    def __init__(self, ip, host, port, timeout):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self._ip = ip

    def connect(self):
        sock = socket.create_connection((self._ip, self.port), self.timeout)
        self.sock = self._context.wrap_socket(sock, server_hostname=self.host)


class _PinnedHTTP(http.client.HTTPConnection):
    def __init__(self, ip, host, port, timeout):
        super().__init__(host, port, timeout=timeout)
        self._ip = ip

    def connect(self):
        self.sock = socket.create_connection((self._ip, self.port), self.timeout)


class _TextExtractor(HTMLParser):
    SKIP = {"script", "style", "nav", "noscript", "svg", "header", "footer", "form", "iframe", "template", "aside", "button", "select"}
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "table", "ul", "ol", "pre", "blockquote", "dd", "dt"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.skip, self.parts, self.title, self._in_title = 0, [], "", False

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag == "title":
            self._in_title = True
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_startendtag(self, tag, attrs):
        if tag in ("br", "hr"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag == "title":
            self._in_title = False
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self.skip:
            self.parts.append(data)

    def text(self):
        t = "".join(self.parts)
        t = re.sub(r"[ \t\r\f\v]+", " ", t)
        t = re.sub(r"\n\s*\n+", "\n\n", re.sub(r" *\n *", "\n", t))
        return t.strip()


def fetch_page(url, max_chars=5000):
    max_chars = max(500, min(20000, int(max_chars or 5000)))
    cur = str(url or "").strip()
    for _hop in range(4):
        u, host, port, ip = _vet_url(cur)
        cls = _PinnedHTTPS if u.scheme == "https" else _PinnedHTTP
        conn = cls(ip, host, port, WEB_TIMEOUT)
        path = (u.path or "/") + ("?" + u.query if u.query else "")
        try:
            conn.request("GET", path, headers={"User-Agent": WEB_UA, "Accept": "text/html,text/plain;q=0.9,*/*;q=0.5",
                                               "Accept-Language": "en-US,en;q=0.8", "Accept-Encoding": "identity"})
            resp = conn.getresponse()
            if resp.status in (301, 302, 303, 307, 308) and resp.getheader("Location"):
                cur = urllib.parse.urljoin(cur, resp.getheader("Location"))
                continue
            if resp.status >= 400:
                raise RuntimeError("HTTP %d from %s" % (resp.status, host))
            ctype = (resp.getheader("Content-Type") or "").lower()
            raw = resp.read(FETCH_CAP)
        finally:
            conn.close()
        if ctype and not any(x in ctype for x in ("text/", "html", "xml", "json")):
            raise ValueError("not a text page (%s)" % ctype.split(";")[0])
        m = re.search(r"charset=([\w-]+)", ctype)
        body = raw.decode(m.group(1) if m else "utf-8", "replace")
        if "html" in ctype or "<html" in body[:2000].lower():
            p = _TextExtractor()
            try:
                p.feed(body)
                p.close()
            except Exception:  # noqa: BLE001
                pass
            title, text = re.sub(r"\s+", " ", p.title).strip(), p.text()
        else:
            title, text = "", body.strip()
        return {"url": cur, "host": host, "title": title[:200], "text": text[:max_chars],
                "chars": len(text), "truncated": len(text) > max_chars}
    raise RuntimeError("too many redirects")

# ----------------------------------------------------------------------------- v2.0 Phase 3: knowledge base (SQLite FTS5)

KB_ROOTS = ((USB + "/files", "usb"), (EXTRA_ROOT, "lore-bible"))
KB_EXT = {".txt", ".md", ".pdf", ".docx", ".csv"}
KB_EXTRA_EXT_DIRS = (USB + "/files/GabrielKB", USB + "/files/GoogleDrive")   # uploads/Drive exports may be .json
KB_TEXT_CAP = 20000          # chars of text kept in the main row (previews, kb_get); longer docs are also chunked below
KB_CHUNK_SIZE = 16000        # v2.3.2: long docs are split into overlapping chunks so 100% of the text is searchable
KB_CHUNK_OVERLAP = 1000
KB_MAX_CHUNKS = 250          # 250 x ~15k chars = ~3.7M chars per file
KB_READ_CAP = KB_CHUNK_SIZE * KB_MAX_CHUNKS
KB_DATA_URI_RE = re.compile(r"data:[\w.+/-]+;base64,[A-Za-z0-9+/=]{200,}")   # inline images in .md exports
KB_MAX_FILE = {".txt": 5 * 1024 ** 2, ".md": 5 * 1024 ** 2, ".pdf": 10 * 1024 ** 2, ".docx": 10 * 1024 ** 2,   # v2.3.1: text/md raised 2->5 MB
               ".csv": 2 * 1024 ** 2, ".json": 2 * 1024 ** 2}
KB_PDF_PAGES = 30
KB_MAX_DOCS = 3000           # v2.3: room for a whole Google Drive
KB_SKIP_DIRS = {"taildrop", "Inbox", "Downloads", "Archives-Installers", "images", "node_modules", ".git"}
KB_SKIP_DIR_PREFIXES = ("Previous USB contents",)  # pre-format backups (personal laptop files) stay out of the KB


def kb_excluded_path(path):
    """True if any folder component of path is an excluded backup folder."""
    return any(part.startswith(KB_SKIP_DIR_PREFIXES) for part in str(path or "").split(os.sep)[:-1])
KB_SOURCES = ("learned", "web", "usb-doc", "note", "handoff")
KB_LOCK = threading.Lock()
STOPWORDS = set("a an and are as at be by can do does for from how i in is it me my of on or please search show tell that the "
                "this to use uses used what when where which who why with you your about knowledge base kb note notes find look up".split())


def _kb_row(r, full=False):
    d = dict(r)
    if not full:
        c = d.pop("content", "") or ""
        d["preview"] = re.sub(r"\s+", " ", c[:220]).strip()
        d["chars"] = len(c)
    return d


def kb_save(title, content, tags="", source="learned", path=None):
    title = re.sub(r"\s+", " ", str(title or "")).strip()[:200]
    content = str(content or "").strip()[:KB_TEXT_CAP]
    if not title or not content:
        raise ValueError("a knowledge note needs a title and content")
    tags = ",".join(t.strip().lower() for t in re.split(r"[,#]", str(tags or "")) if t.strip())[:300]
    source = source if source in KB_SOURCES else "learned"
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    with db() as c:
        row = c.execute("SELECT id FROM knowledge WHERE path=?", (path,)).fetchone() if path else None
        if row:
            c.execute("UPDATE knowledge SET title=?, source=?, tags=?, content=?, updated_at=? WHERE id=?",
                      (title, source, tags, content, now, row["id"]))
            return {"id": row["id"], "title": title, "updated": True}
        cur = c.execute("INSERT INTO knowledge(title, source, path, tags, content, created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
                        (title, source, path, tags, content, now, now))
        return {"id": cur.lastrowid, "title": title, "updated": False}


def fts_query(q):
    """Turn any user text into a safe FTS5 query: quoted terms OR'ed (BM25 ranks docs matching more terms higher)."""
    words = re.findall(r"\w+", str(q or "").lower(), re.UNICODE)
    keep = [w for w in words if w not in STOPWORDS] or words
    seen, terms = set(), []
    for w in keep:
        if w not in seen:
            seen.add(w)
            terms.append('"%s"' % w.replace('"', ""))
    return " OR ".join(terms[:12])


def kb_chunks(text, size=KB_CHUNK_SIZE, overlap=KB_CHUNK_OVERLAP, limit=KB_MAX_CHUNKS):
    """Split long text into ~size-char chunks overlapping by ~overlap chars, cut at paragraph/line/word boundaries."""
    text = str(text or "")
    if len(text) <= KB_TEXT_CAP:
        return [text]
    out, start, n = [], 0, len(text)
    while start < n and len(out) < limit:
        end = min(n, start + size)
        if end < n:
            lo = start + size // 2
            cut = text.rfind("\n\n", lo, end)
            if cut < 0:
                cut = text.rfind("\n", lo, end)
            if cut < 0:
                cut = text.rfind(" ", lo, end)
            if cut > start:
                end = cut
        piece = text[start:end].strip()
        if piece:
            out.append(piece)
        if end >= n:
            break
        nxt = end - overlap
        nl = text.find("\n", nxt, end)
        if nl != -1:
            nxt = nl + 1
        start = max(nxt, start + 1)
    return out


def kb_set_chunks(kid, text):
    """Replace a doc's chunks (old ones are always removed). Returns the number of chunks stored (0 = short doc)."""
    parts = kb_chunks(text) if len(str(text or "")) > KB_TEXT_CAP else []
    with db() as c:
        c.execute("DELETE FROM knowledge_chunks WHERE kid=?", (int(kid),))
        if len(parts) > 1:
            c.executemany("INSERT INTO knowledge_chunks(kid, part, parts, content) VALUES(?,?,?,?)",
                          [(int(kid), i + 1, len(parts), p) for i, p in enumerate(parts)])
    return len(parts) if len(parts) > 1 else 0


def _kb_merge(main_rows, chunk_rows):
    """One row per doc: chunked docs use their best-matching chunk (labeled 'Part k/N'), ranked by the better score."""
    best = {}
    for r in main_rows:
        best[r["id"]] = dict(r)
    for r in chunk_rows:
        r = dict(r)
        cur = best.get(r["id"])
        if cur is not None and cur.get("part"):
            if r["score"] < cur["score"]:
                best[r["id"]] = r
            continue
        if cur is not None:
            r["score"] = min(r["score"], cur["score"])
        best[r["id"]] = r
    out = sorted(best.values(), key=lambda x: x["score"])
    for r in out:
        if r.get("part"):
            r["title"] = "%s (Part %d/%d)" % (r["title"], r["part"], r["parts"])
    return out


def kb_search(query, limit=5, source=None):
    limit = max(1, min(50, int(limit or 5)))
    fq = fts_query(query)
    with db() as c:
        if not fq:
            sql = "SELECT id, title, source, tags, path, updated_at, substr(content,1,240) AS snippet FROM knowledge"
            args = []
            if source:
                sql += " WHERE source=?"
                args.append(source)
            rows = c.execute(sql + " ORDER BY updated_at DESC LIMIT ?", args + [limit])
        else:
            sql = ("SELECT k.id, k.title, k.source, k.tags, k.path, k.updated_at, "
                   "snippet(knowledge_fts, 2, '', '', ' … ', 24) AS snippet, bm25(knowledge_fts, 5.0, 3.0, 1.0) AS score "
                   "FROM knowledge_fts JOIN knowledge k ON k.id = knowledge_fts.rowid WHERE knowledge_fts MATCH ?")
            args = [fq]
            if source:
                sql += " AND k.source=?"
                args.append(source)
            rows = [dict(r) for r in c.execute(sql + " ORDER BY score LIMIT ?", args + [limit * 2])]
            csql = ("SELECT k.id, k.title, k.source, k.tags, k.path, k.updated_at, ch.part, ch.parts, "
                    "snippet(knowledge_chunks_fts, 0, '', '', ' … ', 24) AS snippet, bm25(knowledge_chunks_fts) AS score "
                    "FROM knowledge_chunks_fts JOIN knowledge_chunks ch ON ch.id = knowledge_chunks_fts.rowid "
                    "JOIN knowledge k ON k.id = ch.kid WHERE knowledge_chunks_fts MATCH ?")
            cargs = [fq]
            if source:
                csql += " AND k.source=?"
                cargs.append(source)
            crows = [dict(r) for r in c.execute(csql + " ORDER BY score LIMIT ?", cargs + [limit * 3])]
            return _kb_merge(rows, crows)[:limit]
        return [dict(r) for r in rows]


# --- v2.3.9: wide Knowledge Base reading for Turbo (Gemini reads in the cloud; the Pi only serves text from SQLite/disk)
KB_TURBO_SEARCH_CHARS = 160000     # total body text one wide kb_search may return in Turbo (~40k tokens)
KB_TURBO_SEARCH_DOCS = 20          # distinct documents per wide kb_search
KB_TURBO_SEARCH_CHUNKS = 30        # matching chunks consulted when ranking
KB_TURBO_DOC_CHARS = 100000        # per-document cap inside a wide kb_search (a full Master Story Bible V2 fits)
KB_TURBO_READ_CHARS = 220000      # total text one kb_read_doc call may return in Turbo
KB_LOCAL_READ_CHARS = 2500        # kb_read_doc in Default / NSFW stays tiny (local 4k-8k context)
KB_TURBO_AUTO_CHARS = 32000       # Turbo auto-context budget (Default keeps AUTO_CTX_CAP)
KB_TURBO_PREREAD_CHARS = 150000   # Turbo story/lore pre-read budget
KB_WIDE_MARK = "[Knowledge Base \u2014 Turbo wide read]"
KB_WIDE_END = "[/Knowledge Base \u2014 Turbo wide read]"
_KB_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"   # legacy OLE container: a password-protected/encrypted .docx


def _kb_stitch(parts):
    """Join overlapping chunks back into one text (chunks overlap by ~KB_CHUNK_OVERLAP chars)."""
    out = parts[0] if parts else ""
    for p in parts[1:]:
        best = 0
        for n in range(min(len(out), len(p), KB_CHUNK_OVERLAP + 3000), 30, -1):
            if out.endswith(p[:n]):
                best = n
                break
        out += p[best:] if best else "\n" + p
    return out


def kb_full_text(kid):
    """Full text of one KB document: re-read from its source file when available, else stitched from its chunks."""
    with db() as c:
        r = c.execute("SELECT id, title, source, path, content FROM knowledge WHERE id=?", (int(kid),)).fetchone()
        if not r:
            return None
        chunks = [x["content"] for x in c.execute("SELECT content FROM knowledge_chunks WHERE kid=? ORDER BY part", (int(kid),))]
    text = None
    p = r["path"]
    if p and os.path.isfile(p) and not kb_excluded_path(p):
        try:
            text = re.sub(r"[ \t]+", " ", _doc_text(p, os.path.splitext(p)[1].lower())).strip()
            text = re.sub(r"\n{3,}", "\n\n", text)
        except Exception:  # noqa: BLE001
            text = None
    if not text:
        text = _kb_stitch(chunks) if chunks else (r["content"] or "")
    return {"id": r["id"], "title": r["title"], "source": r["source"], "path": p, "text": text, "parts": len(chunks) or 1}


def _kb_norm_title(t):
    t = re.sub(r"\s*\(Part \d+/\d+\)\s*$", "", str(t or "")).lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _kb_series_key(title, path=None):
    """Project/series name: the lore-bibles folder, else the title part before ' - ', ' | ' or an em dash."""
    if path:
        rp = os.path.realpath(path)
        root = os.path.realpath(KB_ROOTS[1][0])
        if rp.startswith(root + os.sep):
            folder = os.path.relpath(rp, root).split(os.sep)[0]
            if folder and not folder.endswith((".md", ".txt", ".pdf", ".docx")) and os.sep in os.path.relpath(rp, root):
                return _kb_norm_title(folder)
    t = re.sub(r"\s*\(Part \d+/\d+\)\s*$", "", str(title or ""))
    return _kb_norm_title(re.split(r"\s+[-\u2014|]\s+", t, maxsplit=1)[0])


def _kb_is_linkish(block):
    urls = len(re.findall(r"https?://|https?\\:", block or ""))
    words = len(re.findall(r"[A-Za-z]{3,}", re.sub(r"\]\([^)]*\)|\(?https?\\?:?/?/?\S+", " ", block or "")))
    return urls >= 1 and words < 25 * urls


def _kb_body_rank(d):
    """Primary canon first: Master Story Bible V2, then other Master Story Bibles, lore-bibles copies before Drive duplicates."""
    t = (d["title"] or "").lower()
    k = 0
    if "master story bible v2" in t:
        k -= 30
    elif "master story bible" in t or "story bible" in t:
        k -= 20
    if "/lore-bibles/" in (d.get("path") or ""):
        k -= 5
    if "development" in t or "archive" in t:
        k += 4
    if "editorial" in t or "roadmap" in t:
        k += 5
    if "index" in t:
        k += 8
    return k


def _kb_dedupe(docs):
    """Drop Drive/USB duplicates of the same document (same normalized title), keeping the lore-bibles copy."""
    best = {}
    for d in docs:
        key = _kb_norm_title(d["title"])
        cur = best.get(key)
        if cur is None or ("/lore-bibles/" in (d.get("path") or "") and "/lore-bibles/" not in (cur.get("path") or "")):
            best[key] = d
    keep = {id(v) for v in best.values()}
    return [d for d in docs if id(d) in keep]


def _kb_all_docs():
    with db() as c:
        return [dict(r) for r in c.execute("SELECT id, title, source, path FROM knowledge")]


def _kb_dedupe_content(docs, threshold=0.9):
    """Drop near-identical copies (e.g. the .md lore-bible and the Google Drive .docx export of the same bible)."""
    kept, sets = [], []
    for d in docs:
        full = kb_full_text(d["id"])
        ws = set(re.findall(r"\w+", (full["text"] if full else "").lower()))
        dup = False
        for prev in sets:
            if ws and prev and len(ws & prev) / len(ws | prev) >= threshold:
                dup = True
                break
        if not dup:
            kept.append(d)
            sets.append(ws)
    return kept


KB_GENERIC_WORDS = {"story", "stories", "bible", "bibles", "lore", "master", "character", "characters", "plot", "comic",
                    "comics", "about", "think", "what", "tell", "summarize", "summary", "project", "projects", "document"}


def kb_find_docs(query, limit_hits=KB_TURBO_SEARCH_DOCS, expand_series=True):
    """Rank KB docs for a query (FTS over doc text + chunks, plus title matches), optionally add the rest of a matched series."""
    docs = {d["id"]: d for d in _kb_all_docs()}
    scores = {}
    fq = fts_query(query)
    if fq:
        with db() as c:
            for r in c.execute("SELECT k.id, bm25(knowledge_fts, 5.0, 3.0, 1.0) AS score FROM knowledge_fts "
                               "JOIN knowledge k ON k.id = knowledge_fts.rowid WHERE knowledge_fts MATCH ? ORDER BY score LIMIT 60", (fq,)):
                scores[r["id"]] = r["score"]
            best = {}
            for r in c.execute("SELECT ch.kid AS id, bm25(knowledge_chunks_fts) AS score FROM knowledge_chunks_fts "
                               "JOIN knowledge_chunks ch ON ch.id = knowledge_chunks_fts.rowid WHERE knowledge_chunks_fts MATCH ? "
                               "ORDER BY score LIMIT ?", (fq, KB_TURBO_SEARCH_CHUNKS * 4)):
                best.setdefault(r["id"], r["score"])
            for kid_, sc in best.items():
                r = {"id": kid_, "score": sc}
                scores[r["id"]] = min(scores.get(r["id"], 0), r["score"])
    words = [w for w in re.findall(r"\w+", str(query or "").lower()) if w not in STOPWORDS and len(w) > 2]
    for d in docs.values():
        nt = _kb_norm_title(d["title"]) + " " + _kb_series_key(d["title"], d["path"])
        hit = sum(1 for w in words if w in nt)
        if hit:
            scores[d["id"]] = scores.get(d["id"], 0) - 2.0 * hit
    ranked = sorted((docs[i] for i in scores if i in docs), key=lambda d: (scores[d["id"]], _kb_body_rank(d)))
    ranked = _kb_dedupe(ranked)
    if expand_series and ranked:
        # series of the best title-matching hits: pull in sibling documents (other bibles, archives) of the same project
        keys = []
        for d in ranked[:6]:
            k = _kb_series_key(d["title"], d["path"])
            if k and any(w in k for w in words) and k not in keys:
                keys.append(k)
        have = {d["id"] for d in ranked}
        sibs = [d for d in docs.values() if d["id"] not in have and _kb_series_key(d["title"], d["path"]) in keys]
        ranked += _kb_dedupe(sorted(sibs, key=_kb_body_rank))
    # when the question names a project/series, keep that series (plus the projects index) instead of unrelated docs
    named_keys = {k for k in (_kb_series_key(d["title"], d["path"]) for d in ranked)
                  if k and any(w in k.split() for w in words if len(w) >= 4 and w not in KB_GENERIC_WORDS)}
    if named_keys:
        same = [d for d in ranked if _kb_series_key(d["title"], d["path"]) in named_keys or "lore index" in (d["title"] or "").lower()]
        ranked = same or ranked
    return _kb_dedupe_content(ranked[:40])[:limit_hits]


def _kb_render_docs(docs, total_cap, per_doc_cap, start_offset=0):
    """Concatenate full document bodies (primary canon first) within the budgets. Returns (text, stats)."""
    out, used, read = [], 0, []
    for d in docs:
        room = min(per_doc_cap, total_cap - used)
        if room < 1500:
            break
        full = kb_full_text(d["id"])
        if not full or not full["text"].strip():
            continue
        body = full["text"]
        if start_offset:
            body = body[start_offset:]
        cut = len(body) > room
        piece = body[:room]
        if cut:
            nl = piece.rfind("\n")
            piece = piece[:nl] if nl > room * 0.8 else piece
        head = "\n\n===== #%d %s (%d chars%s) =====\n" % (full["id"], full["title"], len(full["text"]),
                                                        ", continued from char %d" % start_offset if start_offset else "")
        tail = "\n[... %d more chars in this document; call kb_read_doc with doc=%d and offset=%d to continue ...]" % (
            len(body) - len(piece), full["id"], start_offset + len(piece)) if cut else ""
        out.append(head + piece + tail)
        used += len(piece)
        read.append({"id": full["id"], "title": full["title"], "chars": len(piece), "doc_chars": len(full["text"]), "truncated": cut})
    return "".join(out).strip(), {"docs": read, "chars": used}


def kb_search_wide(query):
    docs = kb_find_docs(query)
    if not docs:
        return {"wide": True, "docs": [], "chars": 0, "text": ""}
    docs = sorted(docs[:KB_TURBO_SEARCH_DOCS], key=_kb_body_rank)
    text, st = _kb_render_docs(docs, KB_TURBO_SEARCH_CHARS, KB_TURBO_DOC_CHARS)
    return {"wide": True, "query": query, "docs": st["docs"], "chars": st["chars"], "text": text}


def kb_read_doc(doc, wide=True, offset=0):
    """Read full KB document(s) by id, title, or series/project name (e.g. 'Shokan no Shomei' reads every bible of that series)."""
    doc = str(doc or "").strip()
    try:
        offset = max(0, int(offset or 0))
    except (TypeError, ValueError):
        offset = 0
    docs = []
    ids = [int(x) for x in re.findall(r"#?(\d+)", doc)] if re.fullmatch(r"[\s,#\d]+", doc or "x") else []
    all_docs = {d["id"]: d for d in _kb_all_docs()}
    if ids:
        docs = [all_docs[i] for i in ids if i in all_docs]
    elif doc:
        nd = _kb_norm_title(doc)
        exact = [d for d in all_docs.values() if _kb_norm_title(d["title"]) == nd]
        series = [d for d in all_docs.values() if _kb_series_key(d["title"], d["path"]) == nd]
        partial = [d for d in all_docs.values() if nd and (nd in _kb_norm_title(d["title"]) or nd in _kb_series_key(d["title"], d["path"]))]
        docs = _kb_dedupe(sorted(series or partial or exact, key=_kb_body_rank))
        if exact and not series:
            docs = _kb_dedupe(exact) + [d for d in docs if _kb_norm_title(d["title"]) != nd]
        if not docs:
            docs = kb_find_docs(doc)
    docs = _kb_dedupe_content(docs)
    if not docs:
        return {"wide": wide, "docs": [], "chars": 0, "text": "", "requested": doc}
    total = KB_TURBO_READ_CHARS if wide else KB_LOCAL_READ_CHARS
    per = KB_TURBO_READ_CHARS if wide else KB_LOCAL_READ_CHARS
    text, st = _kb_render_docs(docs[:KB_TURBO_SEARCH_DOCS], total, per, offset)
    return {"wide": wide, "requested": doc, "docs": st["docs"], "chars": st["chars"], "text": text,
            "available": [{"id": d["id"], "title": d["title"]} for d in docs]}


KB_STORY_RE = re.compile(r"\b(story|stories|lore|bibles?|characters?|plot|vilthrani|shokan|shoukan|shomei|fallhaven|cinemaster|"
                         r"comics?|worldbuilding|my (docs?|documents?|notes|projects?|writing))\b", re.I)


def kb_turbo_preread(text):
    """Turbo only: when __OWNER__ asks about a story/lore/project, load the matching documents' bodies up front."""
    if not KB_STORY_RE.search(text or ""):
        return None
    docs = kb_find_docs(text)
    words = [w for w in re.findall(r"\w+", str(text or "").lower()) if w not in STOPWORDS and len(w) > 2]
    # keep docs that share a distinctive word with the question in title/series (avoid unrelated filler)
    named = [d for d in docs if any(w in (_kb_norm_title(d["title"]) + " " + _kb_series_key(d["title"], d["path"])) for w in words
                                   if w not in ("story", "stories", "lore", "bible", "bibles", "character", "characters", "plot", "comic", "comics"))]
    docs = named or []
    if not docs:
        return None
    docs = sorted(docs[:KB_TURBO_SEARCH_DOCS], key=_kb_body_rank)
    body, st = _kb_render_docs(docs, KB_TURBO_PREREAD_CHARS, KB_TURBO_READ_CHARS)
    if not body:
        return None
    block = (KB_WIDE_MARK + "\nGracie pre-loaded the full text of the matching Knowledge Base documents below "
             "(%d docs, %d chars). Answer from the actual story content: plot, characters, setting, arcs and themes. "
             "Do not stop at titles, cover notes or link lists. Use kb_read_doc to continue a truncated document or read another one.\n"
             % (len(st["docs"]), st["chars"]) + body + "\n" + KB_WIDE_END)
    return {"block": block, "docs": st["docs"], "chars": st["chars"]}


def kb_get(kid):
    with db() as c:
        r = c.execute("SELECT * FROM knowledge WHERE id=?", (int(kid),)).fetchone()
        if not r:
            raise KeyError("knowledge note not found")
        return dict(r)


def kb_delete(kid):
    with db() as c:
        r = c.execute("SELECT id, title, source FROM knowledge WHERE id=?", (int(kid),)).fetchone()
        if not r:
            raise KeyError("knowledge note not found")
        c.execute("DELETE FROM knowledge WHERE id=?", (int(kid),))
        return dict(r)


def kb_stats():
    with db() as c:
        rows = c.execute("SELECT source, COUNT(*) AS n FROM knowledge GROUP BY source").fetchall()
        ch = c.execute("SELECT COUNT(*) AS n, COUNT(DISTINCT kid) AS d FROM knowledge_chunks").fetchone()
    by = {r["source"]: r["n"] for r in rows}
    return {"total": sum(by.values()), "by_source": by, "chunks": ch["n"], "chunked_docs": ch["d"]}


def _docx_text(path):
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8", "replace")
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"<w:tab/>", "\t", xml)
    return html.unescape(re.sub(r"<[^>]+>", "", xml))


def _doc_text(path, ext):
    if ext in (".txt", ".md", ".csv", ".json"):
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            t = f.read(KB_READ_CAP + 4 * 1024 ** 2)
        return KB_DATA_URI_RE.sub("[embedded image]", t)[:KB_READ_CAP]
    if ext == ".pdf":
        rc, out, err = run(["pdftotext", "-q", "-l", str(KB_PDF_PAGES), "-enc", "UTF-8", path, "-"], 60)
        if rc != 0:
            raise RuntimeError("pdftotext failed")
        return out
    if ext == ".docx":
        return _docx_text(path)
    return ""


def kb_index_usb():
    """Index .txt/.md/.pdf/.docx from the USB files and Lore Bibles into the knowledge base (unchanged files are skipped)."""
    if not KB_LOCK.acquire(blocking=False):
        raise RuntimeError("an index run is already in progress")
    t0 = time.time()
    st = {"scanned": 0, "indexed": 0, "updated": 0, "unchanged": 0, "skipped": 0, "removed": 0, "chunks": 0, "errors": [], "skipped_files": []}
    try:
        with db() as c:
            known = {r["path"]: r["updated_at"] for r in c.execute("SELECT path, updated_at FROM knowledge WHERE source='usb-doc' AND path IS NOT NULL")}
            # v2.3.2: docs truncated at KB_TEXT_CAP before chunking existed get re-read once so their full text is chunked
            for r in c.execute("SELECT k.path FROM knowledge k WHERE k.source='usb-doc' AND k.path IS NOT NULL AND length(k.content)=? "
                               "AND NOT EXISTS (SELECT 1 FROM knowledge_chunks ch WHERE ch.kid=k.id)", (KB_TEXT_CAP,)):
                known[r["path"]] = None
        seen = set()
        for root, kind in KB_ROOTS:
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d not in KB_SKIP_DIRS
                                                     and not d.startswith(KB_SKIP_DIR_PREFIXES))
                extra_ok = any(os.path.realpath(dirpath).startswith(os.path.realpath(x)) for x in KB_EXTRA_EXT_DIRS)
                for fn in sorted(filenames):
                    ext = os.path.splitext(fn)[1].lower()
                    if fn.startswith(".") or fn in ("Thumbs.db",) or not (ext in KB_EXT or (extra_ok and ext == ".json")):
                        continue
                    full = os.path.join(dirpath, fn)
                    st["scanned"] += 1
                    if len(seen) >= KB_MAX_DOCS:
                        st["skipped"] += 1
                        continue
                    try:
                        s = os.stat(full)
                    except OSError:
                        continue
                    if s.st_size > KB_MAX_FILE[ext]:
                        st["skipped"] += 1
                        st["skipped_files"].append("%s (%s, too large)" % (os.path.relpath(full, root), human(s.st_size)))
                        continue
                    if ext == ".docx":   # v2.3.9: password-protected Office files are OLE containers, not zip -> skip quietly
                        try:
                            with open(full, "rb") as fh:
                                ole = fh.read(8) == _KB_OLE_MAGIC
                        except OSError:
                            ole = False
                        if ole:
                            seen.add(full)
                            st["skipped"] += 1
                            st["skipped_files"].append(os.path.relpath(full, root) + " (password-protected, not indexable)")
                            continue
                    seen.add(full)
                    mtime = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(s.st_mtime))
                    if known.get(full) == mtime:
                        st["unchanged"] += 1
                        continue
                    try:
                        text = re.sub(r"[ \t]+", " ", _doc_text(full, ext)).strip()
                        text = re.sub(r"\n{3,}", "\n\n", text)
                        if len(text) < 20:
                            st["skipped"] += 1
                            st["skipped_files"].append(os.path.relpath(full, root) + " (no extractable text)")
                            continue
                        rel = os.path.relpath(dirpath, root)
                        tags = [kind, ext.lstrip(".")] + ([] if rel == "." else [rel.split(os.sep)[0].lower()])
                        if os.path.realpath(full).startswith(os.path.realpath(GDRIVE_DIR) + os.sep):
                            tags.append("google-drive")
                        title = os.path.splitext(fn)[0]
                        r = kb_save(title, text[:KB_TEXT_CAP], ",".join(tags), "usb-doc", full)
                        st["chunks"] += kb_set_chunks(r["id"], text)
                        with db() as c:
                            c.execute("UPDATE knowledge SET updated_at=? WHERE id=?", (mtime, r["id"]))
                        st["updated" if r["updated"] else "indexed"] += 1
                    except Exception as e:  # noqa: BLE001
                        st["errors"].append("%s: %s" % (fn, str(e)[:120]))
        gone = [p for p in known if (p not in seen and not os.path.exists(p)) or kb_excluded_path(p)]
        if gone:
            with db() as c:
                for p in gone:
                    c.execute("DELETE FROM knowledge WHERE path=? AND source='usb-doc'", (p,))
            st["removed"] = len(gone)
        st["seconds"] = round(time.time() - t0, 1)
        st["kb"] = kb_stats()
        st["skipped_files"] = st["skipped_files"][:20]
        return st
    finally:
        KB_LOCK.release()


# ----------------------------------------------------------------------------- v2.0 Phase 1: native tool-calling agent

def _fn(name, desc, props=None, req=None):
    return {"type": "function", "function": {"name": name, "description": desc,
            "parameters": {"type": "object", "properties": props or {}, "required": req or []}}}


AGENT_TOOLS = [
    _fn("get_vitals", "Live Pi hardware: CPU temperature, throttling, load, RAM, swap, SD and USB free space. Does NOT include app status."),
    _fn("get_apps", "Live up/down status of __OWNER__'s 5 apps (Immich, Jellyfin, Vaultwarden, Home Assistant, AdGuard Home). Use when asked if apps are up."),
    _fn("get_container_logs", "Read the most recent log lines of one Docker container.",
        {"container": {"type": "string", "description": "exact container name, e.g. jellyfin, immich_server, homeassistant, adguardhome, vaultwarden"},
         "lines": {"type": "integer", "description": "how many lines (default 30)"}}, ["container"]),
    _fn("restart_container", "Restart one Docker container. ONLY use when __OWNER__ explicitly asks to restart it.",
        {"container": {"type": "string", "description": "exact container name"}}, ["container"]),
    _fn("list_files", "List a folder on the Pi's USB storage.",
        {"root": {"type": "string", "enum": ["usb-files", "media", "lore-bibles"], "description": "usb-files (USB Files), media, or lore-bibles"},
         "path": {"type": "string", "description": "sub-folder inside the root, empty for the top"}}, ["root"]),
    _fn("get_maid_status", "Maid Bot (auto file sorter) status, waiting files, and recent moves."),
    _fn("get_tailnet", "Tailscale devices on __OWNER__'s tailnet (online/offline) and the Taildrop queue."),
    _fn("web_search", "Search the public web for current information, docs, or facts you are unsure of. Returns titles, URLs and snippets.",
        {"query": {"type": "string", "description": "search query"}}, ["query"]),
    _fn("fetch_page", "Read the text of one public web page (for example a URL from web_search results).",
        {"url": {"type": "string", "description": "full http(s) URL"}}, ["url"]),
    _fn("kb_search", "Search __OWNER__'s local knowledge base (his saved study notes, learned facts, lore bibles, USB docs). Always use this when he says knowledge base, KB, or my notes.",
        {"query": {"type": "string", "description": "keywords to search for"}}, ["query"]),
    _fn("kb_read_doc", "Read the FULL text of __OWNER__'s knowledge-base documents end to end: one document by id or title, or every "
        "document of a series/project by name (e.g. 'Shokan no Shomei' or 'Vilthrani' returns all of that project's story bibles, "
        "primary canon first). In Turbo mode this returns up to ~220,000 characters. Use it whenever __OWNER__ asks about one of his "
        "stories, lore bibles, characters, plots, projects or documents, so you read the actual body instead of a title or link snippet.",
        {"doc": {"type": "string", "description": "document id (e.g. '22'), document title, or series/project name"},
         "offset": {"type": "integer", "description": "optional character offset to continue a long document that was truncated"}}, ["doc"]),
    _fn("search_media", "Search YouTube for a song or video and rank the results so official artist / original creator (OP) uploads "
        "(artist '- Topic' channels, VEVO, the verified artist or creator channel) come before lyrics videos, re-uploads, slowed/sped-up "
        "edits, covers and reactions. Use when __OWNER__ wants to see options before downloading.",
        {"query": {"type": "string", "description": "song/video name, e.g. 'Kendrick Lamar luther', or a direct link"},
         "kind": {"type": "string", "enum": ["audio", "video"], "description": "audio for songs/music (default), video for videos"},
         "artist": {"type": "string", "description": "optional artist or creator name if known"}}, ["query"]),
    _fn("download_media", "Download a song (audio, saved tagged into the Jellyfin music library) or a video (saved into the Jellyfin "
        "movies folder) with yt-dlp. Give a direct link, or a name to search: Gracie picks the official artist / OP upload. Audio gets "
        "Title, Artist, Album, Year, Track and cover art from MusicBrainz + Cover Art Archive. Runs in the background and returns a job id.",
        {"target": {"type": "string", "description": "direct http(s) link, or the song/video name to search for"},
         "kind": {"type": "string", "enum": ["audio", "video"], "description": "audio for songs/music (default), video for videos"},
         "artist": {"type": "string", "description": "optional artist or creator name"},
         "album": {"type": "string", "description": "optional album name to force into the tags"},
         "year": {"type": "string", "description": "optional release year to force into the tags"}}, ["target"]),
    _fn("download_status", "Check media downloads: progress of active jobs and recent finished/failed ones, with the saved file path, "
        "embedded tags (title, artist, album, year) and where the metadata came from.",
        {"job_id": {"type": "integer", "description": "optional download job id; omit for recent downloads"}}),
    _fn("kb_save", "Save a verified fact or study note to the knowledge base so you remember it later. Use when __OWNER__ asks you to save/learn something.",
        {"title": {"type": "string"}, "content": {"type": "string"}, "tags": {"type": "string", "description": "comma separated"}}, ["title", "content"]),
    _fn("memory_save", "Save a lasting personal fact or preference about __OWNER__ (only when he shares one or asks you to remember it).",
        {"content": {"type": "string"}}, ["content"]),
    _fn("search_past_chats", "Search __OWNER__'s earlier Gracie chat messages (never NSFW chats) to recall something discussed previously.",
        {"query": {"type": "string", "description": "keywords or phrase to look for in past chats"}}, ["query"]),
    _fn("get_work_schedule", "Read __OWNER__'s saved work schedule (shifts, days off, coworkers on shift, store number, weekly hours). "
        "Use whenever he asks when he works, who he works with, if he is off on a day, or how many hours he has this week.",
        {"week": {"type": "string", "description": "'current' (default), 'next', 'all', or a YYYY-MM-DD date"},
         "day": {"type": "string", "description": "optional day filter: 'today', 'tomorrow', 'Mon'-'Sun', or YYYY-MM-DD"}}, []),
    _fn("routines", "__OWNER__'s scheduled routines (health check, KB re-index, study quiz, lore sync): list them with last results, or run one now when he asks.",
        {"action": {"type": "string", "enum": ["list", "run"], "description": "list (default) or run"},
         "name": {"type": "string", "description": "routine name to run, e.g. Morning Pi Health"}}, []),
]
SAVE_SKILL_TOOL = _fn("save_skill", "Save a reusable playbook (skill) the user is teaching you, so you follow it next time.",
                      {"name": {"type": "string", "description": "short skill name"},
                       "triggers": {"type": "string", "description": "comma separated keywords that should activate it"},
                       "instructions": {"type": "string", "description": "short step-by-step playbook"},
                       "tools_hint": {"type": "string", "description": "optional comma separated tool names"}},
                      ["name", "triggers", "instructions"])
AGENT_NAMES = {t["function"]["name"] for t in AGENT_TOOLS + [SAVE_SKILL_TOOL]}


def _fill_owner(o):
    if isinstance(o, str):
        return o.replace("__OWNER__", OWNER).replace("__DEVICE__", DEVICE)
    if isinstance(o, list):
        return [_fill_owner(x) for x in o]
    if isinstance(o, dict):
        return {k: _fill_owner(v) for k, v in o.items()}
    return o


GRACIE_CORE = _fill_owner(GRACIE_CORE)
BASE_PERSONA = _fill_owner(BASE_PERSONA)
AGENT_PERSONA = _fill_owner(AGENT_PERSONA)
NSFW_PERSONA = _fill_owner(NSFW_PERSONA)
SEED_MEMORIES = _fill_owner(SEED_MEMORIES)
AGENT_TOOLS = _fill_owner(AGENT_TOOLS)
AGENT_PERM = {"search_media": "web_access", "download_media": "web_access", "download_status": None,"get_vitals": "pi_vitals", "get_tailnet": "pi_vitals", "get_apps": "docker_inspect",
              "get_container_logs": "docker_inspect", "restart_container": "docker_restart",
              "list_files": "usb_and_maidbot", "get_maid_status": "usb_and_maidbot",
              "web_search": "web_access", "fetch_page": "web_access",
              "kb_search": "knowledge", "kb_read_doc": "knowledge", "kb_save": "knowledge", "memory_save": "memory_write",
              "routines": "routines", "save_skill": "skills", "get_work_schedule": None}
MAX_TOOL_ROUNDS = 3
AGENT_HISTORY_TURNS = 4
TURBO_HISTORY_MESSAGES = 28
RESTART_ASK_RE = re.compile(r"\b(restart|reboot|bounce|relaunch)\b", re.I)


def _arg(a, *names, default=""):
    for n in names:
        v = a.get(n)
        if v not in (None, ""):
            return v
    return default


def run_agent_tool(name, args, settings, user_text, conversation_id=None):
    args = args if isinstance(args, dict) else {}
    if name not in AGENT_NAMES:
        return {"name": name, "args": args, "ok": False, "error": "unknown tool"}
    perm = AGENT_PERM.get(name)
    if perm and not settings.get("perm_" + perm, True):
        return {"name": name, "args": args, "ok": False, "blocked": True,
                "error": "%s has turned off the '%s' permission in Settings" % (OWNER, perm)}
    if name == "restart_container" and not RESTART_ASK_RE.search(user_text or ""):
        return {"name": name, "args": args, "ok": False, "blocked": True,
                "error": "not restarted: %s did not explicitly ask for a restart" % OWNER}
    try:
        if name == "get_vitals":
            data = get_pi_vitals()
        elif name == "get_apps":
            data = get_apps()
        elif name == "get_container_logs":
            data = get_container_logs(str(_arg(args, "container", "name")), int(_arg(args, "lines", default=30) or 30))
        elif name == "restart_container":
            data = restart_container(str(_arg(args, "container", "name")))
        elif name == "list_files":
            root = str(_arg(args, "root", default="usb-files"))
            root = {"usb": "usb-files", "files": "usb-files", "usb files": "usb-files", "lore": "lore-bibles",
                    "lore bibles": "lore-bibles"}.get(root.lower(), root)
            data = list_files(root, str(_arg(args, "path", default="")))
        elif name == "get_maid_status":
            data = get_maid_bot_status()
        elif name == "get_tailnet":
            data = get_tailnet_status()
        elif name == "web_search":
            data = web_search(str(_arg(args, "query", "q")), 5)
        elif name == "fetch_page":
            data = fetch_page(str(_arg(args, "url")), 5000)
        elif name == "kb_search":
            if brain_mode(settings) == "turbo":
                data = kb_search_wide(str(_arg(args, "query", "q")))
            else:
                data = kb_search(str(_arg(args, "query", "q")), 5)
        elif name == "kb_read_doc":
            data = kb_read_doc(str(_arg(args, "doc", "id", "title", "name", "query", "series")),
                               wide=brain_mode(settings) == "turbo", offset=_arg(args, "offset", default=0))
        elif name == "kb_save":
            data = kb_save(_arg(args, "title"), _arg(args, "content", "text"), _arg(args, "tags"), "learned")
        elif name == "memory_save":
            data = add_memory(str(_arg(args, "content", "fact")))
        elif name == "search_past_chats":
            if brain_mode(settings) == "nsfw":
                raise PermissionError("search_past_chats is disabled in NSFW mode")
            is_turbo = brain_mode(settings) == "turbo" and turbo_ready(settings)
            data = search_past_chats(
                str(_arg(args, "query", "q")),
                mode_kind="gabriel",
                exclude_cid=conversation_id,
                limit=8 if is_turbo else 4,
                snippet_chars=500 if is_turbo else 180,
                total_cap=4500 if is_turbo else 900,
            )
        elif name == "get_work_schedule":
            if brain_mode(settings) == "nsfw":
                raise PermissionError("get_work_schedule is disabled in NSFW mode")
            data = work_schedule_tool(str(_arg(args, "week", default="current")), str(_arg(args, "day", default="")))
        elif name == "routines":
            data = routines_tool(str(_arg(args, "action", default="list")), str(_arg(args, "name", "routine")), user_text)
        elif name == "search_media":
            sq = str(_arg(args, "query", "q", "target", "name"))
            if media_dl.is_url(sq) and not URL_RE.search(user_text or ""):
                sq = media_query_from_text(user_text) or sq
            data = media_dl.search_media(sq, str(_arg(args, "kind", "type", default="audio")),
                                         str(_arg(args, "artist", "creator", "channel")))
        elif name == "download_media":
            tgt = str(_arg(args, "target", "query", "url", "q", "name"))
            kind = str(_arg(args, "kind", "type", default="")) or ("video" if MEDIA_VIDEO_RE.search(user_text or "") else "audio")
            if media_dl.is_url(tgt) and not URL_RE.search(user_text or ""):
                # small local models sometimes invent a YouTube link: the user didn't give one, so search by his words instead
                tgt = media_query_from_text(user_text) or str(_arg(args, "artist", "creator"))
                if not tgt:
                    raise ValueError("please give the song or video name (no link was provided)")
            data = media_dl.download_media(tgt, kind, str(_arg(args, "artist", "creator")), str(_arg(args, "album")), str(_arg(args, "year")))
            data["queued_target"] = tgt
        elif name == "download_status":
            data = media_dl.download_status(_arg(args, "job_id", "id", default=None))
        elif name == "save_skill":
            data = skill_save_from_tool(args, user_text)
        return {"name": name, "args": args, "ok": True, "data": data}
    except Exception as e:  # noqa: BLE001
        return {"name": name, "args": args, "ok": False, "error": str(e)[:300]}


def media_query_from_text(text):
    t = URL_RE.sub(" ", text or "")
    t = re.sub(r"\b(please|can you|could you|pls|hey|gracie|gabriel|download|downloading|save|grab|get|find|search|look up|for me|me|"
               r"song|track|audio|video|mp3|as|into|my|jellyfin|library)\b", " ", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" .,!?\"'")[:200]


MEDIA_VIDEO_RE = re.compile(r"\b(video|videos|movie|clip|episode|film|mp4)\b", re.I)
MEDIA_DL_RE = re.compile(r"\b(download|downloading|save|grab|get)\b.*\b(song|track|music|audio|video|mp3|album|youtube|soundcloud|bandcamp|"
                         r"podcast|episode|clip)\b|\b(downloads?|download job)s?\b.*\b(status|progress|done|finished|going)\b|"
                         r"https?://\S*(youtu|soundcloud|bandcamp|vimeo)\S*", re.I)


RUN_ASK_RE = re.compile(r"\b(run|start|trigger|do|kick off|fire)\b", re.I)


def routines_tool(action, name, user_text):
    data = routines_list()
    if action != "run":
        return {"routines": data["routines"]}
    if not RUN_ASK_RE.search(user_text or ""):
        raise ValueError("not run: %s did not ask to run a routine" % OWNER)
    words = set(re.findall(r"\w+", (name or user_text or "").lower())) - STOPWORDS - {"routine", "run", "now"}
    best = max(data["routines"], key=lambda x: len(words & set(re.findall(r"\w+", x["name"].lower()))), default=None)
    if not best or not (words & set(re.findall(r"\w+", best["name"].lower()))):
        raise ValueError("no routine matches %r; routines: %s" % (name, ", ".join(x["name"] for x in data["routines"])))
    return {"run": submit_routine(best["id"], "chat").result(timeout=1500)}


def tool_text_for_model(r, settings=None):
    """Compact, exact tool output for the model (keeps the 4K context small)."""
    n, d = r["name"], r.get("data")
    if not r["ok"]:
        return "ERROR: " + str(r.get("error") or "failed")
    if n == "get_vitals":
        return compact_kv({"name": "get_pi_vitals", "ok": True, "data": d}, settings)
    if n == "get_apps":
        return compact_kv(r)
    if n == "get_maid_status":
        return compact_kv({"name": "get_maid_bot_status", "ok": True, "data": d})
    if n == "get_container_logs":
        return "last %d lines of %s:\n%s" % (d["count"], d["name"], "\n".join(x[:200] for x in d["lines"][-25:]))[:1800]
    if n == "restart_container":
        return "restarted %s in %ss; now: %s" % (d["name"], d["seconds"], d["status"])
    if n == "list_files":
        rows = ["%s/" % e["name"] if e["is_dir"] else "%s (%s)" % (e["name"], human(e["size"])) for e in d["entries"][:40]]
        return "%s/%s: %d items\n%s" % (d["root"], d["path"], d["count"], "\n".join(rows))
    if n == "get_tailnet":
        return "tailnet %s: %d of %d devices online\n%s" % (d["tailnet"], d["online"], d["total"], "\n".join(
            "%s (%s): %s" % (x["name"], x["os"], "online" if x["online"] else "offline") for x in d["peers"]))
    if n == "web_search":
        if not d["results"]:
            return "no web results (%s)" % "; ".join(d.get("errors") or [])
        return "\n".join("[%d] %s\n%s\n%s" % (i + 1, x["title"], x["url"], x["snippet"][:260]) for i, x in enumerate(d["results"]))
    if n == "fetch_page":
        return "PAGE %s\nTITLE: %s\n%s" % (d["url"], d["title"], d["text"][:2500])
    if n in ("kb_search", "kb_read_doc") and isinstance(d, dict) and d.get("wide"):
        if not d.get("text"):
            return "no matching knowledge documents" + (" for %r" % d["requested"] if d.get("requested") else "")
        lst = "; ".join("#%d %s (%d/%d chars)" % (x["id"], x["title"], x["chars"], x["doc_chars"]) for x in d["docs"])
        return "Knowledge Base full text: %d document(s), %d chars: %s\n%s" % (len(d["docs"]), d["chars"], lst, d["text"])
    if n == "kb_read_doc":
        return "no matching knowledge documents"
    if n == "kb_search":
        if not d:
            return "no matching knowledge notes"
        return "\n".join("#%d %s [%s]: %s" % (x["id"], x["title"], x["source"], re.sub(r"\s+", " ", x["snippet"] or "")[:300]) for x in d)
    if n == "kb_save":
        return "saved knowledge note #%d: %s" % (d["id"], d["title"])
    if n == "memory_save":
        return "saved memory #%d" % d["id"]
    if n == "get_work_schedule":
        return format_schedule_for_llm(d)
    if n == "search_past_chats":
        hits = d.get("results") or []
        if not hits:
            return "no matching past chat messages found"
        return "\n".join("[%s · %s · %s] %s" % (x.get("title") or "Chat", x.get("role"), (x.get("created_at") or "")[:10], x.get("snippet") or "") for x in hits)
    if n == "save_skill":
        return "%s skill '%s' (id %s). Triggers: %s" % ("updated" if d.get("updated") else "saved", d["name"], d["id"], d["triggers"])
    if n == "search_media":
        return "ranked %s results for %r%s:\n%s" % (d.get("kind"), d.get("query"), (" (artist guess: %s)" % d["artist_guess"]) if d.get("artist_guess") else "",
                                                  media_dl.search_text(d))
    if n == "download_media":
        return media_dl.job_text(d)
    if n == "download_status":
        return "\n".join(media_dl.job_text(j) for j in d["jobs"]) or "no downloads yet"
    if n == "routines":
        if d.get("run"):
            x = d["run"]
            return "ran %s (%s, %ss):\n%s" % (x["routine_name"], x["status"], x["seconds"], x["summary"][:1500])
        return "\n".join("%s [%s, %s, %s] last: %s %s" % (x["name"], x["schedule"], "on" if x["enabled"] else "off",
                          "push" if x["notify"] else "no push", x["last_run_at"] or "never",
                          re.sub(r"\s+", " ", (x["last_summary"] or ""))[:160]) for x in d["routines"])
    return json.dumps(d, default=str)[:1500]


def tool_summary(r):
    """Short human line for the UI tool card header."""
    n, d = r["name"], r.get("data")
    if not r["ok"]:
        return r.get("error") or "failed"
    if n == "web_search":
        return "%d results via %s" % (d["count"], d["engine"] or "none")
    if n == "fetch_page":
        return "%s (%d chars)" % (d["title"] or d["host"], d["chars"])
    if n in ("kb_search", "kb_read_doc") and isinstance(d, dict) and d.get("wide"):
        return "%d doc(s), %s chars read" % (len(d.get("docs") or []), format(d.get("chars") or 0, ","))
    if n == "kb_read_doc":
        return "document read"
    if n == "kb_search":
        return "%d notes" % len(d)
    if n == "save_skill":
        return ("updated" if d.get("updated") else "saved") + " skill: " + d["name"]
    if n == "search_media":
        return "%d ranked results" % len(d.get("candidates") or [])
    if n == "download_media":
        return "download #%s %s" % (d.get("id"), d.get("status"))
    if n == "download_status":
        return "%d download(s), %d active" % (len(d.get("jobs") or []), d.get("active") or 0)
    if n == "search_past_chats":
        return "%d match(es)" % len((d or {}).get("results") or [])
    if n == "get_work_schedule":
        scheds = (d or {}).get("schedules") or []
        if not scheds:
            return "no saved schedule"
        sc = scheds[0]
        n_shifts = sum(1 for x in (sc.get("shifts") or []) if x.get("status") == "scheduled")
        n_roster = len(sc.get("roster") or [])
        return "%s (%d shifts%s)" % (sc.get("week_start") or "schedule", n_shifts, (", %d staff" % n_roster) if n_roster else "")
    return "live data"


def build_agent_system(settings, mode=None):
    mode = mode or brain_mode(settings)
    base, extra = mode_persona(settings, mode)
    if mode != "nsfw" and get_temp_unit(settings) == "F":
        base = base.replace("under 70°C is normal, soft throttle ~80°C, hard limit 85°C",
                            "under 158°F (70°C) is normal, soft throttle ~176°F (80°C), hard limit 185°F (85°C)")
    parts = [base]
    if extra:
        parts.append(OWNER + ("'s custom instructions for this mode:\n" if mode == "nsfw" else "'s custom instructions:\n") + extra)
    if mode == "nsfw":   # Gabriel's memories stay with Gabriel
        return "\n\n".join(parts)
    mems = list_memories_db()
    if mems:
        parts.append("Your saved memories about " + OWNER + ":\n" + "\n".join("- " + m["content"] for m in reversed(mems))[:2500])
    return "\n\n".join(parts)


def _tool_calls_from_text(txt):
    """Small models sometimes print a tool call as JSON instead of using the native channel."""
    t = (txt or "").strip()
    t = re.sub(r"^~~~\w*|^```\w*|~~~$|```$", "", t).strip()
    if not t.startswith(("{", "[")):
        return None
    try:
        obj = json.loads(t)
    except ValueError:
        return None
    objs = obj if isinstance(obj, list) else [obj]
    calls = []
    for o in objs:
        if not isinstance(o, dict):
            return None
        fn = o.get("function") if isinstance(o.get("function"), dict) else o
        name = fn.get("name")
        args = fn.get("arguments", fn.get("parameters", {}))
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        if name not in AGENT_NAMES:
            return None
        calls.append({"function": {"name": name, "arguments": args if isinstance(args, dict) else {}}})
    return calls or None


def agent_round(messages, settings, use_tools=True, num_predict=None, tools=None):
    """One streamed /api/chat call. Yields ('delta', text) | ('calls', [..]) | ('stats', {...}) | ('held', text)."""
    payload = {"model": settings["model"], "messages": messages, "stream": True, "keep_alive": -1,
               "options": llm_options(settings, num_predict)}
    if use_tools:
        payload["tools"] = tools or AGENT_TOOLS
    req = urllib.request.Request(OLLAMA + "/api/chat", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
    held, holding, started, calls = "", None, False, []
    with LLM_LOCK:
        with urllib.request.urlopen(req, timeout=600) as resp:
            for raw in resp:
                if not raw.strip():
                    continue
                chunk = json.loads(raw.decode())
                if chunk.get("error"):
                    raise RuntimeError(chunk["error"])
                msg = chunk.get("message") or {}
                if msg.get("tool_calls"):
                    calls.extend(msg["tool_calls"])
                txt = msg.get("content", "")
                if txt:
                    if holding is None:
                        held += txt
                        s = held.lstrip()
                        if not s:
                            continue
                        holding = use_tools and s[0] in "{[~`"
                        if not holding:
                            yield ("delta", held)
                            held = ""
                    elif holding:
                        held += txt
                    else:
                        yield ("delta", txt)
                if chunk.get("done"):
                    ed = chunk.get("eval_duration") or 0
                    pd = chunk.get("prompt_eval_duration") or 0
                    yield ("stats", {"eval_count": chunk.get("eval_count"),
                                     "tok_per_s": round(chunk.get("eval_count", 0) / (ed / 1e9), 2) if ed else None,
                                     "prompt_tokens": chunk.get("prompt_eval_count"),
                                     "prompt_s": round(pd / 1e9, 1), "total_s": round((chunk.get("total_duration") or 0) / 1e9, 1),
                                     "load_s": round((chunk.get("load_duration") or 0) / 1e9, 1)})
    if not calls and held:
        parsed = _tool_calls_from_text(held)
        if parsed:
            calls = parsed
            held = ""
    if calls:
        yield ("calls", calls)
    if held:
        yield ("held", held)


QUICK = {
    "vitals": {"pi vitals", "check pi vitals", "check my pi vitals", "vitals", "show pi vitals", "pi vitals please"},
    "apps": {"check my apps", "apps", "my apps", "check apps", "check my apps please"},
    "usb": {"show my usb storage", "usb storage", "how much space is left on my usb drive", "how much space is left on my usb",
            "how much space is left on the usb drive", "usb space"},
    "maid": {"hows maid bot doing", "how is maid bot doing", "maid bot", "maid bot status", "how s maid bot doing"},
}


def quick_intent(text):
    t = re.sub(r"[^a-z0-9 ]+", "", (text or "").lower().replace("'", "").replace("\u2019", ""))
    t = re.sub(r"\s+", " ", t).strip()
    for k, phrases in QUICK.items():
        if t in phrases:
            return k
    return None


def memory_shortcut(text):
    m = re.match(r"^\s*(?:please\s+|hey\s+)?(?:(?:gracie|gabriel)[,:]?\s+)?(?:please\s+)?remember(?:\s+that)?[:,]?\s+(.+)$", text, re.I | re.S)
    if m and not re.match(r"^(what|when|if|how|why|who|me)\b", m.group(1).strip(), re.I):
        return ("remember_fact", {"content": m.group(1).strip().rstrip(".!")})
    m = re.match(r"^\s*(?:please\s+|hey\s+)?(?:(?:gracie|gabriel)[,:]?\s+)?(?:please\s+)?forget(?:\s+that|\s+about)?[:,]?\s+(.+)$", text, re.I | re.S)
    if m:
        return ("forget_fact", {"query": m.group(1).strip().rstrip(".!")})
    return None


KB_HINT_RE = re.compile(r"\b(knowledge ?base|my notes|study notes|\bkb\b|my lore|lore bibles?)", re.I)
URL_RE = re.compile(r"https?://\S+", re.I)
WEB_HINT_RE = re.compile(r"\b(search|look up|google|check) (the )?(web|internet|online)\b|\bsearch online\b|\bweb search\b", re.I)
APP_IDEA_RE = re.compile(r"\b(recommend\w*|suggest\w*|should i (add|install|try)|what (else|other)|ideas?|worth adding)\b.*\b(apps?|self-hosted|docker|containers?|services?|homelab)\b"
                         r"|\b(apps?|self-hosted|docker|homelab)\b.*\b(recommend\w*|suggest\w*|to add|worth adding)\b", re.I | re.S)


def agent_hints(text):
    """Quiet, explicit-intent hints appended to the current turn only (small models follow these reliably)."""
    h = []
    if SKILL_TEACH_RE.search(text):
        h.append("the user is teaching you a reusable playbook: call save_skill with a short name, comma separated trigger "
                 "keywords, and short step-by-step instructions, then confirm in one line.")
    if KB_HINT_RE.search(text):
        h.append("Use kb_search for this.")
    if URL_RE.search(text) and re.search(r"\b(fetch|open|read|get|load|visit|summari[sz]e|check)\b", text, re.I):
        h.append("Call fetch_page with that exact URL and report what it returns (even if a similar URL failed before).")
    if WEB_HINT_RE.search(text):
        h.append("Use web_search. If the question has two parts, run one separate web_search per part. Answer only from "
                 "the results and name the source sites.")
    if MEDIA_DL_RE.search(text):
        h.append("For media downloads: use download_media when the user asks to download a song/video (kind=video only if he wants the video), "
                 "search_media when he wants to see or compare options, download_status when he asks how a download is going. "
                 "Report the chosen source and whether it is the official artist/OP upload.")
    if APP_IDEA_RE.search(text):
        h.append(OWNER + " ALREADY HAS Immich, Jellyfin, Vaultwarden, Home Assistant, AdGuard Home, Maid Bot, Tailscale, Docker "
                 "and Ollama: do not list any of those. Suggest 3-5 NEW lightweight self-hosted apps with a one-line reason each.")
    return ("\n\n(" + " ".join(h) + ")") if h else ""


def _hist_user_text(m):
    """Earlier user turn as the model saw it: text + a short reminder of what was attached."""
    txt = m["content"]
    atts = m.get("attachments") or []
    if atts:
        txt += "\n[attached: " + ", ".join("%s %s" % (a.get("kind", "file"), a.get("name", "")) for a in atts[:4]) + "]"
    return txt


def agent_context(exclude_id, conversation_id=None, turbo=False):
    max_msgs = TURBO_HISTORY_MESSAGES if turbo else AGENT_HISTORY_TURNS * 2
    u_cap = 2000 if turbo else 600
    a_cap = 2400 if turbo else 500
    tool_cap = 1400 if turbo else 280
    total_cap = 24000 if turbo else 3800
    rows = [m for m in history(max_msgs + 8, conversation_id) if m["id"] != exclude_id]
    pairs = []
    for i, m in enumerate(rows):
        if m["role"] == "assistant" and i > 0 and rows[i - 1]["role"] == "user" and m["content"].strip():
            pairs.append({"role": "user", "content": _hist_user_text(rows[i - 1])[:u_cap]})
            content = m["content"][:a_cap]
            if m.get("tools_used"):
                names = ", ".join(sorted({t.get("name", "") for t in m["tools_used"]}))
                content = content[:tool_cap] + "\n[that reply used live tools (%s); its live values are now stale]" % names
            pairs.append({"role": "assistant", "content": content})
    out = pairs[-max_msgs:]
    while len(out) > 2 and sum(len(x["content"]) for x in out) > total_cap:
        out = out[2:]
    return out



# ----------------------------------------------------------------------------- v2.5.0: emotion-reactive mood tag parser

_MOOD_TAG_RE = re.compile(r"^\s*\[(?:mood|feel|state):([^\]\n]{1,140})\]\s*", re.I)


def _strength_to_level(strength):
    st = max(0, min(100, int(strength)))
    if st >= 75:
        return 3
    if st >= 50:
        return 2
    return 1


def _level_to_strength(mood, level):
    base = MOOD_META.get(mood, MOOD_META[DEFAULT_MOOD])["init"]
    if level == 3:
        return max(base, 86)
    if level == 2:
        return max(base, 62)
    return min(base, 42)


def _parse_mood_payload(payload):
    """Parse 'name', 'name:2', 'name:3|short reason', or 'name|3|reason'."""
    p = (payload or "").strip()
    if not p:
        return None, None, ""
    reason = ""
    if "|" in p:
        parts = [x.strip() for x in p.split("|")]
        head = parts[0]
        if len(parts) >= 3 and parts[1].isdigit():
            lvl_str = parts[1]
            reason = parts[2][:120]
            head = head + ":" + lvl_str
        else:
            reason = parts[1][:120]
    else:
        head = p
    lvl = None
    if ":" in head:
        m_part, l_part = head.split(":", 1)
        m_key = m_part.strip().lower()
        l_digits = re.sub(r"[^0-9]", "", l_part)
        if l_digits:
            lvl = max(1, min(3, int(l_digits[0])))
    else:
        m_key = head.strip().lower()
    if m_key not in ALLOWED_MOODS:
        return None, None, ""
    return m_key, lvl, reason


def get_conv_mood(cid):
    """Return current thread mood state dict with time-based homeostasis decay applied."""
    default = {"mood": DEFAULT_MOOD, "strength": 42, "level": 1, "reason": ""}
    if not cid:
        return default
    try:
        with db() as c:
            r = c.execute(
                "SELECT mood, mood_strength, mood_reason, mood_updated_at FROM conversations WHERE id=?",
                (cid,),
            ).fetchone()
        if not r:
            return default
        m = r["mood"] if r["mood"] in ALLOWED_MOODS else DEFAULT_MOOD
        st = int(r["mood_strength"]) if r["mood_strength"] is not None else MOOD_META[m]["init"]
        reason = (r["mood_reason"] or "").strip()
        upd = r["mood_updated_at"]
        if upd and m != DEFAULT_MOOD:
            try:
                dt = datetime.strptime(upd, "%Y-%m-%d %H:%M:%S")
                hrs = max(0.0, (datetime.now() - dt).total_seconds() / 3600.0)
                if hrs >= 0.5:
                    decay = int(hrs * MOOD_META[m]["decay"])
                    st = max(0, st - decay)
                    if st < 24:
                        m, st, reason = DEFAULT_MOOD, 42, ""
            except ValueError:
                pass
        return {"mood": m, "strength": st, "level": _strength_to_level(st), "reason": reason}
    except Exception:  # noqa: BLE001
        return default


def update_conv_mood(cid, new_mood, req_level=None, reason=""):
    """Apply xiyu-ai-style emotional inertia and persist thread mood in SQLite."""
    cur = get_conv_mood(cid)
    if new_mood not in ALLOWED_MOODS:
        return cur
    lvl = req_level if req_level in (1, 2, 3) else _strength_to_level(MOOD_META[new_mood]["init"])
    req_st = _level_to_strength(new_mood, lvl)
    cur_m, cur_st = cur["mood"], cur["strength"]
    if new_mood == cur_m:
        final_m = new_mood
        final_st = min(100, max(req_st, cur_st + 16))
        final_reason = reason or cur["reason"]
    elif cur_m == DEFAULT_MOOD or cur_st <= 36 or req_st >= cur_st:
        final_m = new_mood
        final_st = req_st
        final_reason = reason
    else:
        # Emotional inertia: hold current strong mood (e.g. pissed 3/3) and cool it down one step
        final_m = cur_m
        final_st = max(25, cur_st - 18)
        final_reason = reason or cur["reason"]
    final_lvl = _strength_to_level(final_st)
    if cid:
        try:
            with db() as c:
                c.execute(
                    "UPDATE conversations SET mood=?, mood_strength=?, mood_reason=?, "
                    "mood_updated_at=datetime('now','localtime') WHERE id=?",
                    (final_m, final_st, final_reason[:140], cid),
                )
        except Exception:  # noqa: BLE001
            pass
    return {"mood": final_m, "strength": final_st, "level": final_lvl, "reason": final_reason}


def mood_state_prompt(st):
    """Build compact live emotional-continuity block injected into system prompt before Gracie speaks."""
    m = st.get("mood") or DEFAULT_MOOD
    lvl = int(st.get("level") or 1)
    meta = MOOD_META.get(m, MOOD_META[DEFAULT_MOOD])
    lines = [
        "LIVE EMOTIONAL STATE (continuous from previous turns):",
        "- Current mood: %s (intensity %d/3) — %s" % (m, lvl, meta["cue"]),
    ]
    if st.get("reason"):
        lines.append("- Why you felt that way: %s" % st["reason"])
    if m == "pissed" and lvl >= 3:
        lines.append("- LANGUAGE OVERRIDE ACTIVE: You are furious (3/3). Reply COMPLETELY in natural, fiery Puerto Rican Spanish with NO English translation unless he genuinely apologizes and calms you down.")
    elif m in ("pissed", "annoyed", "hurt") and lvl >= 2:
        lines.append("- EMOTIONAL INERTIA: Do not instantly flip back to sweet/content over a lazy reply; he has to actually make it right.")
    return "\n".join(lines)


def mood_temperature(mood, mode, settings):
    """Dynamically adapt sampling temperature to Gracie's active mood while respecting mode bounds."""
    base_t = float(settings.get("temperature", 0.6))
    mt = MOOD_META.get(mood, MOOD_META[DEFAULT_MOOD])["temp"]
    blended = round((base_t * 0.35) + (mt * 0.65), 2)
    if mode == "nsfw":
        return max(blended, NSFW_TEMP_FLOOR)
    return max(0.35, min(1.0, blended))


def strip_mood_tag(text):
    """Defense-in-depth strip of any leading [mood:...]/[feel:...]/[state:...] tag from saved text."""
    t = text or ""
    m = _MOOD_TAG_RE.match(t)
    if m:
        t = t[m.end():]
    return t


class _MoodTagFilter:
    """Streaming prefix filter that extracts & strips [mood:<name>[:<1-3>][|<reason>]] across arbitrary chunk splits."""
    _PREFIXES = ("[mood:", "[feel:", "[state:")

    def __init__(self, enabled=True):
        self.enabled = enabled
        self.done = not enabled
        self.buf = ""
        self.mood = None
        self.level = None
        self.reason = ""
        self._trim_leading = False

    def feed(self, chunk):
        """Return (mood_or_None, visible_text_str)."""
        if not chunk:
            return None, ""
        if self.done:
            if self._trim_leading:
                chunk = chunk.lstrip(" \\t\\r\n")
                if not chunk:
                    return None, ""
                self._trim_leading = False
            return None, chunk
        self.buf += chunk
        stripped = self.buf.lstrip()
        if not stripped:
            if len(self.buf) > 16:
                self.done = True
                out, self.buf = self.buf, ""
                return None, out
            return None, ""
        if not stripped.startswith("["):
            self.done = True
            out, self.buf = self.buf, ""
            return None, out
        low = stripped.lower()
        matched_prefix = next((pf for pf in self._PREFIXES if low.startswith(pf)), None)
        if not matched_prefix:
            if any(pf.startswith(low) for pf in self._PREFIXES):
                return None, ""
            self.done = True
            out, self.buf = self.buf, ""
            return None, out
        close_idx = stripped.find("]")
        if close_idx == -1:
            if len(stripped) > 148 or "\n" in stripped:
                self.done = True
                out, self.buf = self.buf, ""
                return None, out
            return None, ""
        payload = stripped[len(matched_prefix):close_idx]
        rest = stripped[close_idx + 1:]
        self.buf = ""
        self.done = True
        if rest:
            rest = rest.lstrip(" \\t\\r\n")
        else:
            self._trim_leading = True
        m_key, lvl, reason = _parse_mood_payload(payload)
        if m_key:
            self.mood = m_key
            self.level = lvl
            self.reason = reason
            return m_key, rest
        return None, rest

    def flush(self):
        """Flush any remaining buffered text at end-of-turn (drops incomplete [mood:...] tags safely)."""
        if self.done or not self.buf:
            self.buf = ""
            return None, ""
        b = self.buf
        self.buf = ""
        self.done = True
        stripped = b.lstrip()
        low = stripped.lower()
        if any(low.startswith(pf) or pf.startswith(low) for pf in self._PREFIXES):
            return None, ""
        return None, b


def respond(text, conversation_id=None, attachments=None):
    """Generator of SSE-style events for one user turn (v2: fast paths + native tool-calling agent loop).
    v2.3: scoped to a chat thread; attachments are uploaded photos/documents."""
    settings = get_settings()
    text = (text or "").strip()[:4000]
    atts = resolve_attachments(attachments)
    if not text and not atts:
        yield {"type": "error", "error": "empty message"}
        return
    mode = brain_mode(settings)
    kind = "nsfw" if mode == "nsfw" else "gabriel"
    cid, forked = conversation_for_mode(resolve_conversation(conversation_id), kind)
    if mode == "nsfw":
        settings = mode_settings(settings)
    user_id = save_message("user", text, conversation_id=cid, attachments=atts)
    new_title = maybe_autotitle(cid, text, atts)
    yield {"type": "start", "user_id": user_id, "conversation_id": cid, "title": new_title, "mode": mode, "forked": forked}
    if forked:
        yield {"type": "notice", "text": "Started a separate chat for %s so Gracie and NSFW mode never share a conversation." % (
            "NSFW mode" if kind == "nsfw" else "Gracie")}
    imgs = [a for a in atts if a["kind"] == "image"]
    doc_block = attachment_context(atts) if atts else ""
    model_text = text
    if not model_text and atts:
        model_text = "What can you tell me about the attached photo?" if imgs and not doc_block else "Please read the attached file(s) and summarize the key points."
    answer, results, stats, saved = "", [], None, False
    mood_filter = _MoodTagFilter(enabled=True)
    detected_mood = None

    def tools_saved():
        out = [{"name": r["name"], "args": r["args"], "ok": r["ok"], "error": r.get("error"),
                "data": r.get("data"), "summary": r.get("short")} for r in results]
        for t in out:  # keep DB rows small
            if len(json.dumps(t["data"], default=str)) > 20000:
                t["data"] = {"truncated": True}
        return out or None

    try:
        quick, mem = (quick_intent(text), memory_shortcut(text)) if not atts and mode != "nsfw" else (None, None)
        if quick or mem:  # instant deterministic path (<0.5 s, no model)
            name, args = mem if mem else {"vitals": ("get_pi_vitals", {}), "apps": ("get_apps", {}),
                                          "usb": ("get_pi_vitals", {}), "maid": ("get_maid_bot_status", {})}[quick]
            yield {"type": "tool_start", "name": name, "args": args}
            r = dispatch(name, args, settings)
            r["summary"] = summarize(r, settings)
            if quick == "usb" and r["ok"]:
                r["summary"] = vitals_readout(r["data"], {"usb"}, settings)
            results.append(r)
            yield {"type": "tool", "result": r}
            answer = r["summary"]
            yield {"type": "delta", "text": answer}
            stats = {"mode": "instant"}
        else:
            cur_mood_state = get_conv_mood(cid)
            settings = dict(settings, temperature=mood_temperature(cur_mood_state["mood"], mode, settings))
            sysmsg = build_agent_system(settings, mode) + "\\n\n" + mood_state_prompt(cur_mood_state)
            engine = "turbo" if mode != "nsfw" and turbo_ready(settings) else "local"
            if engine == "turbo":
                sysmsg += ("\n\nRight now you are thinking with a cloud model (%s) through the optional Turbo Brain; "
                           "your tools still run live on %s." % (settings["turbo_model"], DEVICE))
            msgs = [{"role": "system", "content": sysmsg}] + agent_context(user_id, cid, turbo=(engine == "turbo"))
            # NSFW: tools only when the owner asks about their notes/lore (small models otherwise "search" instead of writing)
            turn_tools, extra, ctx = ((nsfw_tools() if KB_HINT_RE.search(text) else []) if mode == "nsfw" else turn_toolset(text, turbo=engine == "turbo")), [], None
            skill = match_skill(text) if mode != "nsfw" else None
            if skill:
                extra.append(skill_block(skill))
                yield {"type": "skill", "slug": skill["slug"], "name": skill["name"], "score": skill["score"],
                       "matched": skill["matched"], "ms": skill["ms"], "text": "Using skill: " + skill["name"]}
            if engine == "turbo" and mode != "nsfw":
                msgs[0]["content"] += TURBO_KB_PROMPT
            # v2.4.0: NEVER auto-inject KB snippets in NSFW mode (only explicit kb_search when user asks about notes/lore)
            if mode != "nsfw" and settings.get("auto_context", True) and not SKILL_TEACH_RE.search(text) and not doc_block:
                # teaching turns and turns with attached documents need no extra notes
                ctx = build_auto_context(text, with_memories=True, wide=engine == "turbo")
                if ctx and ctx["block"]:
                    extra.append(ctx["block"])
                    names = [d["title"] for d in ctx["docs"]] + (["%d memor%s" % (len(ctx["memories"]), "y" if len(ctx["memories"]) == 1 else "ies")] if ctx["memories"] else [])
                    yield {"type": "context", "docs": [d["title"] for d in ctx["docs"]], "memories": len(ctx["memories"]),
                           "ms": ctx["ms"], "chars": len(ctx["block"]), "text": "Loaded context: " + ", ".join(names)}
            hints = ("\n\n(Use kb_search for this.)" if KB_HINT_RE.search(text) else "") if mode == "nsfw" else agent_hints(text)
            kb_pre = None
            if engine == "turbo" and mode != "nsfw" and not doc_block and settings.get("perm_knowledge", True):
                try:
                    kb_pre = kb_turbo_preread(text)
                except Exception as e:  # noqa: BLE001
                    print("kb pre-read failed: %s" % e, flush=True)
                if kb_pre:
                    extra.append(kb_pre["block"])
                    yield {"type": "context", "docs": [d["title"] for d in kb_pre["docs"]], "memories": 0, "chars": kb_pre["chars"],
                           "text": "Read from Knowledge Base: " + ", ".join(d["title"] for d in kb_pre["docs"])}
                elif KB_STORY_RE.search(text) or KB_HINT_RE.search(text):
                    hints += "\n\n(Turbo: if this is about __OWNER__'s stories, lore, projects or documents, call kb_read_doc with the story/document name before answering.)"
            user_content = ("\n\n".join(extra) + "\n\n" if extra else "") + model_text + ("" if atts else hints)
            if doc_block:
                user_content += "\n\n" + doc_block + "\n\n(Use the attached file(s) above to answer.)"
            user_msg = {"role": "user", "content": user_content}
            if imgs:
                user_msg["_images"] = image_data_urls(imgs)
                user_content += "\n\n[%s attached %d photo%s. Describe and analyze what is visible, including any text.]" % (
                    OWNER, len(imgs), "s" if len(imgs) > 1 else "")
                user_msg["content"] = user_content
            msgs.append(user_msg)
            rounds = 0
            if imgs and engine != "turbo":
                note = ("Photos need Turbo Brain (Gemini can see images; the local %s model can't). "
                        "Switch to Turbo mode to have photos looked at." % settings["model"])
                if not doc_block and (not text or len(atts) == len(imgs)):
                    answer = note
                    yield {"type": "notice", "text": note}
                    yield {"type": "delta", "text": answer}
                    aid = save_message("assistant", answer, conversation_id=cid)
                    saved = True
                    yield {"type": "done", "id": aid, "stats": {"mode": "notice"}, "tools": [], "conversation_id": cid}
                    return
                yield {"type": "notice", "text": note}
            yield {"type": "engine", **engine_info(settings)} if engine == "turbo" else {"type": "engine", **engine_info(dict(settings, turbo_enabled=False))}
            while True:
                use_tools = rounds < MAX_TOOL_ROUNDS and bool(turn_tools)
                yield {"type": "thinking", "round": rounds + 1}
                calls, round_text = [], ""
                if engine == "turbo":
                    try:
                        for kind, val in turbo_round(msgs, settings, use_tools, tools=turn_tools):
                            if kind == "delta":
                                if not answer and not round_text and mood_filter.done:
                                    val = val.lstrip()
                                    if not val:
                                        continue
                                em_mood, clean_val = mood_filter.feed(val)
                                if em_mood:
                                    mst = update_conv_mood(cid, em_mood, mood_filter.level, mood_filter.reason)
                                    detected_mood = mst["mood"]
                                    yield {"type": "mood", "mood": mst["mood"], "level": mst["level"], "strength": mst["strength"]}
                                if not clean_val:
                                    continue
                                round_text += clean_val
                                answer += clean_val
                                yield {"type": "delta", "text": clean_val}
                            elif kind == "calls":
                                calls = val
                            elif kind == "stats":
                                stats = val
                    except TurboError as e:
                        why = _scrub(str(e))
                        print("turbo | fallback to local: %s" % why, flush=True)
                        engine = "local"
                        if kb_pre:   # v2.3.9: the wide Turbo KB read is far too big for the local model's context
                            for m in msgs:
                                if m.get("role") == "user" and KB_WIDE_MARK in (m.get("content") or ""):
                                    m["content"] = re.sub(re.escape(KB_WIDE_MARK) + r".*?" + re.escape(KB_WIDE_END) + r"\n*", "",
                                                          m["content"], flags=re.S)
                        note = "Cloud API unavailable — falling back to local %s" % settings["model"]
                        yield {"type": "notice", "text": note, "reason": why}
                        yield {"type": "engine", **engine_info(dict(settings, turbo_enabled=False)), "fallback": True}
                        if round_text.strip():
                            answer += "\n\n"
                            yield {"type": "delta", "text": "\n\n"}
                        else:
                            mood_filter = _MoodTagFilter(enabled=True)
                        calls, round_text = [], ""
                        stats = {"turbo_fallback": why}
                if engine == "local":
                    fb = stats.get("turbo_fallback") if isinstance(stats, dict) else None
                    gen = agent_round(msgs, settings, use_tools, tools=turn_tools)
                    try:
                        for kind, val in gen:
                            if kind == "delta":
                                if not answer and not round_text and mood_filter.done:
                                    val = val.lstrip()
                                em_mood, clean_val = mood_filter.feed(val)
                                if em_mood:
                                    mst = update_conv_mood(cid, em_mood, mood_filter.level, mood_filter.reason)
                                    detected_mood = mst["mood"]
                                    yield {"type": "mood", "mood": mst["mood"], "level": mst["level"], "strength": mst["strength"]}
                                if not clean_val:
                                    continue
                                round_text += clean_val
                                answer += clean_val
                                yield {"type": "delta", "text": clean_val}
                            elif kind == "held":
                                em_mood, clean_val = mood_filter.feed(val)
                                if em_mood:
                                    mst = update_conv_mood(cid, em_mood, mood_filter.level, mood_filter.reason)
                                    detected_mood = mst["mood"]
                                    yield {"type": "mood", "mood": mst["mood"], "level": mst["level"], "strength": mst["strength"]}
                                if not clean_val:
                                    continue
                                round_text += clean_val
                                answer += clean_val
                                yield {"type": "delta", "text": clean_val}
                            elif kind == "calls":
                                calls = val
                            elif kind == "stats":
                                stats = val
                    finally:
                        gen.close()
                    if fb and isinstance(stats, dict):
                        stats["turbo_fallback"] = fb
                if not calls:
                    break
                rounds += 1
                msgs.append({"role": "assistant", "content": round_text, "tool_calls": calls})
                if round_text.strip():
                    answer += "\n\n"
                    yield {"type": "delta", "text": "\n\n"}
                for call in calls[:4]:
                    fn = call.get("function") or {}
                    name, args = fn.get("name", ""), fn.get("arguments") or {}
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except ValueError:
                            args = {}
                    yield {"type": "tool_start", "name": name, "args": args, "round": rounds}
                    if mode == "nsfw" and name != "kb_search":
                        r = {"name": name, "args": args, "ok": False, "error": "NSFW mode can only search the knowledge base"}
                    else:
                        r = run_agent_tool(name, args, settings, text, conversation_id=cid)
                    r["short"] = tool_summary(r)
                    results.append(r)
                    yield {"type": "tool", "result": r, "round": rounds}
                    ttxt = tool_text_for_model(r, settings)
                    if engine == "local" and isinstance(r.get("data"), dict) and r["data"].get("wide"):
                        ttxt = ttxt[:1500]
                    msgs.append({"role": "tool", "tool_name": name, "content": ttxt})
            fl_mood, fl_txt = mood_filter.flush()
            if fl_mood:
                detected_mood = fl_mood
                yield {"type": "mood", "mood": fl_mood}
            if fl_txt:
                answer += fl_txt
                yield {"type": "delta", "text": fl_txt}
            web = [x for r in results if r["name"] == "web_search" and r["ok"] for x in r["data"]["results"][:2]]
            if web and not any(x["url"] in answer for x in web):
                src = "\n\n**Sources:** " + " · ".join("[%s](%s)" % (urlparse(x["url"]).netloc.replace("www.", ""), x["url"]) for x in web[:4])
                answer += src
                yield {"type": "delta", "text": src}
            if stats is not None:
                stats["tool_rounds"] = rounds
                stats["mode"] = "agent"
                stats["skill"] = skill["slug"] if skill else None
                stats["auto_context"] = [d["title"] for d in ctx["docs"]] if ctx and ctx.get("block") else []
                kb_docs = list(kb_pre["docs"]) if kb_pre and engine == "turbo" else []
                kb_chars = kb_pre["chars"] if kb_pre and engine == "turbo" else 0
                for rr in results:
                    dd = rr.get("data")
                    if rr.get("ok") and isinstance(dd, dict) and dd.get("wide"):
                        kb_docs += dd.get("docs") or []
                        kb_chars += dd.get("chars") or 0
                stats["kb_read"] = {"docs": [d["title"] for d in kb_docs], "doc_count": len(kb_docs), "chars": kb_chars}
                stats["engine"] = "nsfw" if mode == "nsfw" else engine
                stats["brain_mode"] = mode
                if detected_mood:
                    stats["mood"] = detected_mood
            if not answer.strip():
                answer = "_I couldn't put an answer together that time. Try asking a bit differently._"
                yield {"type": "delta", "text": answer}
        aid = save_message("assistant", strip_mood_tag(answer).strip(), tools_saved(), conversation_id=cid)
        saved = True
        yield {"type": "done", "id": aid, "stats": stats, "tools": [r["name"] for r in results], "conversation_id": cid, "mood": detected_mood}
    except GeneratorExit:
        raise
    except Exception as e:  # noqa: BLE001
        msg = ("\n\n" if answer else "") + "_My local brain (Ollama) didn't answer: %s_" % str(e)[:200]
        answer += msg
        yield {"type": "delta", "text": msg}
        aid = save_message("assistant", strip_mood_tag(answer).strip(), tools_saved(), conversation_id=cid)
        saved = True
        yield {"type": "done", "id": aid, "stats": stats, "tools": [r["name"] for r in results], "conversation_id": cid, "mood": detected_mood}
    finally:
        if not saved and answer.strip():  # client left mid-stream: keep what was already shown
            try:
                save_message("assistant", strip_mood_tag(answer).strip() + "\n\n_(reply interrupted)_", tools_saved(), conversation_id=cid)
            except Exception:  # noqa: BLE001
                pass


def warm_model(settings=None):
    settings = settings or get_settings()
    t0 = time.time()
    with LLM_LOCK:
        r = ollama_json("/api/generate", {"model": settings["model"], "prompt": "", "keep_alive": -1,
                                          "options": {"num_ctx": int(settings["num_ctx"]), "num_thread": NUM_THREAD}},
                        timeout=300)
    if r is None:
        raise RuntimeError("Ollama did not respond")
    return {"model": settings["model"], "seconds": round(time.time() - t0, 1),
            "load_s": round((r.get("load_duration") or 0) / 1e9, 1), "ollama": ollama_status()}


def ollama_runtime():
    rc, out, _ = run(["systemctl", "show", "ollama", "-p", "Environment", "-p", "ActiveState"], 5)
    env = {}
    for line in out.splitlines():
        if line.startswith("Environment="):
            for kv in line[len("Environment="):].split():
                if "=" in kv and kv.startswith("OLLAMA_"):
                    k, v = kv.split("=", 1)
                    env[k] = v
    ver = ollama_json("/api/version", timeout=5) or {}
    return {"version": ver.get("version"), "env": env, "num_thread": NUM_THREAD,
            "status": ollama_status(), "models": chat_models()}


def health():
    o = ollama_status()
    try:
        with db() as c:
            c.execute("SELECT 1")
        db_ok = True
    except Exception:  # noqa: BLE001
        db_ok = False
    try:
        kb = kb_stats()
    except Exception:  # noqa: BLE001
        kb = None
    s = get_settings()
    return {"ok": db_ok and o["reachable"], "version": VERSION, "db": db_ok, "ollama": o,
            "model": s["model"], "engine": engine_info(s), "brain_mode": brain_mode(s), "nsfw_model": s.get("nsfw_model"),
            "mode_label": BRAIN_MODES[brain_mode(s)], "knowledge": kb,
            "scheduler": {"last_tick": SCHED_STATE["last_tick"]}, "skills": skills_count(), "auto_context": bool(s.get("auto_context", True)), "temp_unit": get_temp_unit(s)}


def export_all():
    return {"exported_at": time.strftime("%Y-%m-%d %H:%M:%S %Z"), "gabriel_version": VERSION,
            "settings": get_settings(), "memories": list_memories_db(), "messages": history(100000, all_threads=True), "conversations": conversations_list(), "skills": skills_list(),
            "knowledge": kb_search("", 50, "learned") + kb_search("", 50, "web") + kb_search("", 50, "note") + kb_search("", 50, "handoff"),
            "schedules": list_work_schedules()}

# ----------------------------------------------------------------------------- v2.1: optional Turbo Brain (OpenAI-compatible cloud API)

TURBO_PRESETS = {
    "gemini": {"label": "Google Gemini (Free Tier)", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "model": GEMINI_DEFAULT_MODEL, "keys": "https://aistudio.google.com/apikey",
               "free_note": "no credit card needed for free tier"},
    "groq": {"label": "Groq (free tier)", "base_url": "https://api.groq.com/openai/v1", "model": "llama-3.3-70b-versatile",
             "keys": "https://console.groq.com/keys"},
    "openrouter": {"label": "OpenRouter", "base_url": "https://openrouter.ai/api/v1", "model": "google/gemini-2.5-flash",
                   "keys": "https://openrouter.ai/settings/keys"},
    "xai": {"label": "xAI (Grok)", "base_url": "https://api.x.ai/v1", "model": "grok-3-mini", "keys": "https://console.x.ai"},
    "openai": {"label": "OpenAI", "base_url": "https://api.openai.com/v1", "model": "gpt-4o-mini",
               "keys": "https://platform.openai.com/api-keys"},
    "custom": {"label": "Custom (OpenAI-compatible)", "base_url": "", "model": "", "keys": ""},
}
# v2.3.2: one-tap Gemini model presets (Settings -> Turbo Brain). Live-verified on a free-tier key Dec 20, 2026:
# HTTP 200 + tool calls via the OpenAI-compatible endpoint. Pro models returned 429 (no free-tier quota) so they are not listed.
TURBO_MODEL_PRESETS = [
    {"id": "fast", "label": "Fast \u00b7 Flash-Lite", "model": "gemini-flash-lite-latest", "note": "Everyday chat \u2014 fastest, default"},
    {"id": "coding", "label": "Coding \u00b7 3 Flash", "model": "gemini-3-flash-preview", "note": "Best verified coding model \u2014 fast, strong code + tools"},
    {"id": "deep", "label": "Deep \u00b7 3.5 Flash", "model": "gemini-3.5-flash", "note": "Deeper reasoning \u2014 slower replies (~15 s)"},
]
TURBO_KEY = "_turbo_api_key"          # '_' keys never leave the server (get_settings skips them)
TURBO_CONNECT_TIMEOUT = 45          # connect + per-read timeout (Gemini 2.5 thinks before the first byte)
TURBO_MODEL_RE = re.compile(r"^[A-Za-z0-9._:/@+-]{1,120}$")


def turbo_key():
    with db() as c:
        r = c.execute("SELECT value FROM settings WHERE key=?", (TURBO_KEY,)).fetchone()
    try:
        return json.loads(r["value"]) if r else ""
    except ValueError:
        return ""


def turbo_key_public():
    k = turbo_key()
    return {"turbo_api_key_set": bool(k), "turbo_api_key_hint": ("••••" + k[-4:]) if len(k) >= 8 else ("••••" if k else "")}


def set_turbo_key(value):
    with db() as c:
        if value:
            c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)", (TURBO_KEY, json.dumps(value)))
        else:
            c.execute("DELETE FROM settings WHERE key=?", (TURBO_KEY,))


def turbo_ready(settings):
    return bool(settings.get("turbo_enabled") and settings.get("turbo_base_url") and settings.get("turbo_model") and turbo_key())


def _scrub(text, key=None):
    t = str(text or "")
    key = key if key is not None else turbo_key()
    if key and len(key) >= 4:
        t = t.replace(key, "••••")
    return re.sub(r"(sk|gsk|xai|AIza)[-_A-Za-z0-9]{8,}", "••••", t)


class TurboError(Exception):
    pass


def _turbo_error(e):
    if isinstance(e, urllib.error.HTTPError):
        why = {400: "bad request (check the model name)", 401: "invalid API key", 403: "access denied for this key/model",
               404: "model or URL not found", 408: "timed out", 429: "rate limit or quota reached"}.get(e.code)
        try:
            body = e.read(2000).decode("utf-8", "replace").lower()
        except Exception:  # noqa: BLE001
            body = ""
        if e.code in (400, 401, 403) and ("api key" in body or "api_key" in body):
            why = "invalid API key"      # Gemini answers a bad key with HTTP 400 API_KEY_INVALID
        elif e.code == 404 and ("no longer available" in body or "not found" in body) and "model" in body:
            why = "this model is retired or not available for your key - pick a current model (Gemini: %s)" % GEMINI_DEFAULT_MODEL
        elif e.code == 503:
            why = "provider is overloaded right now (try again shortly)"
        return TurboError("HTTP %d%s" % (e.code, (" - " + why) if why else (" - provider error" if e.code >= 500 else "")))
    if isinstance(e, (socket.timeout, TimeoutError)):
        return TurboError("timed out")
    if isinstance(e, urllib.error.URLError):
        return TurboError("network error (%s)" % _scrub(getattr(e, "reason", e))[:80])
    return TurboError(_scrub(e)[:120] or e.__class__.__name__)


def _to_openai_messages(msgs):
    out, pending = [], []
    for m in msgs:
        role = m.get("role")
        if role == "assistant" and m.get("tool_calls"):
            calls, pending = [], []
            for i, c in enumerate(m["tool_calls"]):
                fn = c.get("function") or {}
                cid = c.get("id") or "call_%d_%d" % (len(out), i)
                args = fn.get("arguments") or {}
                oc = {"id": cid, "type": "function",
                      "function": {"name": fn.get("name", ""), "arguments": args if isinstance(args, str) else json.dumps(args)}}
                if isinstance(c.get("extra_content"), dict):
                    oc["extra_content"] = c["extra_content"]
                calls.append(oc)
                pending.append(cid)
            out.append({"role": "assistant", "content": m.get("content") or None, "tool_calls": calls})
        elif role == "tool":
            cid = pending.pop(0) if pending else "call_x"
            out.append({"role": "tool", "tool_call_id": cid, "content": m.get("content", "")})
        else:
            out.append({"role": role, "content": m.get("content", "")})
    return out


def _turbo_request(settings, payload, stream):
    key = turbo_key()
    if not key:
        raise TurboError("no API key saved")
    url = settings["turbo_base_url"].rstrip("/") + "/chat/completions"
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key, "User-Agent": "Gracie/" + VERSION,
               "Accept": "text/event-stream" if stream else "application/json"}
    if "openrouter.ai" in url:
        headers.update({"HTTP-Referer": "https://github.com/ispence2/gabriel-pi-agent", "X-Title": "Gracie"})
    body = json.dumps(payload).encode()
    for attempt in (1, 2):
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            return urllib.request.urlopen(req, timeout=TURBO_CONNECT_TIMEOUT)
        except urllib.error.HTTPError as e:
            if e.code == 503 and attempt == 1:   # Gemini "high demand" spikes are usually gone a moment later
                time.sleep(1.5)
                continue
            raise _turbo_error(e) from None
        except Exception as e:  # noqa: BLE001
            raise _turbo_error(e) from None


def _with_images(messages):
    """v2.3: turn user messages carrying photos into OpenAI-compatible multimodal content parts (Turbo Brain only)."""
    out = []
    for m in messages:
        if m.get("_images") and m.get("role") == "user":
            parts = [{"type": "text", "text": m.get("content") or ""}]
            parts += [{"type": "image_url", "image_url": {"url": u}} for u in m["_images"]]
            m = dict(m, content=parts)
        out.append(m)
    return out


def turbo_round(messages, settings, use_tools=True, num_predict=None, tools=None):
    """Same event protocol as agent_round, but via the cloud API (OpenAI-compatible SSE + native tools)."""
    payload = {"model": settings["turbo_model"], "messages": _to_openai_messages(_with_images(messages)), "stream": True,
               "temperature": float(settings.get("temperature", 0.6)), "max_tokens": max(1024, int(num_predict or 0))}
    _gemini_tune(payload, settings)
    if use_tools:
        payload["tools"] = turbo_tools(tools or AGENT_TOOLS)
        payload["tool_choice"] = "auto"
    t0 = time.time()
    resp = _turbo_request(settings, payload, True)
    calls, first, n_chunks = {}, None, 0
    try:
        with resp:
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    continue
                if isinstance(chunk, list):   # some providers wrap errors/chunks in a 1-item array
                    chunk = chunk[0] if chunk and isinstance(chunk[0], dict) else {}
                if not isinstance(chunk, dict):
                    continue
                if chunk.get("error"):
                    raise TurboError("provider error")
                for ch in chunk.get("choices") or []:
                    d = ch.get("delta") or {}
                    if d.get("content"):
                        first = first or time.time()
                        n_chunks += 1
                        yield ("delta", d["content"])
                    for tc in d.get("tool_calls") or []:
                        if isinstance(tc, dict):
                            _merge_tool_delta(calls, tc)
    except TurboError:
        raise
    except Exception as e:  # noqa: BLE001
        raise _turbo_error(e) from None
    out = []
    for i in sorted(calls):
        c = calls[i]
        try:
            args = json.loads(c["args"]) if c["args"].strip() else {}
        except ValueError:
            args = {}
        if c["name"]:
            call = {"id": c["id"] or "call_%d_%s" % (i, uuid.uuid4().hex[:8]),
                    "function": {"name": c["name"], "arguments": args if isinstance(args, dict) else {}}}
            if c.get("extra"):
                call["extra_content"] = c["extra"]
            out.append(call)
    yield ("stats", {"engine": "turbo", "model": settings["turbo_model"], "total_s": round(time.time() - t0, 1),
                     "first_token_s": round(first - t0, 1) if first else None, "chunks": n_chunks})
    if out:
        yield ("calls", out)


def turbo_complete(prompt, settings, max_tokens=600, system=None):
    msgs = [{"role": "system", "content": system or "You are Gracie, a warm, sleek personal AI companion and homelab assistant. Be accurate and concise."},
            {"role": "user", "content": prompt}]
    payload = {"model": settings["turbo_model"], "messages": msgs, "stream": False, "max_tokens": max_tokens,
               "temperature": float(settings.get("temperature", 0.6))}
    _gemini_tune(payload, settings)
    resp = _turbo_request(settings, payload, False)
    try:
        with resp:
            d = json.loads(resp.read().decode("utf-8", "replace"))
    except Exception as e:  # noqa: BLE001
        raise _turbo_error(e) from None
    try:
        return (d["choices"][0]["message"]["content"] or "").strip()
    except (KeyError, IndexError, TypeError):
        raise TurboError("unexpected reply from provider") from None


def turbo_test():
    s = get_settings()
    if not turbo_key():
        return {"ok": False, "error": "No API key saved yet - paste one and tap Save first."}
    if not s.get("turbo_base_url") or not s.get("turbo_model"):
        return {"ok": False, "error": "Set a Base URL and Model first."}
    t0 = time.time()
    try:
        reply = turbo_complete("Reply with exactly: OK", s, max_tokens=8, system="You are a connectivity test. Reply with exactly: OK")
        return {"ok": True, "model": s["turbo_model"], "base_url": s["turbo_base_url"], "latency_ms": int((time.time() - t0) * 1000),
                "reply": _scrub(reply)[:40]}
    except TurboError as e:
        return {"ok": False, "model": s["turbo_model"], "base_url": s["turbo_base_url"], "error": _scrub(str(e))}


def engine_info(settings=None):
    s = settings or get_settings()
    mode = brain_mode(s)
    base = {"mode": mode, "mode_label": BRAIN_MODES[mode]}
    if mode == "nsfw":
        m = s.get("nsfw_model") or NSFW_DEFAULT_MODEL
        return dict(base, engine="nsfw", label="NSFW · " + m, model=m)
    if turbo_ready(s):
        return dict(base, engine="turbo", label="Turbo · " + s["turbo_model"], model=s["turbo_model"])
    out = dict(base, engine="local", label="Local · " + s["model"], model=s["model"])
    if mode == "turbo":   # Turbo chosen but no key / URL yet: Gabriel answers locally
        out["turbo_missing"] = True
    return out


def nsfw_tools():
    """NSFW mode's only tool: knowledge-base search (lore, characters, story bibles)."""
    return [t for t in AGENT_TOOLS if t["function"]["name"] == "kb_search"]



# ----------------------------------------------------------------------------- v2.1: local routines + ntfy push alerts

ROUTINE_KINDS = {
    "system_health": "Pi health & backup check (CPU temp, RAM, SD/USB space, 5 apps, last nightly backup)",
    "kb_reindex": "Re-index USB docs and Lore Bibles into the knowledge base",
    "ai_prompt": "Ask Gracie a prompt and keep/push the answer",
    "lore_sync": "Pull Lore Bibles from Google Drive (rclone) and re-index",
}
SCHEDULE_RE = re.compile(r"^\s*(?:daily\s+([01]?\d|2[0-3]):([0-5]\d)|every\s+(\d{1,3})\s*([mh]))\s*$", re.I)
LORE_SYNC_SCRIPT = os.path.expanduser(os.environ.get("GABRIEL_LORE_SYNC", "~/homelab/scripts/sync_lore_rclone.sh"))
BACKUP_DIR = os.path.expanduser(os.environ.get("GABRIEL_BACKUP_DIR", "~/homelab/backups/nightly"))
DAILY_CATCHUP = timedelta(hours=6)     # a daily slot missed while Gabriel was down still runs if within 6 h
ROUTINE_POOL = ThreadPoolExecutor(max_workers=1)   # routines run one at a time, never on the chat thread
ROUTINE_BUSY = set()
ROUTINE_BUSY_LOCK = threading.Lock()
SCHED_STATE = {"started_at": None, "last_tick": None, "ticks": 0}
TS_FMT = "%Y-%m-%d %H:%M:%S"
STARTER_ROUTINES = [
    ("Nightly KB Re-Index", "kb_reindex", "daily 03:30", "", 0, 1),
    ("Morning Pi Health & Backup Check", "system_health", "daily 07:30", "", 1, 1),
    ("Daily CompTIA A+ Study Quiz", "ai_prompt", "daily 18:00",
     "Write 3 short multiple-choice CompTIA A+ V15 practice questions (mix Core 1 220-1201 and Core 2 220-1202; "
     "favor networking ports and hardware identification). Number them 1-3 with options A-D, then give an 'Answer key' "
     "line with the letter and a one-sentence reason for each. Keep it under 180 words. Do not call any tools.", 1, 0),
]


def now_local():
    return datetime.now().replace(microsecond=0)


def _parse_ts(s):
    try:
        return datetime.strptime(str(s)[:19], TS_FMT) if s else None
    except ValueError:
        return None


def parse_schedule(s):
    m = SCHEDULE_RE.match(str(s or ""))
    if not m:
        raise ValueError("schedule must look like 'daily 07:30', 'every 6h' or 'every 30m'")
    if m.group(1) is not None:
        return ("daily", int(m.group(1)), int(m.group(2)))
    n, unit = int(m.group(3)), m.group(4).lower()
    mins = n * 60 if unit == "h" else n
    if mins < 15 or mins > 7 * 24 * 60:
        raise ValueError("an 'every' schedule must be between 15m and 168h")
    return ("every", mins)


def normalize_schedule(s):
    p = parse_schedule(s)
    if p[0] == "daily":
        return "daily %02d:%02d" % (p[1], p[2])
    return ("every %dh" % (p[1] // 60)) if p[1] % 60 == 0 else ("every %dm" % p[1])


def routine_next_run(r, now=None):
    """Next time a routine should run. A value <= now means it is due."""
    now = now or now_local()
    p = parse_schedule(r["schedule"])
    ref = _parse_ts(r.get("last_run_at")) or _parse_ts(r.get("created_at")) or now
    if p[0] == "every":
        return ref + timedelta(minutes=p[1])
    last_slot = now.replace(hour=p[1], minute=p[2], second=0)
    if last_slot > now:
        last_slot -= timedelta(days=1)
    if last_slot > ref and now - last_slot <= DAILY_CATCHUP:
        return last_slot          # due now (on time, or catching up a slot missed while Gabriel was down)
    return last_slot + timedelta(days=1)


def routine_due(r, now=None):
    now = now or now_local()
    return routine_next_run(r, now) <= now


def _routine_row(r):
    d = dict(r)
    d["notify"], d["enabled"] = bool(d["notify"]), bool(d["enabled"])
    try:
        d["next_run"] = routine_next_run(d).strftime(TS_FMT) if d["enabled"] else None
    except ValueError:
        d["next_run"] = None
    with ROUTINE_BUSY_LOCK:
        d["running"] = d["id"] in ROUTINE_BUSY
    return d


def routines_list():
    with db() as c:
        rows = [_routine_row(r) for r in c.execute("SELECT * FROM routines ORDER BY id")]
        runs = [dict(r) for r in c.execute(
            "SELECT rr.*, r.name AS routine_name FROM routine_runs rr LEFT JOIN routines r ON r.id = rr.routine_id "
            "ORDER BY rr.id DESC LIMIT 20")]
    for x in runs:
        x["notified"] = bool(x["notified"])
    return {"routines": rows, "runs": runs, "kinds": ROUTINE_KINDS,
            "scheduler": dict(SCHED_STATE, tick_seconds=60, timezone=time.strftime("%Z"))}


def routine_get(rid):
    with db() as c:
        r = c.execute("SELECT * FROM routines WHERE id=?", (int(rid),)).fetchone()
    if not r:
        raise KeyError("routine not found")
    return _routine_row(r)


def _routine_clean(b, partial=False):
    out = {}
    if "name" in b or not partial:
        name = re.sub(r"\s+", " ", str(b.get("name") or "")).strip()[:80]
        if not name:
            raise ValueError("a routine needs a name")
        out["name"] = name
    if "kind" in b or not partial:
        if b.get("kind") not in ROUTINE_KINDS:
            raise ValueError("kind must be one of: " + ", ".join(ROUTINE_KINDS))
        out["kind"] = b["kind"]
    if "schedule" in b or not partial:
        out["schedule"] = normalize_schedule(b.get("schedule"))
    if "prompt" in b or not partial:
        out["prompt"] = str(b.get("prompt") or "").strip()[:2000]
    for k in ("notify", "enabled"):
        if k in b or not partial:
            out[k] = 1 if b.get(k, k == "enabled") else 0
    return out


def routine_create(b):
    d = _routine_clean(b if isinstance(b, dict) else {})
    if d["kind"] == "ai_prompt" and not d["prompt"]:
        raise ValueError("an AI prompt routine needs a prompt")
    with db() as c:
        cur = c.execute("INSERT INTO routines(name, kind, schedule, prompt, notify, enabled, created_at) VALUES(?,?,?,?,?,?,?)",
                        (d["name"], d["kind"], d["schedule"], d["prompt"], d["notify"], d["enabled"], now_local().strftime(TS_FMT)))
        rid = cur.lastrowid
    return routine_get(rid)


def routine_update(rid, b):
    routine_get(rid)
    d = _routine_clean(b if isinstance(b, dict) else {}, partial=True)
    if not d:
        raise ValueError("nothing to update")
    with db() as c:
        c.execute("UPDATE routines SET %s WHERE id=?" % ", ".join("%s=?" % k for k in d), list(d.values()) + [int(rid)])
    return routine_get(rid)


def routine_delete(rid):
    r = routine_get(rid)
    with db() as c:
        c.execute("DELETE FROM routine_runs WHERE routine_id=?", (int(rid),))
        c.execute("DELETE FROM routines WHERE id=?", (int(rid),))
    return {"id": r["id"], "name": r["name"]}


def _latest_backup():
    try:
        days = sorted((d for d in os.listdir(BACKUP_DIR) if re.match(r"^\d{4}-\d{2}-\d{2}$", d)), reverse=True)
    except OSError as e:
        return None, "backup folder not readable (%s)" % e.strerror
    for d in days:
        full = os.path.join(BACKUP_DIR, d)
        try:
            files = [os.path.join(full, f) for f in os.listdir(full)]
        except OSError:
            continue
        if files:
            newest = max(os.path.getmtime(f) for f in files)
            return {"folder": d, "files": len(files), "age_h": round((time.time() - newest) / 3600, 1),
                    "at": time.strftime("%a %H:%M", time.localtime(newest))}, None
    return None, "no nightly backups found"


def routine_system_health(r):
    v = get_pi_vitals()
    apps = (get_apps() or {}).get("apps") or []
    bk, bk_err = _latest_backup()
    warn = []
    t = v.get("cpu_temp_c")
    if t is not None and t >= 75:
        u = get_temp_unit()
        warn.append("CPU hot (%s)" % (("%.0f°F" % c_to_f(t)) if u == "F" else ("%.0f°C" % t)))
    if v.get("throttled") not in (None, "0x0"):
        warn.append("throttle flag %s" % v["throttled"])
    if (v.get("ram") or {}).get("available_gib", 99) < 0.7:
        warn.append("low RAM")
    for key, label in (("sd", "SD"), ("usb", "USB")):
        dk = v.get(key) or {}
        if not dk.get("mounted", True):
            warn.append("%s not mounted" % label)
        elif dk.get("percent", 0) >= 85:
            warn.append("%s %s%% full" % (label, dk.get("percent")))
    down = [a["name"] for a in apps if not a.get("up")]
    if down:
        warn.append("down: " + ", ".join(down))
    if bk is None:
        warn.append(bk_err)
    elif bk["age_h"] > 30:
        warn.append("last backup %.0fh old" % bk["age_h"])
    lines = [
        "CPU %s, throttled %s" % (("%.0f°C" % t) if t is not None else "?", v.get("throttled")),
        "RAM %.1f GiB free of %.1f" % ((v.get("ram") or {}).get("available_gib", 0), (v.get("ram") or {}).get("total_gib", 0)),
        "SD %.0f GiB free · USB %.0f GiB free" % ((v.get("sd") or {}).get("avail_gib", 0), (v.get("usb") or {}).get("avail_gib", 0)),
        "Apps %d/%d up" % (len(apps) - len(down), len(apps)),
        ("Backup %s (%s, %.0fh ago)" % (bk["folder"], bk["at"], bk["age_h"])) if bk else ("Backup: " + bk_err),
    ]
    head = ("⚠️ Needs a look: " + "; ".join(warn)) if warn else "✅ All normal"
    return ("warn" if warn else "ok"), head + "\n" + "\n".join(lines)


def routine_kb_reindex(r):
    st = kb_index_usb()
    s = "Indexed %d new, %d updated, %d unchanged, %d removed · knowledge base now %d docs (%.1fs)" % (
        st["indexed"], st["updated"], st["unchanged"], st["removed"], st["kb"]["total"], st["seconds"])
    if st["errors"]:
        return "warn", s + "\nErrors: " + "; ".join(st["errors"][:3])
    return "ok", s


def routine_lore_sync(r):
    if not os.path.isfile(LORE_SYNC_SCRIPT):
        return "error", "lore sync script not found: %s" % LORE_SYNC_SCRIPT
    p = subprocess.run([LORE_SYNC_SCRIPT], capture_output=True, text=True, timeout=1200)
    out = [x for x in (p.stdout + "\n" + p.stderr).splitlines() if x.strip()]
    s = "\n".join(out[-4:]) or "(no output)"
    if p.returncode != 0:
        return "error", s
    return ("warn" if "not set up yet" in s else "ok"), s


def llm_complete(prompt, settings=None, num_predict=450):
    """One non-streaming answer without tools (routines). Returns (text, engine_label)."""
    settings = settings or get_settings()
    if turbo_ready(settings):
        try:
            return turbo_complete(prompt, settings, max_tokens=max(600, num_predict)), "Turbo " + settings["turbo_model"]
        except TurboError as e:
            print("routine | turbo failed (%s) - using local" % _scrub(str(e)), flush=True)
    msgs = [{"role": "system", "content": "You are Gracie, a warm, sleek personal AI companion and homelab assistant. Be accurate and concise."},
            {"role": "user", "content": prompt}]
    payload = {"model": settings["model"], "messages": msgs, "stream": False, "keep_alive": -1,
               "options": llm_options(settings, num_predict)}
    with LLM_LOCK:
        r = ollama_json("/api/chat", payload, timeout=900)
    if not r or not (r.get("message") or {}).get("content"):
        raise RuntimeError("the local model did not answer")
    return r["message"]["content"].strip(), "local " + settings["model"]


def routine_ai_prompt(r):
    if not (r.get("prompt") or "").strip():
        return "error", "this routine has no prompt"
    text, engine = llm_complete(r["prompt"])
    return "ok", text[:3800] + "\n\n_(%s)_" % engine


ROUTINE_RUNNERS = {"system_health": routine_system_health, "kb_reindex": routine_kb_reindex,
                   "ai_prompt": routine_ai_prompt, "lore_sync": routine_lore_sync}


def ntfy_settings():
    s = get_settings()
    return (s.get("ntfy_server") or "https://ntfy.sh").rstrip("/"), s.get("ntfy_topic") or "", bool(s.get("ntfy_enabled"))


def ntfy_send(title, message, priority=3, tags=None, force=False):
    server, topic, enabled = ntfy_settings()
    if not topic:
        raise ValueError("no ntfy topic is set")
    if not enabled and not force:
        raise ValueError("push alerts are turned off in Settings")
    body = json.dumps({"topic": topic, "title": str(title)[:200], "message": str(message)[:3800],
                       "priority": int(priority), "tags": list(tags or [])}).encode()
    req = urllib.request.Request(server + "/", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": "Gracie/" + VERSION})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return resp.status


def _run_routine_now(rid, trigger):
    r = routine_get(rid)
    started = now_local().strftime(TS_FMT)
    with db() as c:
        run_id = c.execute("INSERT INTO routine_runs(routine_id, started_at, status, summary, notified) VALUES(?,?,?,?,0)",
                           (r["id"], started, "running", "(%s run)" % trigger)).lastrowid
    t0 = time.time()
    try:
        status, summary = ROUTINE_RUNNERS[r["kind"]](r)
    except Exception as e:  # noqa: BLE001
        status, summary = "error", "failed: %s" % str(e)[:300]
    notified, push_err = False, None
    if r["notify"]:
        try:
            _, _, enabled = ntfy_settings()
            if enabled:
                icon = {"ok": "white_check_mark", "warn": "warning", "error": "x"}.get(status, "bell")
                ntfy_send("Gracie · " + r["name"], summary, 4 if status != "ok" else 3, [icon])
                notified = True
        except Exception as e:  # noqa: BLE001
            push_err = str(e)[:120]
    fin = now_local().strftime(TS_FMT)
    full = summary + (("\n(push failed: %s)" % push_err) if push_err else "")
    with db() as c:
        c.execute("UPDATE routine_runs SET finished_at=?, status=?, summary=?, notified=? WHERE id=?",
                  (fin, status, full[:4000], 1 if notified else 0, run_id))
        c.execute("UPDATE routines SET last_run_at=?, last_status=?, last_summary=? WHERE id=?",
                  (started, status, full[:4000], r["id"]))
        c.execute("DELETE FROM routine_runs WHERE routine_id=? AND id NOT IN "
                  "(SELECT id FROM routine_runs WHERE routine_id=? ORDER BY id DESC LIMIT 30)", (r["id"], r["id"]))
    print("routine | %s | %s | %s | %.1fs | push=%s" % (r["name"], trigger, status, time.time() - t0, notified), flush=True)
    return {"id": run_id, "routine_id": r["id"], "routine_name": r["name"], "trigger": trigger, "started_at": started,
            "finished_at": fin, "seconds": round(time.time() - t0, 1), "status": status, "summary": full, "notified": notified}


def _run_guarded(rid, trigger):
    try:
        return _run_routine_now(rid, trigger)
    finally:
        with ROUTINE_BUSY_LOCK:
            ROUTINE_BUSY.discard(int(rid))


def submit_routine(rid, trigger="manual"):
    rid = int(rid)
    routine_get(rid)
    with ROUTINE_BUSY_LOCK:
        if rid in ROUTINE_BUSY:
            raise ValueError("that routine is already running or queued")
        ROUTINE_BUSY.add(rid)
    return ROUTINE_POOL.submit(_run_guarded, rid, trigger)


def scheduler_loop():
    SCHED_STATE["started_at"] = now_local().strftime(TS_FMT)
    time.sleep(20)   # let the model warm up first
    while True:
        try:
            now = now_local()
            SCHED_STATE["last_tick"] = now.strftime(TS_FMT)
            SCHED_STATE["ticks"] += 1
            with db() as c:
                rows = [dict(r) for r in c.execute("SELECT * FROM routines WHERE enabled=1")]
            for r in rows:
                try:
                    if routine_due(r, now):
                        submit_routine(r["id"], "scheduled")
                except ValueError:
                    pass
        except Exception as e:  # noqa: BLE001
            print("scheduler | error: %s" % str(e)[:200], flush=True)
        time.sleep(60 - datetime.now().second % 60 or 60)


def init_v21():
    with db() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS routines(
              id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, kind TEXT NOT NULL, schedule TEXT NOT NULL,
              prompt TEXT NOT NULL DEFAULT '', notify INTEGER NOT NULL DEFAULT 0, enabled INTEGER NOT NULL DEFAULT 1,
              last_run_at TEXT, last_status TEXT, last_summary TEXT, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS routine_runs(
              id INTEGER PRIMARY KEY AUTOINCREMENT, routine_id INTEGER NOT NULL, started_at TEXT NOT NULL,
              finished_at TEXT, status TEXT NOT NULL, summary TEXT, notified INTEGER NOT NULL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS routine_runs_rid ON routine_runs(routine_id, id);
            """
        )
        c.execute("UPDATE routine_runs SET status='error', summary='interrupted by a restart', finished_at=started_at "
                  "WHERE status='running'")
        if c.execute("SELECT COUNT(*) FROM routines").fetchone()[0] == 0:
            ts = now_local().strftime(TS_FMT)
            c.executemany("INSERT INTO routines(name, kind, schedule, prompt, notify, enabled, created_at) VALUES(?,?,?,?,?,?,?)",
                          [x + (ts,) for x in STARTER_ROUTINES])
        if not c.execute("SELECT 1 FROM settings WHERE key='ntfy_topic'").fetchone():
            c.execute("INSERT INTO settings(key, value) VALUES('ntfy_topic', ?)", (json.dumps("gabriel-pi-" + secrets.token_hex(8)),))


# ----------------------------------------------------------------------------- v2.2: skills / playbooks + Auto-RAG

SKILL_SOURCES = ("built-in", "user", "learned", "fabric")
STARTER_SKILLS = [
    ("comptia-tutor", "CompTIA A+ Tutor",
     "comptia, a+, 220-1201, 220-1202, study, quiz, flashcard, exam, port, networking, hardware, "
     "core 1, core 2, rdp, ssh, telnet, dns, dhcp, smtp, pop3, imap, ldap, snmp, ftp, smb, netbios",
     "Tutor the user for CompTIA A+ V15 (Core 1 220-1201 and Core 2 220-1202).\n"
     "- Lead with the exact fact (port number + TCP/UDP, spec, or step), practical and concise.\n"
     "- Add one short exam-style tip when it helps.\n"
     "- Only when he asks for a drill or quiz: give 1-3 practice questions, then an answer key.",
     "kb_search"),
    ("homelab-troubleshooter", "Homelab Troubleshooter",
     "broken, down, crash, slow, hot, overheat, restart, container, docker, storage, disk, backup, error, fix, "
     "troubleshoot, not working",
     "Diagnose the Pi problems from live data.\n"
     "- First call get_vitals and get_apps; report the exact live numbers.\n"
     "- Read get_container_logs for the affected app if needed.\n"
     "- Never restart a container unless the user explicitly asks.",
     "get_vitals, get_apps, get_container_logs"),
    ("lore-helper", "Lore Helper",
     "lore, story, bible, vilthrani, shokan, fallhaven, cinemaster, character, plot, worldbuilding, comic, "
     "story projects, creative projects, my stories",
     "Help with the user's original stories.\n"
     "- Ground answers in his Lore Bibles and Active Creative Projects index (use kb_search for details; in Turbo mode use kb_read_doc to read the full story bibles).\n"
     "- Never describe a story from titles or link lists alone: read the bible body (plot, characters, setting, arcs) first.\n"
     "- When he asks what his projects are, name every project in the index with its one-line status.\n"
     "- Clearly separate what comes from his docs and what is your own new creative suggestion.",
     "kb_search"),
    ("daily-brief", "Daily Brief",
     "morning brief, daily brief, status report, catch me up, rundown, overview, how is everything",
     "Give a tight 4-line rundown.\n"
     "- Call get_vitals, get_apps and routines (action list).\n"
     "- One line each: Pi health (temp, RAM), your 5 apps, storage (SD and USB free), latest routine results.",
     "get_vitals, get_apps, routines"),
]
# common words: one alone is not enough to switch a skill on (score threshold is 2)
WEAK_TRIGGERS = set("study quiz exam port networking hardware broken down crash slow hot restart storage disk backup error fix "
                    "story character plot comic bible overview rundown container flashcard lore".split())
SKILL_MIN_SCORE = 2
SKILL_TEACH_RE = re.compile(
    r"\b(save|make|create|add|learn|teach|update|write)\b.{0,60}\b(skills?|playbooks?)\b"
    r"|\b(skills?|playbooks?)\b.{0,40}\b(for|called|named)\b"
    r"|\bremember how (to|i)\b|\bnext time (i|you)\b|\bfrom now on\b", re.I | re.S)
_SKILL_PAT_CACHE = {}


def init_v22():
    with db() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS skills(
              id INTEGER PRIMARY KEY AUTOINCREMENT, slug TEXT NOT NULL UNIQUE, name TEXT NOT NULL,
              triggers TEXT NOT NULL DEFAULT '', instructions TEXT NOT NULL DEFAULT '', tools_hint TEXT NOT NULL DEFAULT '',
              enabled INTEGER NOT NULL DEFAULT 1, source TEXT NOT NULL DEFAULT 'user',
              created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            """
        )
        ts = now_local().strftime(TS_FMT)
        for slug, name, trig, instr, tools in STARTER_SKILLS:   # only missing slugs: the user's edits are kept
            # built-ins the user never edited (updated_at == created_at) follow the latest shipped playbook text
            c.execute("UPDATE skills SET name=?, triggers=?, instructions=?, tools_hint=?, created_at=?, updated_at=? WHERE slug=? "
                      "AND source='built-in' AND updated_at=created_at AND (instructions!=? OR triggers!=? OR name!=? OR tools_hint!=?)",
                      (name, trig, instr, tools, ts, ts, slug, instr, trig, name, tools))
            c.execute("INSERT OR IGNORE INTO skills(slug, name, triggers, instructions, tools_hint, enabled, source, created_at, updated_at) "
                      "VALUES(?,?,?,?,?,1,'built-in',?,?)", (slug, name, trig, instr, tools, ts, ts))
        # one-time: Gemini (free tier) becomes the Turbo preset if Turbo was never really set up (no key, off, stock Groq)
        if not c.execute("SELECT 1 FROM settings WHERE key='_v22_gemini_default'").fetchone():
            row = {r["key"]: r["value"] for r in c.execute("SELECT key, value FROM settings WHERE key LIKE 'turbo_%' OR key=?", (TURBO_KEY,))}
            stock = row.get("turbo_preset") in (None, json.dumps("groq")) and row.get("turbo_base_url") in (None, json.dumps("https://api.groq.com/openai/v1")) \
                and row.get("turbo_model") in (None, json.dumps("llama-3.3-70b-versatile"))
            if stock and TURBO_KEY not in row and row.get("turbo_enabled") in (None, "false"):
                for k in ("turbo_preset", "turbo_base_url", "turbo_model"):
                    c.execute("DELETE FROM settings WHERE key=?", (k,))
            c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES('_v22_gemini_default', 'true')")
        # gemini-2.5-flash returns HTTP 404 "no longer available to new users": move a Gemini preset onto the live alias
        c.execute("UPDATE settings SET value=? WHERE key='turbo_model' AND value IN (?, ?) AND EXISTS "
                  "(SELECT 1 FROM settings WHERE key='turbo_base_url' AND value LIKE '%generativelanguage.googleapis.com%')",
                  (json.dumps(GEMINI_DEFAULT_MODEL), json.dumps("gemini-2.5-flash"), json.dumps("gemini-2.0-flash")))


def _csv(v, limit=30, item_max=40):
    items = v if isinstance(v, (list, tuple)) else re.split(r"[,\n;]", str(v or ""))
    out = []
    for x in items:
        x = re.sub(r"\s+", " ", str(x)).strip().strip("\"'").lower()[:item_max]
        if x and x not in out:
            out.append(x)
    return out[:limit]


def _skill_row(r):
    d = dict(r)
    d["enabled"] = bool(d["enabled"])
    d["trigger_list"] = _csv(d["triggers"])
    return d


def skills_list():
    with db() as c:
        return [_skill_row(r) for r in c.execute("SELECT * FROM skills ORDER BY source='built-in' DESC, id")]


def skills_count():
    try:
        with db() as c:
            return c.execute("SELECT COUNT(*) FROM skills").fetchone()[0]
    except sqlite3.Error:
        return None


def skill_get(sid):
    with db() as c:
        r = c.execute("SELECT * FROM skills WHERE id=?", (int(sid),)).fetchone()
    if not r:
        raise KeyError("skill not found")
    return _skill_row(r)


def _slugify(name):
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48] or "skill"


def _skill_clean(b, partial=False):
    if not isinstance(b, dict):
        raise ValueError("skill must be an object")
    out = {}
    if "name" in b or not partial:
        name = re.sub(r"\s+", " ", str(b.get("name") or "")).strip()[:60]
        if not name:
            raise ValueError("a skill needs a name")
        out["name"] = name
    if "triggers" in b or not partial:
        trig = _csv(b.get("triggers"))
        if not trig:
            raise ValueError("add at least one trigger word or phrase")
        out["triggers"] = ", ".join(trig)[:600]
    if "instructions" in b or not partial:
        ins = str(b.get("instructions") or "").strip()[:1500]
        if not ins:
            raise ValueError("a skill needs instructions (the playbook)")
        out["instructions"] = ins
    if "tools_hint" in b:
        out["tools_hint"] = ", ".join(t for t in _csv(b.get("tools_hint"), 8) if t in AGENT_NAMES)
    if "enabled" in b:
        out["enabled"] = 1 if b.get("enabled") in (True, 1, "1", "true", "on") else 0
    return out


def skill_create(b, source="user"):
    d = _skill_clean(b)
    slug = _slugify(d["name"])
    ts = now_local().strftime(TS_FMT)
    with db() as c:
        if c.execute("SELECT 1 FROM skills WHERE slug=?", (slug,)).fetchone():
            raise ValueError("a skill called %r already exists - edit it instead" % d["name"])
        cur = c.execute("INSERT INTO skills(slug, name, triggers, instructions, tools_hint, enabled, source, created_at, updated_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?)", (slug, d["name"], d["triggers"], d["instructions"], d.get("tools_hint", ""),
                                                      d.get("enabled", 1), source if source in SKILL_SOURCES else "user", ts, ts))
        sid = cur.lastrowid
    return skill_get(sid)


def skill_update(sid, b):
    d = _skill_clean(b, partial=True)
    if not d:
        raise ValueError("nothing to update")
    skill_get(sid)
    d["updated_at"] = now_local().strftime(TS_FMT)
    with db() as c:
        c.execute("UPDATE skills SET %s WHERE id=?" % ", ".join(k + "=?" for k in d), list(d.values()) + [int(sid)])
    return skill_get(sid)


def skill_delete(sid):
    s = skill_get(sid)
    with db() as c:
        c.execute("DELETE FROM skills WHERE id=?", (int(sid),))
    return {"id": s["id"], "slug": s["slug"], "name": s["name"]}


def skill_save_from_tool(args, user_text):
    """save_skill tool: create or update a learned playbook (only when the user is clearly teaching one)."""
    if not SKILL_TEACH_RE.search(user_text or ""):
        raise ValueError("not saved: the user did not ask to save a skill")
    b = {"name": _arg(args, "name", "title", "skill"), "triggers": _arg(args, "triggers", "keywords", "trigger"),
         "instructions": _arg(args, "instructions", "steps", "playbook", "content"), "tools_hint": _arg(args, "tools_hint", "tools")}
    nm = str(b["name"] or "").strip()
    if nm and " " not in nm and re.search(r"[_-]", nm):   # small models often send snake_case names
        b["name"] = re.sub(r"[_-]+", " ", nm).title()
    if not _csv(b["triggers"]):
        b["triggers"] = ", ".join(w for w in re.findall(r"[a-z0-9+]+", str(b["name"]).lower()) if w not in STOPWORDS)
    d = _skill_clean(b)
    slug = _slugify(d["name"])
    with db() as c:
        row = c.execute("SELECT id FROM skills WHERE slug=?", (slug,)).fetchone()
    if row:
        s = skill_update(row["id"], dict(d, enabled=True))
        updated = True
    else:
        s = skill_create(d, "learned")
        updated = False
    return {"id": s["id"], "slug": s["slug"], "name": s["name"], "triggers": s["triggers"], "updated": updated}


def _trigger_re(t):
    body = r"\s+".join(re.escape(w) for w in t.split())
    if re.fullmatch(r"[a-z]{3,}", t):
        body += r"(?:s|es)?"
    return re.compile(r"(?<![a-z0-9+])" + body + r"(?![a-z0-9+])", re.I)


def _skill_patterns(s):
    key = (s["id"], s["updated_at"])
    pats = _SKILL_PAT_CACHE.get(key)
    if pats is None:
        pats = [(t, _trigger_re(t), 1 if t in WEAK_TRIGGERS else 2) for t in _csv(s["triggers"])]
        nm = s["name"].lower().strip()
        if nm:
            pats.append(("name:" + nm, _trigger_re(nm), 2))
        if len(_SKILL_PAT_CACHE) > 200:
            _SKILL_PAT_CACHE.clear()
        _SKILL_PAT_CACHE[key] = pats
    return pats


def match_skill(text):
    """Score enabled skills' triggers against the message (whole words/phrases). Returns the best skill or None."""
    t0 = time.perf_counter()
    text = str(text or "")[:2000]
    if not text.strip():
        return None
    with db() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM skills WHERE enabled=1")]
    best = None
    for s in rows:
        score, hits = 0, []
        for trig, pat, w in _skill_patterns(s):
            if pat.search(text):
                score += w
                hits.append(trig)
        if score >= SKILL_MIN_SCORE:
            key = (score, sum(1 for h in hits if " " in h), s["source"] == "learned", -s["id"])   # ties: more specific phrases win
            if best is None or key > best[0]:
                best = (key, s, hits)
    if not best:
        return None
    s = best[1]
    return {"id": s["id"], "slug": s["slug"], "name": s["name"], "instructions": s["instructions"], "tools_hint": s["tools_hint"],
            "score": best[0][0], "matched": best[2], "ms": round((time.perf_counter() - t0) * 1000, 2)}


def skill_block(s):
    tail = ("\n(Tools that usually help: %s)" % s["tools_hint"]) if s.get("tools_hint") else ""
    return "[Active Skill: %s]\n%s%s" % (s["name"], s["instructions"][:900].strip(), tail)


def turn_toolset(text, turbo=False):
    tools = AGENT_TOOLS + [SAVE_SKILL_TOOL] if SKILL_TEACH_RE.search(text or "") else AGENT_TOOLS
    if not turbo:   # v2.3.9: kb_read_doc is a Turbo-only tool; the small local model kept calling it until its rounds ran out
        tools = [t for t in tools if t["function"]["name"] != "kb_read_doc"]
    return tools


# --- Auto-RAG: compact, current-turn-only context from the knowledge base + memories (pure SQLite, ~ms)

AUTO_CTX_CAP = 1200
CTX_STOP = STOPWORDS | set(
    "again hi hey hello yo thanks thank thx ok okay yes no yeah yep sure cool nice great gracie gabriel are was were will would could "
    "should have has had get got know need want like just really some any all there their they them its im ive dont did done "
    "been being also too very much many more most now then than so if but not into out going go give make let lets say said "
    "whats hows one today tonight help good morning afternoon evening night again remind tell quick quickly mine our we us".split())
GREETING_RE = re.compile(r"^\W*(hi|hey|hello|yo|sup|thanks|thank you|thx|ok|okay|cool|nice|great|bye|gm|gn|lol|"
                         r"good (morning|afternoon|evening|night))\b[\W\s]*(gracie|gabriel)?[\W\s]*$", re.I)


def ctx_terms(text):
    if not text or GREETING_RE.match(text):
        return []
    out = []
    for w in re.findall(r"[a-z0-9][a-z0-9+\-]*", str(text).lower()[:1000]):
        w = w.strip("-")
        if len(w) < 2 or w in CTX_STOP or w in out:
            continue
        out.append(w)
    return out[:8]


def _term_re(t):
    tail = r"\w*" if re.fullmatch(r"[a-z]{4,}", t) else ""
    return re.compile(r"(?<![a-z0-9])" + re.escape(t) + tail + r"(?![a-z0-9])", re.I)


def _ctx_snippet(content, pats, cap):
    """Best-matching paragraph of a doc; long paragraphs shrink to their heading + matching lines."""
    blocks = [b.strip() for b in re.split(r"\n\s*\n", content or "") if b.strip()]
    best = None
    for b in blocks:
        lines = b.splitlines()
        hits = sum(1 for p in pats if p.search(b))
        head_hits = sum(1 for p in pats if p.search(lines[0]))
        line_hits = sum(1 for ln in lines if any(p.search(ln) for p in pats))
        sc = hits * 3 + head_hits * 2 + min(line_hits, 3) + min(len(b), 400) / 400.0 - (2 if len(lines) == 1 else 0)
        if best is None or sc > best[0]:
            best = (sc, b, lines)
    if not best:
        return ""
    _, b, lines = best
    if len(b) <= min(cap, 600):
        return b
    hit_lines = [ln for ln in lines[1:] if any(p.search(ln) for p in pats)]
    keep = [lines[0]] + (hit_lines if hit_lines else lines[1:])
    out = ""
    for ln in keep:
        if len(out) + len(ln) + 1 > cap:
            break
        out += ("\n" if out else "") + ln
    return out or b[:cap]


CTX_GENERIC_KB_STOP = set(
    "shut shutdown down last reboot restart power off on check test run start stop internet connection network speed ping "
    "wifi ethernet status switch change turn set save saved system server drive file files app apps error issue problem "
    "broken fix work working time date when where why what how use using show find list open close reset update install "
    "thing stuff please can cannot cant pi blackpi2 gracie gabriel phone iphone mode nsfw turbo default fahrenheit celsius temp "
    "temperature vitals ram cpu swap memory storage usb sd docker container containers tailscale".split()
)
SYSTEM_CHAT_RE = re.compile(
    r"\b(last\s+shut\s*down|shut\s*down|reboot(?:ed)?|restart(?:ed)?|uptime|internet\s+connection|speed\s*test|ping\b|"
    r"wi-?fi|ethernet|docker|containers?|tailscale|immich|jellyfin|vaultwarden|home\s*assistant|adguard|maid\s*bot|"
    r"sd\s*card|usb\s*drive|cpu\s*temp|fahrenheit|celsius|pi\s*vitals|ram\s+usage|free\s+space)\b", re.I
)


def build_auto_context(text, with_memories=True, wide=False):
    """v2.4.0: strict KB auto-injection (never on generic/system questions unless notes/lore/story intent is clear)."""
    t0 = time.perf_counter()
    terms = ctx_terms(text)
    if not terms:
        return None
    pats = {t: _term_re(t) for t in terms}
    kb_intent = bool(KB_HINT_RE.search(text or "") or KB_STORY_RE.search(text or ""))
    is_sys_q = bool(SYSTEM_CHAT_RE.search(text or ""))
    kb_terms = [t for t in terms if t not in CTX_GENERIC_KB_STOP] if not kb_intent else list(terms)
    docs = []
    if (not is_sys_q or kb_intent) and kb_terms:
        fq_terms = []
        for t in kb_terms:
            for w in re.findall(r"\w+", t):
                q = '"%s"' % w + ("*" if re.fullmatch(r"[a-z]{4,}", w) else "")
                if q not in fq_terms:
                    fq_terms.append(q)
        cands = []
        with db() as c:
            n_docs = c.execute("SELECT COUNT(*) FROM knowledge").fetchone()[0] or 1
            df = {}
            for t in kb_terms:
                q = " ".join('"%s"' % w + ("*" if re.fullmatch(r"[a-z]{4,}", w) else "") for w in re.findall(r"\w+", t))
                try:
                    df[t] = c.execute("SELECT COUNT(*) FROM knowledge_fts WHERE knowledge_fts MATCH ?", (q,)).fetchone()[0]
                except sqlite3.Error:
                    df[t] = n_docs
            max_df = max(2, n_docs // 5) if kb_intent else max(2, n_docs // 10)
            specific = {t for t in kb_terms if df[t] <= max_df}
            rows = c.execute("SELECT k.id, k.title, k.content, bm25(knowledge_fts, 5.0, 3.0, 1.0) AS score FROM knowledge_fts "
                             "JOIN knowledge k ON k.id = knowledge_fts.rowid WHERE knowledge_fts MATCH ? ORDER BY score LIMIT 6",
                             (" OR ".join(fq_terms[:12]),)).fetchall()
            crows = c.execute("SELECT k.id, k.title, ch.content, ch.part, ch.parts, bm25(knowledge_chunks_fts) AS score "
                              "FROM knowledge_chunks_fts JOIN knowledge_chunks ch ON ch.id = knowledge_chunks_fts.rowid "
                              "JOIN knowledge k ON k.id = ch.kid WHERE knowledge_chunks_fts MATCH ? ORDER BY score LIMIT 6",
                              (" OR ".join(fq_terms[:12]),)).fetchall()
            rows = _kb_merge(rows, crows)[:6]
        for r in rows:
            in_title = {t for t in kb_terms if pats[t].search(r["title"])}
            hits = in_title | {t for t in kb_terms if t not in in_title and pats[t].search(r["content"])}
            spec_hits = hits & specific
            spec_title = in_title & specific
            if not (spec_hits or (kb_intent and in_title)):
                continue
            if kb_intent:
                need = min(len(kb_terms), 2 if len(kb_terms) <= 3 else 3)
                if len(hits) < need and not (in_title and len(hits) >= min(2, len(kb_terms))):
                    continue
            else:
                title_cov = (len(spec_title) / float(len(specific))) if specific else 0.0
                if not (len(spec_hits) >= 2 or (spec_title and title_cov >= 0.6)):
                    continue
                if len(kb_terms) == 1 and not spec_title:
                    continue
            cands.append((len(hits) + 0.5 * len(in_title) + len(spec_hits), r["score"], r, hits, bool(spec_title)))
        cands.sort(key=lambda x: (-x[0], x[1]))
        docs = cands[:1] + [x for x in cands[1:2] if x[0] >= 0.75 * cands[0][0] and x[4]]
    # memories: the system prompt already carries every memory that fits in 2,500 chars; only add matches it dropped
    mems, shown, used = list_memories_db(), set(), 0
    for m in reversed(mems):
        used += len(m["content"]) + 3
        if used <= 2500:
            shown.add(m["id"])
    mem_need = 1 if len(terms) <= 2 else 2
    mem_hits = []
    for m in mems:
        if m["content"] in SEED_MEMORIES:
            continue
        n = sum(1 for p in pats.values() if p.search(m["content"]))
        if n >= mem_need:
            mem_hits.append((n, m))
    mem_hits.sort(key=lambda x: -x[0])
    mem_hits = [m for _, m in mem_hits[:2]]
    mem_inject = [m for m in mem_hits if m["id"] not in shown] if with_memories else []
    if not with_memories:
        mem_hits = []
    head = ("[Relevant Local Context \u2014 from %s Knowledge Base]\n" % ("Gracie's" if with_memories else "the")) + (
            "Answer the user (as 'you') straight from this when it covers his question: include every relevant item it lists and "
            "add no details that are not in it. Call kb_search yourself only if you need more; never tell the user to run tools.\n")
    tail = "\n[/Relevant Local Context]"
    mem_txt = "".join("\u2022 Memory: %s\n" % m["content"][:200] for m in mem_inject)
    if wide and docs:   # v2.3.9: Turbo gets document bodies (skipping link-only paragraphs), not a ~1,200-char snippet
        return _auto_context_wide(docs, head, tail, mem_txt, mem_inject, mem_hits, terms, t0)
    budget = AUTO_CTX_CAP - len(head) - len(tail) - len(mem_txt)
    parts, out_docs = [], []
    for i, (_, _, r, hits, _t) in enumerate(docs):
        room = budget // (len(docs) - i) - len(r["title"]) - 6
        if room < 120:
            break
        snip = _ctx_snippet(r["content"], [pats[t] for t in hits], room)
        if not snip:
            continue
        piece = "\u2022 %s:\n%s\n" % (r["title"], snip)
        budget -= len(piece)
        parts.append(piece)
        out_docs.append({"id": r["id"], "title": r["title"], "hits": sorted(hits)})
    body = "".join(parts) + mem_txt
    block = (head + body.rstrip("\n") + tail) if body else ""
    return {"block": block[:AUTO_CTX_CAP + 40], "docs": out_docs, "memories": [m["id"] for m in mem_inject],
            "memory_matches": [m["id"] for m in mem_hits], "terms": terms, "ms": round((time.perf_counter() - t0) * 1000, 2)}


def _auto_context_wide(docs, head, tail, mem_txt, mem_inject, mem_hits, terms, t0):
    budget = KB_TURBO_AUTO_CHARS - len(head) - len(tail) - len(mem_txt)
    parts, out_docs = [], []
    seen = set()
    for _, _, r, hits, _t in docs:
        full = kb_full_text(r["id"])
        if not full:
            continue
        key = _kb_norm_title(full["title"])
        if key in seen:
            continue
        seen.add(key)
        blocks = [b.strip() for b in re.split(r"\n\s*\n", full["text"]) if b.strip()]
        body = "\n\n".join(b for b in blocks if not _kb_is_linkish(b)) or full["text"]
        room = budget // max(1, len(docs) - len(parts)) - len(full["title"]) - 40
        if room < 500:
            break
        piece = body[:room]
        parts.append("\u2022 %s (full document%s):\n%s\n" % (full["title"], ", continued in kb_read_doc" if len(body) > room else "", piece))
        budget -= len(parts[-1])
        out_docs.append({"id": full["id"], "title": full["title"], "hits": sorted(hits)})
    body_txt = "".join(parts) + mem_txt
    block = (head + body_txt.rstrip("\n") + tail) if body_txt else ""
    return {"block": block, "docs": out_docs, "memories": [m["id"] for m in mem_inject],
            "memory_matches": [m["id"] for m in mem_hits], "terms": terms, "ms": round((time.perf_counter() - t0) * 1000, 2)}


TURBO_KB_PROMPT = (
    "\n\nKNOWLEDGE BASE (Turbo): you can read __OWNER__'s full documents. When he asks about one of his stories, lore bibles, "
    "characters, plots, projects or documents, read the actual body before answering: the matching documents may already be "
    "pre-loaded below his message; otherwise call kb_read_doc with the story/project name (it returns whole bibles, primary canon "
    "first) or kb_search (wide in Turbo). Never judge a story from its title, cover notes, or Miro/WriterDuet link lists, and never "
    "say you only have links when kb_read_doc can return the text. If a document is marked truncated, call kb_read_doc again with "
    "the offset to continue.")


# --- Turbo/Gemini OpenAI-compat helpers

def _is_gemini(settings):
    return "generativelanguage.googleapis.com" in str(settings.get("turbo_base_url") or "")


def _gemini_tune(payload, settings):
    """Gemini 2.5 counts thinking tokens inside max_tokens: keep thinking low and leave room for the answer."""
    if _is_gemini(settings):
        payload["reasoning_effort"] = "low"
        payload["max_tokens"] = max(int(payload.get("max_tokens") or 0) + 1024, 2048)


def turbo_tools(tools):
    """OpenAI tool schemas, trimmed for strict providers (Gemini rejects OBJECT schemas with empty properties)."""
    out = []
    for t in tools:
        f = dict(t["function"])
        p = f.get("parameters") or {}
        if not p.get("properties"):
            f.pop("parameters", None)
        elif not p.get("required"):
            f["parameters"] = {k: v for k, v in p.items() if k != "required"}
        out.append({"type": "function", "function": f})
    return out


def _json_complete(s):
    try:
        json.loads(s)
        return bool(str(s).strip())
    except ValueError:
        return False


def _merge_tool_delta(calls, tc):
    """Merge one streamed tool_call delta. Gemini may omit index/id, reuse index 0, or send each call whole."""
    fn = tc.get("function") or {}
    name, cid, args = str(fn.get("name") or ""), tc.get("id") or None, fn.get("arguments")
    if args is not None and not isinstance(args, str):
        args = json.dumps(args)
    args = args or ""
    idx = tc.get("index")
    if not isinstance(idx, int):
        idx = max(calls) if (calls and not name and not cid) else ((max(calls) + 1) if calls else 0)
    slot = calls.get(idx)
    if slot is not None and ((cid and slot["id"] and cid != slot["id"]) or
                             (name and slot["name"] and _json_complete(slot["args"]) and (name != slot["name"] or args))):
        idx, slot = max(calls) + 1, None
    if slot is None:
        slot = calls[idx] = {"id": None, "name": "", "args": "", "extra": None}
    slot["id"] = cid or slot["id"]
    if isinstance(tc.get("extra_content"), dict):   # Gemini 3 thought_signature: must be sent back with the call
        slot["extra"] = tc["extra_content"]
    if name and not (slot["name"] == name):
        slot["name"] = name if (not slot["name"] or name.startswith(slot["name"])) else slot["name"] + name
    if args:
        slot["args"] = args if (_json_complete(args) and not slot["args"]) else slot["args"] + args
    return slot



# ----------------------------------------------------------------------------- HTTP

# ----------------------------------------------------------------------------- v2.3: chat threads, chat attachments, uploads

UPLOADS_DIR = os.path.join(BASE, "uploads")
CHAT_UPLOAD_MAX = 15 * 1024 ** 2          # 15 MB per chat/knowledge upload
CHAT_TEXT_CAP = 8000                     # chars of extracted text kept per attachment (fits qwen2.5:3b's 4K context budget)
MAX_ATTACHMENTS = 4
GABRIEL_KB_DIR = os.environ.get("GABRIEL_KB_DIR", USB + "/files/GabrielKB")
GDRIVE_DIR = os.environ.get("GDRIVE_DIR", USB + "/files/GoogleDrive")
UPLOAD_ID_RE = re.compile(r"^[0-9a-f]{32}$")
TEXT_DOC_EXT = {".txt", ".md", ".csv", ".json", ".log", ".py", ".js", ".html", ".css", ".sh", ".yaml", ".yml", ".xml", ".ini", ".conf"}
DOC_EXT = TEXT_DOC_EXT | {".pdf", ".docx"}
IMG_MIME = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}
KB_UPLOAD_EXT = {".txt", ".md", ".pdf", ".docx", ".csv", ".json"}


def init_v24():
    """Backfill messages_fts for existing messages and ensure chunk upload temp dir is clean."""
    with db() as c:
        c.execute("CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(content, content='messages', content_rowid='id')")
        n_msg = c.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        n_fts = c.execute("SELECT COUNT(*) FROM messages_fts").fetchone()[0]
        if n_msg > 0 and n_fts == 0:
            c.execute("INSERT INTO messages_fts(messages_fts) VALUES('rebuild')")
    try:
        _ensure_chunk_tmp()
        sweep_stale_chunks()
    except OSError:
        pass


# ----------------------------------------------------------------------------- v2.4.2: Full-Roster Work Schedule OCR

SCHEDULES_DIR = os.environ.get("GABRIEL_SCHEDULES_DIR") or os.path.join(USB, "files", "Work", "schedules")
SCHEDULE_UPLOAD_MAX = 15 * 1024 ** 2
SCHEDULE_ALLOWED_MIME = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/heic": ".heic"}
SCHEDULE_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
SCHEDULE_DAY_MAP = {
    "mon": "Mon", "monday": "Mon",
    "tue": "Tue", "tues": "Tue", "tuesday": "Tue",
    "wed": "Wed", "weds": "Wed", "wednesday": "Wed",
    "thu": "Thu", "thur": "Thu", "thurs": "Thu", "thursday": "Thu",
    "fri": "Fri", "friday": "Fri",
    "sat": "Sat", "saturday": "Sat",
    "sun": "Sun", "sunday": "Sun",
}
SCHEDULE_STATUSES = {"scheduled", "off", "unknown"}
SCHEDULE_OCR_MODELS = ("gemini-3-flash-preview", "gemini-2.5-flash")
SCHEDULE_OCR_MAX_TOKENS = 32768
SCHEDULE_MAX_EMPLOYEES = 60
SCHEDULE_UNMATCHED_WARNING = (
    "Could not auto-match your row — showing full store roster; tap 'This is me' on your name."
)
ISO_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")
HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")

SCHEDULE_SHIFT_ITEM_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "date": {"type": "STRING", "nullable": True},
        "day_of_week": {
            "type": "STRING",
            "enum": list(SCHEDULE_DAYS),
            "nullable": True,
        },
        "status": {
            "type": "STRING",
            "enum": ["scheduled", "off", "unknown"],
        },
        "start_time": {"type": "STRING", "nullable": True},
        "end_time": {"type": "STRING", "nullable": True},
        "role": {"type": "STRING", "nullable": True},
        "notes": {"type": "STRING", "nullable": True},
    },
    "required": ["date", "day_of_week", "status", "start_time", "end_time", "role", "notes"],
}

SCHEDULE_OCR_SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "store_number": {"type": "STRING", "nullable": True},
        "week_start": {"type": "STRING", "nullable": True},
        "week_end": {"type": "STRING", "nullable": True},
        "employees": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "employee_name": {"type": "STRING", "nullable": True},
                    "role": {"type": "STRING", "nullable": True},
                    "total_hours": {"type": "NUMBER", "nullable": True},
                    "shifts": {"type": "ARRAY", "items": SCHEDULE_SHIFT_ITEM_SCHEMA},
                },
                "required": ["employee_name", "role", "total_hours", "shifts"],
            },
        },
        "warnings": {"type": "ARRAY", "items": {"type": "STRING"}},
    },
    "required": ["store_number", "week_start", "week_end", "employees", "warnings"],
}
SCHEDULE_RESPONSE_SCHEMA = SCHEDULE_OCR_SCHEMA


def init_v241():
    """Create work_schedules table in gabriel.db (idempotent; covered by nightly DB backups)."""
    with db() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS work_schedules(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              week_start TEXT NOT NULL DEFAULT '',
              week_end TEXT NOT NULL DEFAULT '',
              employee_name TEXT NOT NULL DEFAULT '',
              store_number TEXT NOT NULL DEFAULT '',
              total_hours REAL,
              shifts_json TEXT NOT NULL DEFAULT '[]',
              roster_json TEXT NOT NULL DEFAULT '[]',
              warnings_json TEXT NOT NULL DEFAULT '[]',
              image_path TEXT,
              source_model TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
              updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
            );
            CREATE INDEX IF NOT EXISTS work_schedules_week ON work_schedules(week_start DESC, id DESC);
            """
        )


def init_v242():
    """Idempotently add roster_json column to existing v2.4.1 work_schedules tables."""
    with db() as c:
        cols = {row[1] for row in c.execute("PRAGMA table_info(work_schedules)").fetchall()}
        if "roster_json" not in cols:
            c.execute("ALTER TABLE work_schedules ADD COLUMN roster_json TEXT NOT NULL DEFAULT '[]'")


def _valid_iso_date(val):
    s = str(val or "").strip()
    if not s or not ISO_DATE_RE.match(s):
        return None
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return s
    except ValueError:
        return None


def _valid_hhmm(val):
    s = str(val or "").strip()
    if not s:
        return None
    m = HHMM_RE.match(s)
    if not m:
        return None
    return "%s:%s" % (m.group(1), m.group(2))


def _norm_day(val, iso_date=None):
    s = str(val or "").strip().lower().rstrip(".")
    if s in SCHEDULE_DAY_MAP:
        return SCHEDULE_DAY_MAP[s]
    if iso_date:
        try:
            return SCHEDULE_DAYS[datetime.strptime(iso_date, "%Y-%m-%d").weekday()]
        except ValueError:
            pass
    return None


def _shift_duration_hours(start_hhmm, end_hhmm):
    if not start_hhmm or not end_hhmm:
        return None
    sh, sm = map(int, start_hhmm.split(":"))
    eh, em = map(int, end_hhmm.split(":"))
    s_min = sh * 60 + sm
    e_min = eh * 60 + em
    if e_min == s_min:
        return 0.0
    if e_min < s_min:
        e_min += 1440
    return round((e_min - s_min) / 60.0, 2)


def _times_overlap(s1, e1, s2, e2):
    """Return True if two HH:MM shifts overlap (supporting overnight shifts)."""
    if not (s1 and e1 and s2 and e2):
        return False
    a1, a2 = map(int, s1.split(":"))
    b1, b2 = map(int, e1.split(":"))
    c1, c2 = map(int, s2.split(":"))
    d1, d2 = map(int, e2.split(":"))
    sa, ea = a1 * 60 + a2, b1 * 60 + b2
    sb, eb = c1 * 60 + c2, d1 * 60 + d2
    if ea <= sa:
        ea += 1440
    if eb <= sb:
        eb += 1440
    return sa < eb and sb < ea


def _fmt_12h(hhmm):
    if not hhmm:
        return ""
    m = HHMM_RE.match(str(hhmm))
    if not m:
        return str(hhmm)
    h, mn = int(m.group(1)), int(m.group(2))
    ampm = "AM" if h < 12 else "PM"
    h12 = h % 12 or 12
    return "%d:%02d %s" % (h12, mn, ampm)


def _fmt_12h_compact(hhmm):
    if not hhmm:
        return ""
    m = HHMM_RE.match(str(hhmm))
    if not m:
        return str(hhmm)
    h, mn = int(m.group(1)), int(m.group(2))
    am = "a" if h < 12 else "p"
    h12 = h % 12 or 12
    return ("%d%s" % (h12, am)) if mn == 0 else ("%d:%02d%s" % (h12, mn, am))


def _clean_short(val, max_len=120):
    if val is None:
        return None
    s = re.sub(r"\s+", " ", str(val)).strip()[:max_len]
    return s or None


def _clean_name_parts(name):
    raw = str(name or "").strip().lower()
    return [t for t in re.split(r"[^a-z0-9]+", raw) if t]


def _match_owner_index(roster, preferred_name=None):
    """Find the owner's row index inside roster. Returns (index_or_None, matched_bool)."""
    if not roster:
        return None, False

    if preferred_name and str(preferred_name).strip():
        pref_raw = re.sub(r"\s+", " ", str(preferred_name).strip().lower())
        pref_tokens = [t for t in _clean_name_parts(pref_raw) if len(t) >= 2]
        for i, emp in enumerate(roster):
            en = re.sub(r"\s+", " ", str(emp.get("employee_name") or "").strip().lower())
            if en and en == pref_raw:
                return i, True
        if pref_tokens:
            pref_set = set(pref_tokens)
            for i, emp in enumerate(roster):
                et = set(_clean_name_parts(emp.get("employee_name") or ""))
                if pref_set.issubset(et):
                    return i, True
        return None, False

    owner_raw = str(OWNER or "").strip()
    if not owner_raw or owner_raw.lower() == "owner":
        return None, False

    owner_parts = [t for t in _clean_name_parts(owner_raw) if t != "owner"]
    owner_long = [t for t in owner_parts if len(t) >= 2]
    if not owner_long:
        return None, False

    owner_set = set(owner_long)
    owner_first = owner_long[0]
    owner_last = owner_long[-1] if len(owner_long) > 1 else None

    # Pass 1: exact normalized string or full token set match (handles "DOE, JANE" vs "Jane Doe")
    owner_norm = re.sub(r"\s+", " ", owner_raw.lower())
    for i, emp in enumerate(roster):
        en = re.sub(r"\s+", " ", str(emp.get("employee_name") or "").strip().lower())
        if en and en == owner_norm:
            return i, True
    for i, emp in enumerate(roster):
        et = set(_clean_name_parts(emp.get("employee_name") or ""))
        if owner_set.issubset(et):
            return i, True

    # Pass 2: last name + first initial (e.g. "DOE, J" or "Doe, J.")
    if owner_last:
        for i, emp in enumerate(roster):
            et = _clean_name_parts(emp.get("employee_name") or "")
            if owner_last in et and any(t == owner_first[0] or (len(t) > 1 and t.startswith(owner_first[:2])) for t in et if t != owner_last):
                return i, True
        # Pass 3: first name + last initial (e.g. "Jane D" or "Jane D.")
        for i, emp in enumerate(roster):
            et = _clean_name_parts(emp.get("employee_name") or "")
            if owner_first in et and any(t == owner_last[0] or (len(t) > 1 and t.startswith(owner_last[:2])) for t in et if t != owner_first):
                return i, True

    # Pass 4: unique single token match (prefer last name, then first name)
    for tok in ([owner_last, owner_first] if owner_last else [owner_first]):
        hits = [i for i, emp in enumerate(roster) if tok in _clean_name_parts(emp.get("employee_name") or "")]
        if len(hits) == 1:
            return hits[0], True
    # Pass 5: substring match if unique
    for tok in ([owner_last, owner_first] if owner_last else [owner_first]):
        if len(tok) >= 4:
            hits = [i for i, emp in enumerate(roster) if tok in str(emp.get("employee_name") or "").lower()]
            if len(hits) == 1:
                return hits[0], True

    return None, False


def _shifts_same_day(sh_a, sh_b):
    da, db_ = sh_a.get("date"), sh_b.get("date")
    if da and db_:
        return da == db_
    wa, wb = sh_a.get("day_of_week"), sh_b.get("day_of_week")
    return bool(wa and wb and wa == wb)


def _compute_coworkers_for_shifts(owner_shifts, roster, owner_idx=None, owner_emp_name=""):
    """Return a copy of owner_shifts where every shift includes coworkers working that same day."""
    if not roster:
        return [dict(sh, coworkers=list(sh.get("coworkers") or []) if isinstance(sh.get("coworkers"), list) else []) for sh in owner_shifts]

    owner_norm = re.sub(r"\s+", " ", str(owner_emp_name or "").strip().lower())
    out = []
    for sh in owner_shifts:
        sh_copy = dict(sh)
        st_owner = sh_copy.get("status")
        os_t, oe_t = sh_copy.get("start_time"), sh_copy.get("end_time")
        cws = []
        for idx, emp in enumerate(roster):
            if owner_idx is not None:
                if idx == owner_idx:
                    continue
            else:
                en = re.sub(r"\s+", " ", str(emp.get("employee_name") or "").strip().lower())
                if owner_norm and en == owner_norm:
                    continue
            other_shifts = emp.get("shifts") or []
            matched_sh = None
            for osh in other_shifts:
                if _shifts_same_day(sh_copy, osh):
                    matched_sh = osh
                    break
            if not matched_sh or matched_sh.get("status") != "scheduled":
                continue
            cs_t, ce_t = matched_sh.get("start_time"), matched_sh.get("end_time")
            overlaps = False
            if st_owner == "scheduled" and os_t and oe_t and cs_t and ce_t:
                overlaps = _times_overlap(os_t, oe_t, cs_t, ce_t)
            cws.append({
                "name": emp.get("employee_name") or "Staff",
                "role": matched_sh.get("role") or emp.get("role") or None,
                "start_time": cs_t,
                "end_time": ce_t,
                "overlaps": overlaps,
            })
        cws.sort(key=lambda x: (x.get("start_time") or "99:99", (x.get("name") or "").lower()))
        sh_copy["coworkers"] = cws
        out.append(sh_copy)
    return out


def _normalize_shift_list(raw_shifts, add_warn, is_ocr=False, prefix=""):
    shifts = []
    calc_total = 0.0
    for idx, sh in enumerate(raw_shifts[:14]):
        if not isinstance(sh, dict):
            continue
        d_raw = sh.get("date")
        dt = _valid_iso_date(d_raw)
        if d_raw and not dt:
            add_warn("%sShift %d had invalid date '%s'." % (prefix, idx + 1, str(d_raw)[:24]))
        dow = _norm_day(sh.get("day_of_week"), dt)
        st = str(sh.get("status") or "unknown").strip().lower()
        if st not in SCHEDULE_STATUSES:
            st = "unknown"
        s_raw = sh.get("start_time")
        e_raw = sh.get("end_time")
        start_t = _valid_hhmm(s_raw)
        end_t = _valid_hhmm(e_raw)
        if s_raw and not start_t:
            add_warn("%s%s start time '%s' is not valid HH:MM." % (prefix, dow or dt or ("Shift %d" % (idx + 1)), str(s_raw)[:20]))
        if e_raw and not end_t:
            add_warn("%s%s end time '%s' is not valid HH:MM." % (prefix, dow or dt or ("Shift %d" % (idx + 1)), str(e_raw)[:20]))
        if st == "off":
            start_t = None
            end_t = None
        dur = _shift_duration_hours(start_t, end_t) if st == "scheduled" else None
        if st == "scheduled" and (not start_t or not end_t) and is_ocr:
            add_warn("%s%s shift is missing a clear start or end time — please check photo." % (prefix, dow or dt or ("Shift %d" % (idx + 1))))
        if dur is not None:
            calc_total += dur
        shifts.append({
            "date": dt,
            "day_of_week": dow,
            "status": st,
            "start_time": start_t,
            "end_time": end_t,
            "role": _clean_short(sh.get("role"), 60),
            "notes": _clean_short(sh.get("notes"), 240),
        })

    if any(x.get("date") for x in shifts):
        shifts.sort(key=lambda x: (x.get("date") or "9999-99-99", SCHEDULE_DAYS.index(x["day_of_week"]) if x.get("day_of_week") in SCHEDULE_DAYS else 99))
    elif shifts:
        shifts.sort(key=lambda x: SCHEDULE_DAYS.index(x["day_of_week"]) if x.get("day_of_week") in SCHEDULE_DAYS else 99)

    return shifts, round(calc_total, 2)


def _skeleton_days_from_roster(roster, week_start="", week_end=""):
    seen = {}
    for emp in roster:
        for sh in emp.get("shifts") or []:
            dt = sh.get("date")
            dow = sh.get("day_of_week")
            key = dt or dow
            if key and key not in seen:
                seen[key] = {"date": dt, "day_of_week": dow, "status": "unknown", "start_time": None, "end_time": None, "role": None, "notes": None}
    days = list(seen.values())
    if not days and week_start and _valid_iso_date(week_start):
        base = datetime.strptime(week_start, "%Y-%m-%d")
        for i in range(7):
            d = base + timedelta(days=i)
            days.append({"date": d.strftime("%Y-%m-%d"), "day_of_week": SCHEDULE_DAYS[d.weekday()], "status": "unknown", "start_time": None, "end_time": None, "role": None, "notes": None})
    if any(x.get("date") for x in days):
        days.sort(key=lambda x: (x.get("date") or "9999-99-99", SCHEDULE_DAYS.index(x["day_of_week"]) if x.get("day_of_week") in SCHEDULE_DAYS else 99))
    else:
        days.sort(key=lambda x: SCHEDULE_DAYS.index(x["day_of_week"]) if x.get("day_of_week") in SCHEDULE_DAYS else 99)
    return days[:14]


def _normalize_roster(raw_roster, add_warn, is_ocr=False):
    if raw_roster is None:
        return []
    if not isinstance(raw_roster, list):
        raise ValueError("roster/employees must be a list")
    roster = []
    for r_idx, emp in enumerate(raw_roster[:SCHEDULE_MAX_EMPLOYEES]):
        if not isinstance(emp, dict):
            continue
        name = _clean_short(emp.get("employee_name") or emp.get("name"), 100) or ("Employee %d" % (r_idx + 1))
        role = _clean_short(emp.get("role"), 60)
        total_hours = None
        th_raw = emp.get("total_hours")
        if th_raw is not None and str(th_raw).strip() != "":
            try:
                th_val = float(th_raw)
                if 0 <= th_val <= 168:
                    total_hours = round(th_val, 2)
                else:
                    add_warn("%s printed total hours (%s) out of range; ignored." % (name, str(th_raw)[:16]))
            except (ValueError, TypeError):
                add_warn("%s invalid total hours '%s' ignored." % (name, str(th_raw)[:24]))
        raw_shifts = emp.get("shifts")
        if raw_shifts is None:
            raw_shifts = []
        if not isinstance(raw_shifts, list):
            continue
        shifts, calc_hours = _normalize_shift_list(raw_shifts, add_warn, is_ocr=is_ocr, prefix=(name + ": ") if is_ocr else "")
        roster.append({
            "employee_name": name,
            "role": role,
            "total_hours": total_hours,
            "calculated_hours": calc_hours,
            "shifts": shifts,
        })
    return roster


def validate_and_normalize_schedule(raw, is_ocr=False, preferred_owner=None):
    """Validate single-employee or full-store-roster schedule; compute coworkers and overlaps."""
    if not isinstance(raw, dict):
        raise ValueError("schedule payload must be an object")
    warnings = []
    seen_warn = set()

    def add_warn(msg):
        msg = re.sub(r"\s+", " ", str(msg or "")).strip()[:280]
        if msg and msg.lower() not in seen_warn:
            seen_warn.add(msg.lower())
            warnings.append(msg)

    for w in (raw.get("warnings") or []):
        ws_txt = str(w or "")
        if ws_txt.startswith("Printed total (") and "differs from calculated shift hours" in ws_txt:
            continue
        if ws_txt.strip() == SCHEDULE_UNMATCHED_WARNING:
            continue
        add_warn(ws_txt)

    store = _clean_short(raw.get("store_number"), 40) or ""
    ws_raw = raw.get("week_start")
    we_raw = raw.get("week_end")
    week_start = _valid_iso_date(ws_raw)
    if ws_raw and not week_start:
        add_warn("Invalid week start date '%s' ignored." % str(ws_raw)[:32])
    week_end = _valid_iso_date(we_raw)
    if we_raw and not week_end:
        add_warn("Invalid week end date '%s' ignored." % str(we_raw)[:32])

    raw_roster = raw.get("roster") if "roster" in raw else raw.get("employees")
    roster = _normalize_roster(raw_roster, add_warn, is_ocr=is_ocr)
    roster_has_shifts = any(bool(e.get("shifts")) for e in roster)

    emp = _clean_short(raw.get("employee_name"), 100) or ""
    total_hours = None
    th_raw = raw.get("total_hours")
    if th_raw is not None and str(th_raw).strip() != "":
        try:
            th_val = float(th_raw)
            if 0 <= th_val <= 168:
                total_hours = round(th_val, 2)
            else:
                add_warn("Printed total hours (%s) out of range; ignored." % str(th_raw)[:16])
        except (ValueError, TypeError):
            add_warn("Invalid total hours value '%s' ignored." % str(th_raw)[:24])

    owner_idx = None
    matched_owner = False
    if roster and roster_has_shifts:
        target_pref = preferred_owner if preferred_owner is not None else (emp or None)
        if preferred_owner is not None or is_ocr or not raw.get("shifts"):
            owner_idx, matched_owner = _match_owner_index(roster, preferred_name=target_pref)
            if not matched_owner and preferred_owner is None and emp:
                owner_idx, matched_owner = _match_owner_index(roster, preferred_name=None)
        else:
            owner_idx, matched_owner = _match_owner_index(roster, preferred_name=emp or None)

        if matched_owner and owner_idx is not None:
            o_row = roster[owner_idx]
            emp = o_row["employee_name"]
            if preferred_owner is not None or is_ocr or not raw.get("shifts"):
                shifts = [dict(x) for x in o_row["shifts"]]
                calc_hours = o_row["calculated_hours"]
                if total_hours is None or preferred_owner is not None or is_ocr:
                    total_hours = o_row["total_hours"]
            else:
                raw_shifts = raw.get("shifts")
                if not isinstance(raw_shifts, list):
                    raise ValueError("shifts must be a list")
                shifts, calc_hours = _normalize_shift_list(raw_shifts, add_warn, is_ocr=False)
                roster[owner_idx] = dict(o_row, shifts=[dict(x) for x in shifts], calculated_hours=calc_hours)
        else:
            if raw.get("shifts") and not is_ocr and preferred_owner is None:
                raw_shifts = raw.get("shifts")
                if not isinstance(raw_shifts, list):
                    raise ValueError("shifts must be a list")
                shifts, calc_hours = _normalize_shift_list(raw_shifts, add_warn, is_ocr=False)
                if not emp:
                    add_warn(SCHEDULE_UNMATCHED_WARNING)
            else:
                emp = ""
                total_hours = None
                shifts = _skeleton_days_from_roster(roster, week_start or "", week_end or "")
                calc_hours = 0.0
                add_warn(SCHEDULE_UNMATCHED_WARNING)
    else:
        raw_shifts = raw.get("shifts")
        if raw_shifts is None:
            raw_shifts = []
        if not isinstance(raw_shifts, list):
            raise ValueError("shifts must be a list")
        shifts, calc_hours = _normalize_shift_list(raw_shifts, add_warn, is_ocr=is_ocr)

    all_dates = [x["date"] for x in shifts if x.get("date")]
    for e_row in roster:
        all_dates.extend(x["date"] for x in (e_row.get("shifts") or []) if x.get("date"))
    if not week_start and all_dates:
        week_start = min(all_dates)
    if not week_end and all_dates:
        week_end = max(all_dates)

    shifts = _compute_coworkers_for_shifts(shifts, roster, owner_idx=owner_idx, owner_emp_name=emp)

    if total_hours is not None and any(x.get("status") == "scheduled" and x.get("start_time") and x.get("end_time") for x in shifts):
        if abs(calc_hours - total_hours) > 0.5:
            add_warn("Printed total (%.2fh) differs from calculated shift hours (%.2fh) — double-check times." % (total_hours, calc_hours))

    return {
        "employee_name": emp,
        "store_number": store,
        "week_start": week_start or "",
        "week_end": week_end or "",
        "total_hours": total_hours,
        "calculated_hours": calc_hours,
        "matched_owner": matched_owner,
        "shifts": shifts,
        "roster": roster,
        "warnings": warnings,
    }


def _schedule_row_to_dict(r):
    try:
        shifts = json.loads(r["shifts_json"] or "[]")
        if not isinstance(shifts, list):
            shifts = []
    except (ValueError, TypeError):
        shifts = []
    try:
        raw_roster = r["roster_json"] if "roster_json" in r.keys() else "[]"
        roster = json.loads(raw_roster or "[]")
        if not isinstance(roster, list):
            roster = []
    except (ValueError, TypeError):
        roster = []
    try:
        warnings = json.loads(r["warnings_json"] or "[]")
        if not isinstance(warnings, list):
            warnings = []
    except (ValueError, TypeError):
        warnings = []

    emp_name = r["employee_name"] or ""
    owner_idx = None
    if roster and emp_name:
        owner_idx, _ = _match_owner_index(roster, preferred_name=emp_name)
    shifts = _compute_coworkers_for_shifts(shifts, roster, owner_idx=owner_idx, owner_emp_name=emp_name)

    calc = 0.0
    for sh in shifts:
        if sh.get("status") == "scheduled":
            d = _shift_duration_hours(sh.get("start_time"), sh.get("end_time"))
            if d is not None:
                calc += d
    img = r["image_path"]
    has_img = bool(img and os.path.isfile(img))
    return {
        "id": r["id"],
        "week_start": r["week_start"] or "",
        "week_end": r["week_end"] or "",
        "employee_name": emp_name,
        "store_number": r["store_number"] or "",
        "total_hours": r["total_hours"],
        "calculated_hours": round(calc, 2),
        "shifts": shifts,
        "roster": roster,
        "warnings": warnings,
        "has_image": has_img,
        "image_url": ("/api/schedules/%d/image" % r["id"]) if has_img else None,
        "source_model": r["source_model"] or "",
        "created_at": r["created_at"],
        "updated_at": r["updated_at"],
    }


def list_work_schedules():
    with db() as c:
        rows = c.execute(
            "SELECT * FROM work_schedules ORDER BY CASE WHEN week_start='' THEN 1 ELSE 0 END, week_start DESC, id DESC"
        ).fetchall()
    return [_schedule_row_to_dict(r) for r in rows]


def get_work_schedule(sid):
    sid = int(sid)
    with db() as c:
        r = c.execute("SELECT * FROM work_schedules WHERE id=?", (sid,)).fetchone()
    if not r:
        raise KeyError("schedule not found")
    return _schedule_row_to_dict(r)


def _save_schedule_image(blob, mime, week_start):
    ext = SCHEDULE_ALLOWED_MIME.get(mime, ".jpg")
    slug = _valid_iso_date(week_start) or time.strftime("%Y-%m-%d")
    fn = "schedule-%s-%s%s" % (slug, secrets.token_hex(4), ext)
    os.makedirs(SCHEDULES_DIR, mode=0o750, exist_ok=True)
    dest = os.path.join(SCHEDULES_DIR, fn)
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
    with os.fdopen(fd, "wb") as f:
        f.write(blob)
    return dest


def _remove_schedule_image(path):
    if not path:
        return
    try:
        base = os.path.realpath(SCHEDULES_DIR)
        real = os.path.realpath(path)
        if os.path.commonpath([base, real]) == base and os.path.isfile(real):
            os.remove(real)
    except (OSError, ValueError):
        pass


def create_work_schedule(raw, image_path=None, source_model="manual", is_ocr=False):
    norm = validate_and_normalize_schedule(raw, is_ocr=is_ocr)
    with db() as c:
        cur = c.execute(
            "INSERT INTO work_schedules(week_start, week_end, employee_name, store_number, total_hours, "
            "shifts_json, roster_json, warnings_json, image_path, source_model) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (norm["week_start"], norm["week_end"], norm["employee_name"], norm["store_number"],
             norm["total_hours"], json.dumps(norm["shifts"]), json.dumps(norm["roster"]),
             json.dumps(norm["warnings"]), image_path, str(source_model or "manual")[:80]),
        )
        sid = cur.lastrowid
    return get_work_schedule(sid)


def update_work_schedule(sid, patch):
    sid = int(sid)
    existing = get_work_schedule(sid)
    preferred_owner = None
    if "owner_employee_name" in patch and str(patch.get("owner_employee_name") or "").strip():
        preferred_owner = str(patch.get("owner_employee_name")).strip()
    roster_in = patch["roster"] if "roster" in patch else (patch["employees"] if "employees" in patch else existing["roster"])
    merged = {
        "employee_name": preferred_owner if preferred_owner else (patch["employee_name"] if "employee_name" in patch else existing["employee_name"]),
        "store_number": patch["store_number"] if "store_number" in patch else existing["store_number"],
        "week_start": patch["week_start"] if "week_start" in patch else existing["week_start"],
        "week_end": patch["week_end"] if "week_end" in patch else existing["week_end"],
        "total_hours": patch["total_hours"] if "total_hours" in patch else existing["total_hours"],
        "shifts": patch["shifts"] if ("shifts" in patch and not preferred_owner) else existing["shifts"],
        "roster": roster_in,
        "warnings": patch["warnings"] if "warnings" in patch else existing["warnings"],
    }
    norm = validate_and_normalize_schedule(merged, is_ocr=False, preferred_owner=preferred_owner)
    if preferred_owner and not norm.get("matched_owner"):
        raise ValueError("employee '%s' not found in roster" % preferred_owner[:60])
    with db() as c:
        c.execute(
            "UPDATE work_schedules SET week_start=?, week_end=?, employee_name=?, store_number=?, "
            "total_hours=?, shifts_json=?, roster_json=?, warnings_json=?, updated_at=datetime('now','localtime') WHERE id=?",
            (norm["week_start"], norm["week_end"], norm["employee_name"], norm["store_number"],
             norm["total_hours"], json.dumps(norm["shifts"]), json.dumps(norm["roster"]),
             json.dumps(norm["warnings"]), sid),
        )
    return get_work_schedule(sid)


def delete_work_schedule(sid):
    sid = int(sid)
    with db() as c:
        r = c.execute("SELECT image_path FROM work_schedules WHERE id=?", (sid,)).fetchone()
        if not r:
            raise KeyError("schedule not found")
        c.execute("DELETE FROM work_schedules WHERE id=?", (sid,))
    _remove_schedule_image(r["image_path"])
    return sid


def _schedule_ocr_prompt():
    return (
        "You are reading a photo or screenshot of a printed or digital retail/store weekly work schedule. "
        "Extract the ENTIRE weekly store schedule for ALL employees shown on the sheet — every single employee row "
        "and every day column (Mon-Sun or Sun-Sat) so we know both every shift AND who works together each day.\n"
        "Return strict JSON matching the provided schema:\n"
        "- Include store_number, week_start, and week_end if visible (ISO dates YYYY-MM-DD).\n"
        "- For each employee row in employees[], preserve the exact printed employee_name, their role/position if shown, "
        "and their printed total_hours if visible.\n"
        "- Inside each employee's shifts[], include one entry per day shown on the sheet:\n"
        "  * date: ISO YYYY-MM-DD whenever visible or derivable from the week header; otherwise null.\n"
        "  * day_of_week: one of Mon, Tue, Wed, Thu, Fri, Sat, Sun (or null).\n"
        "  * status: 'scheduled' for a shift, 'off' for OFF / blank day off / unavailable / requested off, "
        "'unknown' only if the cell is unreadable.\n"
        "  * start_time and end_time: convert ALL times to 24-hour HH:MM (e.g. '8:00 AM' -> '08:00', '1:30 PM' -> '13:30', '9:30p' -> '21:30').\n"
        "  * role: shift-specific role/job code if different from or shown in the cell (otherwise null).\n"
        "  * notes: brief cell note (e.g. 'REQ OFF', 'TRUCK', 'MOD') if shown; otherwise null.\n"
        "- If a cell is blurry, glare-covered, cropped, or uncertain, do NOT guess: set the uncertain field to null "
        "(use status='unknown' if unsure whether scheduled or off) and add a short explanation in warnings.\n"
        "- ONLY return employees: [] if the image is genuinely NOT a work schedule at all, and explain why in warnings."
    )


def _strip_json_fences(text):
    t = str(text or "").strip()
    fence = chr(96) * 3
    if t.startswith(fence):
        t = re.sub(r"^" + fence + r"(?:json)?\s*", "", t, flags=re.I)
        t = re.sub(r"\s*" + fence + r"$", "", t)
    return t.strip()


def _schedule_vision_candidates(settings):
    """Return ordered list of (url, model, is_native_gemini) to try for Vision OCR."""
    base = str((settings or {}).get("turbo_base_url") or "").strip().rstrip("/")
    cfg_model = str((settings or {}).get("turbo_model") or "").strip()
    if base and "generativelanguage.googleapis.com" not in base:
        if cfg_model:
            return [("%s/chat/completions" % base, cfg_model, False)]
    native_base = re.sub(r"/openai/?$", "", base) if "generativelanguage.googleapis.com" in base else "https://generativelanguage.googleapis.com/v1beta"
    models = []
    for m in list(SCHEDULE_OCR_MODELS) + ([cfg_model] if cfg_model.startswith("gemini-") and TURBO_MODEL_RE.match(cfg_model) else []) + [GEMINI_DEFAULT_MODEL]:
        if m and m not in models:
            models.append(m)
    return [("%s/models/%s:generateContent" % (native_base, urllib.parse.quote(m, safe="-._")), m, True) for m in models]


def _schedule_gemini_endpoint(settings):
    return _schedule_vision_candidates(settings)[0]


def parse_schedule_image(image_bytes, mime_type, settings=None):
    """Parse a full weekly store schedule image via Gemini Vision Structured Outputs with model fallback."""
    import base64
    if not image_bytes:
        raise ValueError("empty image upload")
    if len(image_bytes) > SCHEDULE_UPLOAD_MAX:
        raise ValueError("image too large (max 15 MB)")
    if mime_type not in SCHEDULE_ALLOWED_MIME:
        raise ValueError("unsupported image type (use JPEG, PNG, WEBP, or HEIC)")
    settings = settings or get_settings()
    key = turbo_key()
    if not key:
        raise ValueError("Gemini API key is not configured. Add your API key in Settings -> Turbo Brain to use Work Schedule OCR.")

    b64 = base64.b64encode(image_bytes).decode("ascii")
    candidates = _schedule_vision_candidates(settings)
    prompt = _schedule_ocr_prompt()

    raw_resp = None
    used_model = None
    used_native = True
    last_err = None

    for c_idx, (url, model, is_native_gemini) in enumerate(candidates):
        if is_native_gemini:
            payload = {
                "contents": [{
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {"inlineData": {"mimeType": mime_type, "data": b64}},
                    ],
                }],
                "generationConfig": {
                    "temperature": 0.1,
                    "maxOutputTokens": SCHEDULE_OCR_MAX_TOKENS,
                    "responseMimeType": "application/json",
                    "responseSchema": SCHEDULE_OCR_SCHEMA,
                    **({"thinkingConfig": {"thinkingBudget": 1024}} if ("2.5" in model or "gemini-3" in model) else {}),
                },
            }
            headers = {
                "Content-Type": "application/json",
                "x-goog-api-key": key,
                "User-Agent": "Gracie/" + VERSION,
            }
        else:
            payload = {
                "model": model,
                "temperature": 0.1,
                "max_tokens": SCHEDULE_OCR_MAX_TOKENS,
                "response_format": {"type": "json_object"},
                "messages": [{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": "data:%s;base64,%s" % (mime_type, b64)}},
                    ],
                }],
            }
            headers = {
                "Content-Type": "application/json",
                "Authorization": "Bearer " + key,
                "User-Agent": "Gracie/" + VERSION,
            }

        body = json.dumps(payload).encode("utf-8")
        try_next = False
        for attempt in (1, 2):
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=90) as resp:
                    raw_resp = resp.read().decode("utf-8", "replace")
                used_model = model
                used_native = is_native_gemini
                break
            except urllib.error.HTTPError as e:
                if e.code == 503 and attempt == 1:
                    time.sleep(1.5)
                    continue
                err_txt = ""
                try:
                    err_body = json.loads(e.read().decode("utf-8", "replace"))
                    err_txt = ((err_body.get("error") or {}).get("message") if isinstance(err_body.get("error"), dict) else str(err_body.get("error") or ""))[:200]
                except Exception:  # noqa: BLE001
                    err_txt = ""
                last_err = "Vision OCR failed (HTTP %d)%s" % (e.code, (": " + err_txt) if err_txt else "")
                print("schedule_ocr | %s | model=%s mime=%s bytes=%d" % (last_err[:180], model, mime_type, len(image_bytes)), flush=True)
                low_err = err_txt.lower()
                is_model_unavail = e.code == 404 or (
                    e.code == 400 and any(k in low_err for k in ("not found", "not supported", "invalid model", "unknown model", "deprecated"))
                )
                if is_model_unavail and c_idx + 1 < len(candidates):
                    try_next = True
                    break
                raise ValueError(last_err) from None
            except Exception as e:  # noqa: BLE001
                raise ValueError("Could not reach Gemini Vision API: %s" % str(e)[:160]) from None
        if raw_resp is not None:
            break
        if not try_next:
            break

    if raw_resp is None:
        raise ValueError(last_err or "Vision OCR failed across all configured models.")

    try:
        envelope = json.loads(raw_resp or "{}")
    except ValueError:
        raise ValueError("Vision OCR returned malformed response JSON.")

    truncated = False
    if used_native:
        cands = envelope.get("candidates") or []
        if not cands:
            raise ValueError("Vision OCR returned no candidates.")
        if str(cands[0].get("finishReason") or "").upper() == "MAX_TOKENS":
            truncated = True
        parts = ((cands[0].get("content") or {}).get("parts")) or []
        text = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict))
    else:
        choices = envelope.get("choices") or []
        if not choices:
            raise ValueError("Vision OCR returned no choices.")
        if str(choices[0].get("finish_reason") or "").lower() == "length":
            truncated = True
        text = str(((choices[0].get("message") or {}).get("content")) or "")

    text = _strip_json_fences(text)
    try:
        parsed_raw = json.loads(text)
    except ValueError:
        if truncated:
            raise ValueError("The schedule photo was too dense and the AI response got cut off. Try uploading a closer or straighter photo.")
        raise ValueError("Vision OCR did not return valid JSON.")

    if truncated and isinstance(parsed_raw, dict):
        parsed_raw.setdefault("warnings", []).append("Response hit the output limit — verify the bottom rows against the photo.")

    norm = validate_and_normalize_schedule(parsed_raw, is_ocr=True)
    norm["source_model"] = used_model or ""
    return norm


def parse_schedule_upload_request(handler, q):
    """Accept raw image/* binary, multipart form, or JSON {name, data} up to 15 MB."""
    ctype = (handler.headers.get("Content-Type") or "").lower()
    if ctype.startswith("image/"):
        try:
            length = int(handler.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            raise ValueError("empty image upload")
        if length > SCHEDULE_UPLOAD_MAX:
            raise ValueError("image too large (max 15 MB)")
        raw = b""
        while len(raw) < length:
            chunk = handler.rfile.read(min(262144, length - len(raw)))
            if not chunk:
                break
            raw += chunk
        return q.get("name", ["schedule"])[0], raw
    return parse_upload_request(handler, q)


def work_schedule_tool(week="current", day=""):
    """Tool helper for get_work_schedule: read saved schedules from gabriel.db."""
    all_scheds = list_work_schedules()
    if not all_scheds:
        return {"schedules": [], "note": "No work schedules saved yet."}
    wk = str(week or "current").strip().lower()
    dy = str(day or "").strip().lower()
    today_iso = time.strftime("%Y-%m-%d")
    tomorrow_iso = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")

    target_date = None
    target_dow = None
    if dy == "today":
        target_date = today_iso
    elif dy == "tomorrow":
        target_date = tomorrow_iso
    elif _valid_iso_date(dy):
        target_date = dy
    elif dy.rstrip(".") in SCHEDULE_DAY_MAP:
        target_dow = SCHEDULE_DAY_MAP[dy.rstrip(".")]

    chosen = []
    if wk == "all":
        chosen = all_scheds[:4]
    elif _valid_iso_date(wk):
        chosen = [sc for sc in all_scheds if (sc["week_start"] and sc["week_end"] and sc["week_start"] <= wk <= sc["week_end"])
                  or any(sh.get("date") == wk for sh in sc["shifts"])]
    elif wk == "next":
        future = sorted([sc for sc in all_scheds if sc["week_start"] and sc["week_start"] > today_iso],
                        key=lambda x: x["week_start"])
        chosen = future[:1] if future else all_scheds[:1]
    else:
        ref = target_date or today_iso
        exact = [sc for sc in all_scheds if (sc["week_start"] and sc["week_end"] and sc["week_start"] <= ref <= sc["week_end"])
                 or any(sh.get("date") == ref for sh in sc["shifts"])]
        chosen = exact[:1] if exact else all_scheds[:1]

    if target_date or target_dow:
        filtered = []
        for sc in chosen:
            hits = [sh for sh in sc["shifts"]
                    if (target_date and sh.get("date") == target_date)
                    or (target_dow and sh.get("day_of_week") == target_dow)]
            if hits:
                sc_copy = dict(sc, shifts=hits)
                filtered.append(sc_copy)
        if filtered:
            chosen = filtered
    return {"schedules": chosen, "today": today_iso, "filter_day": day or None, "filter_week": week or "current"}


def format_schedule_for_llm(data):
    scheds = (data or {}).get("schedules") or []
    if not scheds:
        return "No saved work schedule found."
    lines = []
    for sc in scheds:
        hdr = "Week %s to %s" % (sc.get("week_start") or "?", sc.get("week_end") or "?")
        if sc.get("store_number"):
            hdr += " (Store #%s)" % sc["store_number"]
        if sc.get("employee_name"):
            hdr += " — %s" % sc["employee_name"]
        hrs = sc.get("total_hours") if sc.get("total_hours") is not None else sc.get("calculated_hours")
        if hrs is not None:
            hdr += " — %.2f hrs" % float(hrs)
            if sc.get("total_hours") is not None and abs(float(sc["total_hours"]) - float(sc.get("calculated_hours") or 0)) > 0.5:
                hdr += " (calculated: %.2f)" % float(sc.get("calculated_hours") or 0)
        lines.append(hdr)
        for sh in sc.get("shifts") or []:
            lbl = "%s %s" % (sh.get("day_of_week") or "", sh.get("date") or "")
            lbl = lbl.strip() or "Day"
            st = sh.get("status")
            if st == "off":
                desc = "OFF"
            elif st == "scheduled" and sh.get("start_time") and sh.get("end_time"):
                dur = _shift_duration_hours(sh["start_time"], sh["end_time"])
                desc = "%s - %s (%.2fh)" % (_fmt_12h(sh["start_time"]), _fmt_12h(sh["end_time"]), dur or 0)
            elif st == "scheduled":
                desc = "Scheduled (time missing — check photo)"
            else:
                desc = "UNKNOWN (check photo)"
            if sh.get("role"):
                desc += " [%s]" % sh["role"]
            if sh.get("notes"):
                desc += " — %s" % sh["notes"]
            lines.append("  - %s: %s" % (lbl, desc))
            cws = sh.get("coworkers") or []
            if cws:
                cw_parts = []
                for cw in cws[:10]:
                    if cw.get("start_time") and cw.get("end_time"):
                        rng = "%s–%s" % (cw["start_time"], cw["end_time"])
                    else:
                        rng = "time TBD"
                    tag = ", overlaps" if cw.get("overlaps") else ""
                    cw_parts.append("%s (%s%s)" % (cw.get("name") or "Staff", rng, tag))
                cw_lbl = "Working with" if st == "scheduled" else "Crew working"
                lines.append("    %s: %s" % (cw_lbl, ", ".join(cw_parts)))
        for w in (sc.get("warnings") or [])[:3]:
            lines.append("  ! Warning: %s" % w)
    return "\n".join(lines)[:3600]


def init_v23():
    os.makedirs(UPLOADS_DIR, mode=0o700, exist_ok=True)
    try:
        os.chmod(UPLOADS_DIR, 0o700)
    except OSError:
        pass
    with db() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS conversations(
              id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL,
              created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
              updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime')));
            CREATE TABLE IF NOT EXISTS uploads(
              id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL,
              ext TEXT NOT NULL, text TEXT, note TEXT, created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')));
            """
        )
        cols = {r[1] for r in c.execute("PRAGMA table_info(messages)")}
        if "conversation_id" not in cols:
            c.execute("ALTER TABLE messages ADD COLUMN conversation_id INTEGER")
        if "attachments" not in cols:
            c.execute("ALTER TABLE messages ADD COLUMN attachments TEXT")
        c.execute("CREATE INDEX IF NOT EXISTS messages_conv ON messages(conversation_id, id)")
        if "mode" not in {r[1] for r in c.execute("PRAGMA table_info(conversations)")}:
            c.execute("ALTER TABLE conversations ADD COLUMN mode TEXT")   # v2.3.7: 'gabriel' (NULL) or 'nsfw'
        conv_cols = {r[1] for r in c.execute("PRAGMA table_info(conversations)")}
        if "mood" not in conv_cols:
            c.execute("ALTER TABLE conversations ADD COLUMN mood TEXT DEFAULT 'content'")
        if "mood_strength" not in conv_cols:
            c.execute("ALTER TABLE conversations ADD COLUMN mood_strength INTEGER DEFAULT 42")
        if "mood_reason" not in conv_cols:
            c.execute("ALTER TABLE conversations ADD COLUMN mood_reason TEXT DEFAULT ''")
        if "mood_updated_at" not in conv_cols:
            c.execute("ALTER TABLE conversations ADD COLUMN mood_updated_at TEXT")
        if not c.execute("SELECT 1 FROM conversations LIMIT 1").fetchone():
            first = c.execute("SELECT MIN(created_at), MAX(created_at) FROM messages").fetchone()
            c.execute("INSERT INTO conversations(title, created_at, updated_at) VALUES('Main Chat', "
                      "COALESCE(?, datetime('now','localtime')), COALESCE(?, datetime('now','localtime')))", (first[0], first[1]))
        main_id = c.execute("SELECT id FROM conversations ORDER BY id LIMIT 1").fetchone()[0]
        c.execute("UPDATE messages SET conversation_id=? WHERE conversation_id IS NULL", (main_id,))
    for pth in (DB_PATH, DB_PATH + "-wal", DB_PATH + "-shm"):
        try:
            if os.path.exists(pth):
                os.chmod(pth, 0o600)
        except OSError:
            pass


# ---- threads

def latest_conversation_id(c=None):
    def q(cc):
        r = cc.execute("SELECT id FROM conversations ORDER BY updated_at DESC, id DESC LIMIT 1").fetchone()
        if r:
            return r[0]
        return cc.execute("INSERT INTO conversations(title) VALUES('New Chat')").lastrowid
    if c is not None:
        return q(c)
    with db() as cc:
        return q(cc)


def conversation_for_mode(cid, kind):
    """v2.3.7: Gabriel (default/turbo) and NSFW mode never share a chat thread. A thread takes the kind of its first
    message; sending in the other kind starts a fresh thread. Returns (conversation_id, forked)."""
    with db() as c:
        r = c.execute("SELECT mode, (SELECT COUNT(*) FROM messages m WHERE m.conversation_id=v.id) AS n "
                      "FROM conversations v WHERE id=?", (cid,)).fetchone()
        have = (r["mode"] if r else None) or "gabriel"
        if r and r["n"] == 0:
            c.execute("UPDATE conversations SET mode=? WHERE id=?", (kind, cid))
            return cid, False
        if r and have == kind:
            return cid, False
        new_id = c.execute("INSERT INTO conversations(title, mode) VALUES('New Chat', ?)", (kind,)).lastrowid
        return new_id, True


def resolve_conversation(cid, c=None):
    if cid in (None, "", "null", "undefined"):
        return latest_conversation_id(c)
    try:
        cid = int(cid)
    except (TypeError, ValueError):
        raise ValueError("invalid conversation id")

    def q(cc):
        if not cc.execute("SELECT 1 FROM conversations WHERE id=?", (cid,)).fetchone():
            raise KeyError("chat not found")
        return cid
    if c is not None:
        return q(c)
    with db() as cc:
        return q(cc)


def _clean_title(t):
    t = re.sub(r"\s+", " ", str(t or "")).strip()
    if not t:
        raise ValueError("a chat title can't be empty")
    return t[:80]


def title_from_message(text):
    line = next((ln for ln in str(text or "").splitlines() if ln.strip()), "")
    line = re.sub(r"[*_#>\x60]+", "", line)
    line = re.sub(r"\s+", " ", line).strip(" \t\"'“”‘’.,;:!?-–—")
    if not line:
        return ""
    if len(line) > 45:
        cut = line[:45]
        if " " in cut[20:]:
            cut = cut[:cut.rfind(" ")]
        line = cut.rstrip(" .,;:!?-") + "…"
    return line[:1].upper() + line[1:]


def conversations_list():
    with db() as c:
        rows = c.execute(
            "SELECT v.id, v.title, v.created_at, v.updated_at, COALESCE(v.mode, 'gabriel') AS mode, "
            "(SELECT COUNT(*) FROM messages m WHERE m.conversation_id=v.id) AS message_count, "
            "(SELECT content FROM messages m WHERE m.conversation_id=v.id ORDER BY id DESC LIMIT 1) AS last, "
            "(SELECT attachments FROM messages m WHERE m.conversation_id=v.id ORDER BY id DESC LIMIT 1) AS last_atts, "
            "(SELECT role FROM messages m WHERE m.conversation_id=v.id ORDER BY id DESC LIMIT 1) AS last_role "
            "FROM conversations v ORDER BY v.updated_at DESC, v.id DESC").fetchall()
    out = []
    for r in rows:
        d = dict(r)
        last = re.sub(r"\s+", " ", d.pop("last") or "").strip()
        atts = d.pop("last_atts")
        if not last and atts:
            try:
                last = "📎 " + ", ".join(a.get("name", "file") for a in json.loads(atts))
            except ValueError:
                pass
        d["preview"] = (("You: " if d.pop("last_role") == "user" else "") + last)[:120]
        out.append(d)
    return out


def conversation_create(title=None):
    t = _clean_title(title) if str(title or "").strip() else "New Chat"
    with db() as c:
        # reuse an existing empty "New Chat" instead of piling up blank threads
        if t == "New Chat":
            r = c.execute("SELECT id FROM conversations v WHERE title='New Chat' AND NOT EXISTS "
                          "(SELECT 1 FROM messages m WHERE m.conversation_id=v.id) ORDER BY id DESC LIMIT 1").fetchone()
            if r:
                c.execute("UPDATE conversations SET updated_at=datetime('now','localtime') WHERE id=?", (r[0],))
                return conversation_get(r[0])
        cid = c.execute("INSERT INTO conversations(title) VALUES(?)", (t,)).lastrowid
    return conversation_get(cid)


def conversation_get(cid):
    with db() as c:
        r = c.execute("SELECT id, title, created_at, updated_at, COALESCE(mode, 'gabriel') AS mode, (SELECT COUNT(*) FROM messages m WHERE m.conversation_id=v.id) "
                      "AS message_count FROM conversations v WHERE id=?", (int(cid),)).fetchone()
    if not r:
        raise KeyError("chat not found")
    d = dict(r)
    ms = get_conv_mood(d["id"])
    d["mood"] = ms["mood"]; d["mood_level"] = ms["level"]; d["mood_reason"] = ms["reason"]
    return d


def conversation_rename(cid, title):
    t = _clean_title(title)
    with db() as c:
        if not c.execute("SELECT 1 FROM conversations WHERE id=?", (int(cid),)).fetchone():
            raise KeyError("chat not found")
        c.execute("UPDATE conversations SET title=? WHERE id=?", (t, int(cid)))
    return conversation_get(cid)


def conversation_delete(cid):
    cid = int(cid)
    with db() as c:
        if not c.execute("SELECT 1 FROM conversations WHERE id=?", (cid,)).fetchone():
            raise KeyError("chat not found")
        try:
            n = c.execute("DELETE FROM messages WHERE conversation_id=?", (cid,)).rowcount
        except sqlite3.DatabaseError:
            c.execute("INSERT INTO messages_fts(messages_fts) VALUES('rebuild')")
            n = c.execute("DELETE FROM messages WHERE conversation_id=?", (cid,)).rowcount
        c.execute("DELETE FROM conversations WHERE id=?", (cid,))
        left = c.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
        new_id = None
        if left == 0:
            new_id = c.execute("INSERT INTO conversations(title) VALUES('New Chat')").lastrowid
    return {"deleted": cid, "messages_deleted": n, "current": conversation_get(new_id or latest_conversation_id())}


def maybe_autotitle(cid, text, attachments=None):
    with db() as c:
        r = c.execute("SELECT title FROM conversations WHERE id=?", (cid,)).fetchone()
        if not r or r[0] not in ("New Chat", ""):
            return None
        n = c.execute("SELECT COUNT(*) FROM messages WHERE conversation_id=? AND role='user'", (cid,)).fetchone()[0]
        if n > 1:
            return None
        t = title_from_message(text)
        if not t and attachments:
            t = title_from_message(attachments[0].get("name", ""))
        if not t:
            return None
        c.execute("UPDATE conversations SET title=? WHERE id=?", (t, cid))
        return t


def _make_msg_snippet(content, q, width=160):
    txt = re.sub(r"\s+", " ", content or "").strip()
    ql = (q or "").lower()
    i = txt.lower().find(ql) if ql else -1
    if i < 0 and ql:
        for tok in re.findall(r"[a-z0-9]{2,}", ql):
            pos = txt.lower().find(tok)
            if pos >= 0:
                i = pos
                break
    lead = min(50, width // 3)
    start = max(0, i - lead) if i >= 0 else 0
    snip = ("…" if start else "") + txt[start:start + width] + ("…" if len(txt) > start + width else "")
    return snip, i < 0


def chat_search(q, limit=40, mode=None):
    """FTS5-backed chat search (with LIKE fallback), optionally filtered by conversation mode (gabriel|nsfw)."""
    q = re.sub(r"\s+", " ", str(q or "")).strip()[:120]
    if not q:
        return []
    lim = max(1, min(100, int(limit or 40)))
    mode_filter = mode if mode in ("gabriel", "nsfw") else None
    rows = []
    fq = fts_query(q)
    with db() as c:
        if fq:
            try:
                if mode_filter:
                    rows = c.execute(
                        "SELECT m.id AS message_id, m.role, m.content, m.created_at, v.id AS conversation_id, v.title, COALESCE(v.mode,'gabriel') AS mode "
                        "FROM messages_fts JOIN messages m ON m.id=messages_fts.rowid JOIN conversations v ON v.id=m.conversation_id "
                        "WHERE messages_fts MATCH ? AND COALESCE(v.mode,'gabriel')=? ORDER BY bm25(messages_fts), m.id DESC LIMIT ?",
                        (fq, mode_filter, lim)).fetchall()
                else:
                    rows = c.execute(
                        "SELECT m.id AS message_id, m.role, m.content, m.created_at, v.id AS conversation_id, v.title, COALESCE(v.mode,'gabriel') AS mode "
                        "FROM messages_fts JOIN messages m ON m.id=messages_fts.rowid JOIN conversations v ON v.id=m.conversation_id "
                        "WHERE messages_fts MATCH ? ORDER BY bm25(messages_fts), m.id DESC LIMIT ?",
                        (fq, lim)).fetchall()
            except sqlite3.Error:
                rows = []
        seen_ids = {r["message_id"] for r in rows}
        if len(rows) < lim:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            if mode_filter:
                more = c.execute(
                    "SELECT m.id AS message_id, m.role, m.content, m.created_at, v.id AS conversation_id, v.title, COALESCE(v.mode,'gabriel') AS mode "
                    "FROM messages m JOIN conversations v ON v.id=m.conversation_id "
                    "WHERE COALESCE(v.mode,'gabriel')=? AND (m.content LIKE ? ESCAPE '\\' OR v.title LIKE ? ESCAPE '\\') ORDER BY m.id DESC LIMIT ?",
                    (mode_filter, like, like, lim)).fetchall()
            else:
                more = c.execute(
                    "SELECT m.id AS message_id, m.role, m.content, m.created_at, v.id AS conversation_id, v.title, COALESCE(v.mode,'gabriel') AS mode "
                    "FROM messages m JOIN conversations v ON v.id=m.conversation_id "
                    "WHERE m.content LIKE ? ESCAPE '\\' OR v.title LIKE ? ESCAPE '\\' ORDER BY m.id DESC LIMIT ?",
                    (like, like, lim)).fetchall()
            for r in more:
                if r["message_id"] not in seen_ids:
                    rows.append(r)
                    seen_ids.add(r["message_id"])
                    if len(rows) >= lim:
                        break
    out = []
    for r in rows:
        snip, tmatch = _make_msg_snippet(r["content"], q, 160)
        out.append({"conversation_id": r["conversation_id"], "title": r["title"], "mode": r["mode"], "message_id": r["message_id"],
                    "role": r["role"], "snippet": snip, "created_at": r["created_at"], "title_match": tmatch})
    return out


def search_past_chats(query, mode_kind="gabriel", exclude_cid=None, limit=4, snippet_chars=180, total_cap=900):
    """Mode-isolated past-chat FTS5 search for agent recall (Gabriel never sees NSFW chats or the active thread)."""
    if mode_kind not in ("gabriel", "nsfw"):
        mode_kind = "gabriel"
    q = re.sub(r"\s+", " ", str(query or "")).strip()[:160]
    if not q:
        return {"query": q, "results": [], "mode": mode_kind}
    excl = None
    if exclude_cid is not None and str(exclude_cid).strip() != "":
        try:
            excl = int(exclude_cid)
        except (ValueError, TypeError):
            excl = None
    raw = chat_search(q, limit=max(16, limit * 4), mode=mode_kind)
    results, used = [], 0
    for r in raw:
        if r.get("mode") != mode_kind:
            continue
        if excl is not None and int(r.get("conversation_id") or -1) == excl:
            continue
        snip = r["snippet"]
        if len(snip) > snippet_chars:
            snip = snip[:snippet_chars - 1].rstrip() + "…"
        if used + len(snip) > total_cap and results:
            break
        results.append({"conversation_id": r["conversation_id"], "title": r["title"], "role": r["role"],
                        "created_at": r["created_at"], "snippet": snip})
        used += len(snip)
        if len(results) >= limit:
            break
    return {"query": q, "mode": mode_kind, "results": results, "chars": used}


# ---- uploads & text extraction

def _sniff_image(data):
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1", b"ftyphevc", b"ftypmsf1"):
        return "image/heic"
    return None


def _pdf_bytes_text(data):
    import tempfile
    if not shutil.which("pdftotext"):
        return "", "PDF text extraction isn't available on this Pi (pdftotext missing)."
    fd, tmp = tempfile.mkstemp(suffix=".pdf", dir=UPLOADS_DIR)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        rc, out, err = run(["pdftotext", "-q", "-l", "40", "-enc", "UTF-8", tmp, "-"], 60)
        if rc != 0:
            return "", "Couldn't read text from this PDF (it may be scanned or password-protected)."
        return out, None
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def _docx_bytes_text(data):
    import io
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > 40 * 1024 ** 2:
                return "", "This Word file is too large to read."
            xml = z.read("word/document.xml").decode("utf-8", "replace")
    except (zipfile.BadZipFile, KeyError):
        return "", "This doesn't look like a valid .docx file."
    xml = re.sub(r"<w:tab/>", "\t", xml)
    xml = re.sub(r"<w:br/>", "\n", xml)
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"</w:tc>", "\t", xml)
    return html.unescape(re.sub(r"<[^>]+>", "", xml)), None


def _html_text(s):
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h\d>|</tr>", "\n", s)
    return html.unescape(re.sub(r"<[^>]+>", "", s))


def extract_doc_text(name, data, cap=CHAT_TEXT_CAP):
    ext = os.path.splitext(name)[1].lower()
    note = None
    if ext == ".pdf":
        text, note = _pdf_bytes_text(data)
    elif ext == ".docx":
        text, note = _docx_bytes_text(data)
    elif ext in TEXT_DOC_EXT:
        if b"\x00" in data[:4096]:
            return "", "This file looks binary, so there's no readable text."
        text = data.decode("utf-8", "replace")
        if ext in (".html", ".htm"):
            text = _html_text(text)
    else:
        return "", "Unsupported file type."
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    truncated = len(text) > cap
    if truncated:
        text = text[:cap].rstrip() + "\n… [truncated]"
    if not text and not note:
        note = "No readable text found in this file."
    return text, note


def clean_upload_name(name):
    n = unquote(str(name or "")).replace("\\", "/").split("/")[-1]
    n = _BAD_NAME.sub("_", n)
    n = re.sub(r"\s+", " ", n).strip().lstrip(".").strip()
    if not n:
        n = "upload"
    if len(n.encode()) > 150:
        base, ext = os.path.splitext(n)
        n = base[:100].rstrip() + ext[:12]
    return n


def store_chat_upload(name, data, allow_ext=None):
    if not data:
        raise ValueError("the file is empty")
    if len(data) > CHAT_UPLOAD_MAX:
        raise ValueError("file too large (max 15 MB)")
    name = clean_upload_name(name)
    ext = os.path.splitext(name)[1].lower()
    img = _sniff_image(data)
    note = None
    if img == "image/heic":
        try:
            import io
            from PIL import Image
            im = Image.open(io.BytesIO(data)).convert("RGB")
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=85)
            data, img = buf.getvalue(), "image/jpeg"
        except Exception:  # noqa: BLE001
            raise ValueError("HEIC photos can't be read here — send a JPEG or PNG (the app converts iPhone photos automatically)")
    if img:
        kind, mime = "image", img
        ext = IMG_MIME[img]
        if os.path.splitext(name)[1].lower() not in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
            name = os.path.splitext(name)[0] + ext
        text = None
    else:
        allowed = allow_ext or DOC_EXT
        if ext not in allowed:
            raise ValueError("unsupported file type%s — use photos, PDF, Word (.docx), or text/code files" % (" (%s)" % ext if ext else ""))
        kind = "text"
        mime = "application/pdf" if ext == ".pdf" else ("application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                                                        if ext == ".docx" else "text/plain")
        text, note = extract_doc_text(name, data)
    uid = uuid.uuid4().hex
    path = os.path.join(UPLOADS_DIR, uid + ext)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    with db() as c:
        c.execute("INSERT INTO uploads(id, name, kind, mime, size, ext, text, note) VALUES(?,?,?,?,?,?,?,?)",
                  (uid, name, kind, mime, len(data), ext, text, note))
    return upload_public(uid)


def upload_record(uid):
    if not UPLOAD_ID_RE.match(str(uid or "")):
        raise ValueError("invalid upload id")
    with db() as c:
        r = c.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
    if not r:
        raise KeyError("upload not found")
    return dict(r)


def upload_public(uid):
    r = upload_record(uid)
    text = r["text"] or ""
    return {"id": r["id"], "name": r["name"], "kind": r["kind"], "mime": r["mime"], "size": r["size"],
            "url": "/api/uploads/" + r["id"], "preview_text": text[:300], "chars": len(text), "note": r["note"]}


def parse_upload_request(handler, q):
    """Returns (filename, bytes) from a multipart form or a JSON {name, data(base64|data URL)} body."""
    ctype = handler.headers.get("Content-Type") or ""
    try:
        length = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        length = 0
    if length <= 0:
        raise ValueError("empty upload")
    if length > CHAT_UPLOAD_MAX * 4 // 3 + 64 * 1024:
        raise ValueError("file too large (max 15 MB)")
    raw = b""
    while len(raw) < length:   # sockets may deliver the body in pieces
        chunk = handler.rfile.read(min(262144, length - len(raw)))
        if not chunk:
            break
        raw += chunk
    if ctype.lower().startswith("multipart/form-data"):
        msg = BytesParser(policy=EMAIL_HTTP).parsebytes(b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + raw)
        for part in msg.iter_parts():
            fn = part.get_filename()
            if fn:
                return fn, part.get_payload(decode=True) or b""
        raise ValueError("no file in upload")
    try:
        b = json.loads(raw.decode("utf-8") or "{}")
    except ValueError:
        raise ValueError("upload must be multipart or JSON")
    data = str(b.get("data") or "")
    if data.startswith("data:"):
        data = data.split(",", 1)[-1]
    try:
        import base64
        blob = base64.b64decode(data, validate=False)
    except Exception:  # noqa: BLE001
        raise ValueError("invalid base64 data")
    return b.get("name") or q.get("name", ["upload"])[0], blob


def resolve_attachments(ids):
    if not ids:
        return []
    if isinstance(ids, str):
        ids = [ids]
    if not isinstance(ids, list):
        raise ValueError("attachments must be a list of upload ids")
    out, seen = [], set()
    for uid in ids[:MAX_ATTACHMENTS + 1]:
        uid = uid.get("id") if isinstance(uid, dict) else uid
        if uid in seen:
            continue
        seen.add(uid)
        r = upload_record(uid)
        out.append({"id": r["id"], "name": r["name"], "kind": r["kind"], "mime": r["mime"], "size": r["size"],
                    "url": "/api/uploads/" + r["id"]})
    if len(out) > MAX_ATTACHMENTS:
        raise ValueError("up to %d attachments per message" % MAX_ATTACHMENTS)
    return out


def attachment_context(atts, cap_each=6000, cap_total=10000):
    """Text block describing attached documents for the model."""
    blocks, total = [], 0
    for a in atts:
        if a["kind"] != "text":
            continue
        r = upload_record(a["id"])
        t = (r["text"] or "").strip()
        if not t:
            blocks.append('[Attached file "%s": %s]' % (a["name"], r["note"] or "no readable text"))
            continue
        room = max(0, min(cap_each, cap_total - total))
        cut = t[:room]
        total += len(cut)
        blocks.append('[Attached file "%s"%s]\n%s\n[End of attached file]' % (
            a["name"], " (truncated)" if len(cut) < len(t) else "", cut))
    return "\n\n".join(blocks)


def image_data_urls(atts):
    import base64
    out = []
    for a in atts:
        if a["kind"] != "image":
            continue
        r = upload_record(a["id"])
        path = os.path.join(UPLOADS_DIR, r["id"] + r["ext"])
        try:
            with open(path, "rb") as f:
                out.append("data:%s;base64,%s" % (r["mime"], base64.b64encode(f.read()).decode()))
        except OSError:
            pass
    return out


# ---- knowledge base uploads

def kb_upload(name, data):
    name = clean_upload_name(name)
    ext = os.path.splitext(name)[1].lower()
    if ext not in KB_UPLOAD_EXT:
        raise ValueError("unsupported file type — upload .txt, .md, .pdf, .docx, .csv or .json")
    if not data:
        raise ValueError("the file is empty")
    if len(data) > CHAT_UPLOAD_MAX:
        raise ValueError("file too large (max 15 MB)")
    text, note = extract_doc_text(name, data, cap=KB_TEXT_CAP)
    if len(text.strip()) < 3:
        raise ValueError(note or "no readable text found in this file")
    os.makedirs(GABRIEL_KB_DIR, exist_ok=True)
    base, e = os.path.splitext(name)
    dest, i = os.path.join(GABRIEL_KB_DIR, name), 1
    while os.path.exists(dest):
        dest = os.path.join(GABRIEL_KB_DIR, "%s (%d)%s" % (base, i, e))
        i += 1
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    mtime = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(os.stat(dest).st_mtime))
    r = kb_save(os.path.splitext(os.path.basename(dest))[0], text, "gabrielkb,upload," + ext.lstrip("."), "usb-doc", dest)
    with db() as c:   # same mtime stamp kb_index_usb uses, so the next re-index sees it as unchanged
        c.execute("UPDATE knowledge SET updated_at=? WHERE id=?", (mtime, r["id"]))
    return {"item": {"id": r["id"], "title": r["title"]}, "file": dest.replace(USB + "/files/", "USB/"),
            "chars": len(text), "note": note, "kb": kb_stats()}


def kb_title_for_reply(content, fallback=""):
    lines = [ln.strip() for ln in str(content or "").splitlines() if ln.strip()]
    pick = next((ln for ln in lines if ln.startswith("#")), lines[0] if lines else "")
    pick = re.sub(r"[*_#>\x60]+", "", pick)
    pick = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", pick)
    pick = re.sub(r"\s+", " ", pick).strip(" -:.")
    if len(pick) < 3:
        pick = fallback or "Saved reply"
    if len(pick) > 80:
        cut = pick[:80]
        pick = (cut[:cut.rfind(" ")] if " " in cut[30:] else cut).rstrip(" .,;:-") + "…"
    return pick


STATIC_TYPES = {".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8", ".png": "image/png", ".svg": "image/svg+xml",
                ".webmanifest": "application/manifest+json", ".json": "application/json"}


_STATIC_CACHE = {}   # perf: path -> ((path, mtime_ns, size), raw bytes, gzip bytes); auto-refreshes when a file changes


class Handler(BaseHTTPRequestHandler):
    server_version = "Gracie/" + VERSION
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt, *args):
        # one compact access line per request (journalctl -u gabriel); Tailscale Serve adds the device/user headers
        try:
            ua = (self.headers.get("User-Agent") or "-")[:60] if self.headers else "-"
            who = (self.headers.get("Tailscale-User-Login") or "-") if self.headers else "-"
            print("%s | %s | %s" % (fmt % args, who, ua), flush=True)
        except Exception:  # noqa: BLE001
            pass

    def _gzip_ok(self, n):
        return n > 1024 and "gzip" in (self.headers.get("Accept-Encoding") or "").lower()

    def _json(self, obj, code=200, extra=None):
        body = json.dumps(obj, default=str).encode()
        gz = self._gzip_ok(len(body))
        if gz:
            body = gzip.compress(body, 5)
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        if gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 200000:
            raise ValueError("request too large")
        raw = self.rfile.read(n) if n else b""
        return json.loads(raw.decode() or "{}")

    def _static(self, path):
        if path == "/":
            path = "/index.html"
        name = os.path.basename(path)
        full = os.path.join(STATIC, name)
        ext = os.path.splitext(name)[1]
        if ext not in STATIC_TYPES or not os.path.isfile(full):
            return self._json({"error": "not found"}, 404)
        st = os.stat(full)
        key = (full, st.st_mtime_ns, st.st_size)
        hit = _STATIC_CACHE.get(full)
        if not hit or hit[0] != key:
            with open(full, "rb") as f:
                raw = f.read()
            gzd = gzip.compress(raw, 6) if ext in (".html", ".js", ".css", ".webmanifest", ".json", ".svg") and len(raw) > 1024 else None
            hit = (key, raw, gzd)
            _STATIC_CACHE[full] = hit
        _, data, gzd = hit
        use_gz = gzd is not None and "gzip" in (self.headers.get("Accept-Encoding") or "").lower()
        if use_gz:
            data = gzd
        versioned = "v=" in (urlparse(self.path).query or "")
        if ext in (".html", ".webmanifest"):
            cc = "no-cache"
        elif ext in (".js", ".css"):
            cc = "public, max-age=86400" if versioned else "no-cache"
        else:
            cc = "public, max-age=86400"
        self.send_response(200)
        self.send_header("Content-Type", STATIC_TYPES[ext])
        if use_gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cc)
        self.send_header("Last-Modified", time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(st.st_mtime)))
        self.end_headers()
        self.wfile.write(data)

    def _route(self, method):
        u = urlparse(self.path)
        p = u.path.rstrip("/") or "/"
        q = parse_qs(u.query)
        try:
            if method == "GET":
                if not p.startswith("/api/"):
                    return self._static(p)
                if p == "/api/health":
                    return self._json(health())
                if p == "/api/vitals":
                    return self._json(ttl_cached("vitals", 4, lambda: {"vitals": get_pi_vitals(), "services": check_services()}))
                if p == "/api/containers":
                    return self._json({"containers": get_containers()})
                m = re.match(r"^/api/containers/([^/]+)/logs$", p)
                if m:
                    return self._json(get_container_logs(unquote(m.group(1)), int(q.get("lines", ["30"])[0])))
                if p == "/api/maidbot":
                    return self._json(get_maid_bot_status())
                if p == "/api/downloads":
                    return self._json(media_dl.list_jobs(int(q.get("limit", ["20"])[0] or 20)))
                if p == "/api/usb":
                    return self._json(browse_usb_files(q.get("path", [""])[0]))
                if p == "/api/history":
                    want = q.get("conversation_id", [None])[0]
                    cid = resolve_conversation(want)
                    return self._json({"messages": history(int(q.get("limit", ["200"])[0]), cid),
                                       "conversation": conversation_get(cid)})
                if p == "/api/conversations":
                    return self._json({"conversations": conversations_list(), "current": latest_conversation_id()})
                if p == "/api/chat/search":
                    return self._json({"results": chat_search(q.get("q", [""])[0], q.get("limit", ["40"])[0], q.get("mode", [None])[0])})
                m = re.match(r"^/api/uploads/([0-9a-f]{32})$", p)
                if m:
                    return self._serve_upload(m.group(1))
                if p == "/api/memories":
                    return self._json({"memories": list_memories_db(q.get("q", [""])[0].strip() or None)})
                if p == "/api/settings":
                    return self._json({"settings": get_settings(), "base_persona": AGENT_PERSONA, "nsfw_persona": NSFW_PERSONA,
                                       "brain_modes": BRAIN_MODES, "brain_mode": brain_mode(get_settings()), "nsfw_default_model": NSFW_DEFAULT_MODEL,
                                       "permissions": PERMS, "defaults": DEFAULT_SETTINGS, "version": VERSION,
                                       "allowed_moods": list(ALLOWED_MOODS), "theme_modes": list(THEME_MODES), "mood_meta": {k: {"label": v["label"], "bg": v["bg"]} for k, v in MOOD_META.items()},
                                       "turbo_presets": TURBO_PRESETS, "turbo_model_presets": TURBO_MODEL_PRESETS, "engine": engine_info(), **turbo_key_public()})
                if p == "/api/apps":
                    return self._json(get_apps())
                if p == "/api/knowledge":
                    src = q.get("source", [""])[0] or None
                    items = kb_search(q.get("q", [""])[0], int(q.get("limit", ["50"])[0]), src)
                    for it in items:
                        it.pop("score", None)
                    return self._json({"items": items, "stats": kb_stats()})
                m = re.match(r"^/api/knowledge/(\d+)$", p)
                if m:
                    return self._json({"item": kb_get(m.group(1))})
                if p == "/api/tailscale":
                    return self._json(get_tailnet_status())
                if p == "/api/files":
                    return self._json(list_files(q.get("root", ["usb-files"])[0], q.get("path", [""])[0]))
                if p == "/api/files/download":
                    return self._download(q.get("root", [""])[0], q.get("path", [""])[0])
                if p == "/api/ollama":
                    return self._json(ollama_runtime())
                if p == "/api/routines":
                    return self._json(routines_list())
                if p == "/api/schedules":
                    return self._json({"schedules": list_work_schedules()})
                m = re.match(r"^/api/schedules/(\d+)$", p)
                if m:
                    return self._json({"schedule": get_work_schedule(m.group(1))})
                m = re.match(r"^/api/schedules/(\d+)/image$", p)
                if m:
                    with db() as c:
                        r = c.execute("SELECT image_path FROM work_schedules WHERE id=?", (int(m.group(1)),)).fetchone()
                    if not r or not r["image_path"]:
                        return self._json({"error": "schedule image not found"}, 404)
                    base = os.path.realpath(SCHEDULES_DIR)
                    real = os.path.realpath(r["image_path"])
                    if os.path.commonpath([base, real]) != base or not os.path.isfile(real):
                        return self._json({"error": "schedule image not found"}, 404)
                    with open(real, "rb") as f:
                        data = f.read()
                    mime = _sniff_image(data) or "application/octet-stream"
                    self.send_response(200)
                    self.send_header("Content-Type", mime)
                    self.send_header("Content-Length", str(len(data)))
                    self.send_header("Content-Disposition", "inline")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Content-Security-Policy", "default-src 'none'; img-src 'self'; sandbox")
                    self.send_header("Cache-Control", "private, max-age=3600")
                    self.end_headers()
                    self.wfile.write(data)
                    return None
                if p == "/api/skills":
                    return self._json({"skills": skills_list()})
                if p == "/api/skills/match":
                    t0 = time.perf_counter()
                    mt = match_skill(q.get("q", [""])[0])
                    return self._json({"match": mt, "ms": round((time.perf_counter() - t0) * 1000, 2)})
                m = re.match(r"^/api/skills/(\d+)$", p)
                if m:
                    return self._json({"skill": skill_get(m.group(1))})
                if p == "/api/context":
                    if (q.get("mode", [""])[0] or "").lower() == "nsfw":
                        return self._json({"block": "", "docs": [], "memories": 0, "ms": 0, "terms": []})
                    cx = build_auto_context(q.get("q", [""])[0]) or {"block": "", "docs": [], "memories": [], "ms": 0, "terms": []}
                    return self._json({"block": cx["block"], "docs": [d["title"] for d in cx["docs"]],
                                       "memories": len(cx["memories"]), "ms": cx["ms"], "terms": cx.get("terms", [])})
                if p == "/api/export":
                    fn = "gracie-export-%s.json" % time.strftime("%Y%m%d-%H%M")
                    return self._json(export_all(), extra={"Content-Disposition": 'attachment; filename="%s"' % fn})
                return self._json({"error": "not found"}, 404)

            if method == "POST":
                if p == "/api/files/upload":
                    return self._upload(q)
                if p == "/api/upload/chunk":
                    return self._upload_chunk()
                if p == "/api/upload/abort":
                    return self._upload_abort()
                if p == "/api/files/mkdir":
                    b = self._body()
                    return self._json(make_folder(b.get("root", ""), b.get("path", ""), b.get("name", "")), 201)
                if p == "/api/knowledge/index":
                    return self._json(kb_index_usb())
                if p == "/api/knowledge":
                    b = self._body()
                    src = b.get("source") if b.get("source") in ("learned", "web", "note") else "note"
                    return self._json({"item": kb_save(b.get("title"), b.get("content"), b.get("tags", ""), src)}, 201)
                if p == "/api/schedules":
                    return self._json({"ok": True, "schedule": create_work_schedule(self._body())}, 201)
                if p == "/api/schedules/ocr":
                    name, blob = parse_schedule_upload_request(self, q)
                    if not blob:
                        return self._json({"ok": False, "error": "empty image upload"}, 400)
                    if len(blob) > SCHEDULE_UPLOAD_MAX:
                        return self._json({"ok": False, "error": "image too large (max 15 MB)"}, 400)
                    mime = _sniff_image(blob)
                    if mime not in SCHEDULE_ALLOWED_MIME:
                        return self._json({"ok": False, "error": "unsupported image format — upload a JPEG, PNG, WEBP, or HEIC photo"}, 400)
                    parsed = parse_schedule_image(blob, mime, get_settings())
                    has_roster_shifts = any(bool(e.get("shifts")) for e in (parsed.get("roster") or []))
                    if not parsed.get("shifts") and not has_roster_shifts:
                        msg = "; ".join(parsed.get("warnings") or []) or "Could not find any employee shifts in this image. Please upload a clearer photo of the weekly schedule."
                        print("schedule_ocr | 422 | mime=%s bytes=%d model=%s err=%s" % (mime, len(blob), parsed.get("source_model"), msg[:160]), flush=True)
                        return self._json({"ok": False, "error": msg, "warnings": parsed.get("warnings") or []}, 422)
                    img_path = None
                    try:
                        img_path = _save_schedule_image(blob, mime, parsed.get("week_start"))
                    except OSError:
                        parsed.setdefault("warnings", []).append("Schedule saved, but the original image could not be stored on disk.")
                    rec = create_work_schedule(parsed, image_path=img_path, source_model=parsed.get("source_model") or "gemini", is_ocr=False)
                    return self._json({"ok": True, "schedule": rec}, 201)
                if p == "/api/chat/upload":
                    name, blob = parse_upload_request(self, q)
                    return self._json(store_chat_upload(name, blob), 201)
                if p == "/api/knowledge/upload":
                    name, blob = parse_upload_request(self, q)
                    return self._json(kb_upload(name, blob), 201)
                if p == "/api/conversations":
                    return self._json({"conversation": conversation_create(self._body().get("title"))}, 201)
                if p == "/api/knowledge/save-reply":
                    b = self._body()
                    mid = b.get("message_id")
                    content, conv_title = str(b.get("content") or ""), ""
                    if mid:
                        with db() as c:
                            r = c.execute("SELECT m.content, m.role, v.title FROM messages m LEFT JOIN conversations v "
                                          "ON v.id=m.conversation_id WHERE m.id=?", (int(mid),)).fetchone()
                        if not r:
                            raise KeyError("message not found")
                        content, conv_title = r["content"], r["title"] or ""
                    content = content.strip()
                    if not content:
                        raise ValueError("nothing to save")
                    title = str(b.get("title") or "").strip() or kb_title_for_reply(content, conv_title)
                    with db() as c:
                        dup = c.execute("SELECT id, title FROM knowledge WHERE source='note' AND content=?", (content[:KB_TEXT_CAP],)).fetchone()
                    if dup:
                        return self._json({"item": dict(dup), "duplicate": True})
                    return self._json({"item": kb_save(title, content, "saved-reply,chat", "note")}, 201)
                if p == "/api/chat/stream":
                    b = self._body()
                    return self._stream(b.get("message", ""), b.get("conversation_id"), b.get("attachments"))
                if p == "/api/chat":
                    b = self._body()
                    msg = b.get("message", "")
                    out, tools, done, meta = "", [], {}, {}
                    for ev in respond(msg, b.get("conversation_id"), b.get("attachments")):
                        if ev["type"] == "start":
                            meta["start_id"] = ev.get("user_id")
                            meta["conversation_id"] = ev.get("conversation_id")
                            meta["title"] = ev.get("title")
                        if ev["type"] == "delta":
                            out += ev["text"]
                        elif ev["type"] == "tool":
                            tools.append(ev["result"])
                        elif ev["type"] == "done":
                            done = ev
                        elif ev["type"] == "mood":
                            meta["mood"] = ev.get("mood")
                        elif ev["type"] in ("skill", "context", "notice"):
                            meta[ev["type"]] = ev
                        elif ev["type"] == "error":
                            return self._json({"error": ev["error"]}, 400)
                    return self._json({"reply": strip_mood_tag(out).strip(), "tools": tools, "id": done.get("id"), "user_id": meta.get("start_id"),
                                       "stats": done.get("stats"), "skill": meta.get("skill"), "context": meta.get("context"),
                                       "notice": meta.get("notice"), "conversation_id": meta.get("conversation_id"),
                                       "title": meta.get("title"), "mood": meta.get("mood")})
                if p == "/api/history/clear":
                    b = self._body()
                    cid = resolve_conversation(b.get("conversation_id"))
                    with db() as c:
                        n = c.execute("DELETE FROM messages WHERE conversation_id=?", (cid,)).rowcount
                    return self._json({"cleared": n, "conversation_id": cid})
                if p == "/api/history/drop-last-turn":
                    # v2.2.1: Retry/Regenerate — remove the latest user turn and its reply, return the prompt to resend
                    b = self._body()
                    cid = resolve_conversation(b.get("conversation_id"))
                    with db() as c:
                        u = c.execute("SELECT id, content, attachments FROM messages WHERE role='user' AND conversation_id=? "
                                      "ORDER BY id DESC LIMIT 1", (cid,)).fetchone()
                        if not u:
                            return self._json({"dropped": 0, "content": "", "conversation_id": cid})
                        n = c.execute("DELETE FROM messages WHERE id>=? AND conversation_id=?", (u["id"], cid)).rowcount
                    try:
                        atts = [a["id"] for a in json.loads(u["attachments"] or "[]")]
                    except (ValueError, KeyError, TypeError):
                        atts = []
                    return self._json({"dropped": n, "content": u["content"], "attachments": atts, "conversation_id": cid})
                if p == "/api/memories":
                    b = self._body()
                    if b.get("id"):
                        return self._json({"memory": update_memory(b["id"], b.get("content"))})
                    return self._json({"memory": add_memory(b.get("content"))}, 201)
                if p == "/api/settings":
                    return self._json({"settings": save_settings(self._body()), "engine": engine_info(), **turbo_key_public()})
                if p == "/api/turbo/test":
                    return self._json(turbo_test())
                m = re.match(r"^/api/containers/([^/]+)/restart$", p)
                if m:
                    return self._json(restart_container(unquote(m.group(1))))
                if p == "/api/ollama/warm":
                    return self._json(warm_model())
                if p == "/api/routines":
                    return self._json({"routine": routine_create(self._body())}, 201)
                if p == "/api/skills":
                    return self._json({"skill": skill_create(self._body(), "user")}, 201)
                m = re.match(r"^/api/routines/(\d+)/run$", p)
                if m:
                    return self._json({"run": submit_routine(m.group(1), "manual").result(timeout=1500)})
                if p == "/api/ntfy/test":
                    srv, topic, _ = ntfy_settings()
                    st = ntfy_send("Gracie test push", "Push alerts from %s are working. 🙌" % DEVICE, 3, ["white_check_mark"], force=True)
                    return self._json({"ok": 200 <= st < 300, "status": st, "topic": topic, "server": srv})
                return self._json({"error": "not found"}, 404)

            if method == "PATCH":
                m = re.match(r"^/api/conversations/(\d+)$", p)
                if m:
                    return self._json({"conversation": conversation_rename(m.group(1), self._body().get("title"))})
                m = re.match(r"^/api/skills/(\d+)$", p)
                if m:
                    return self._json({"skill": skill_update(m.group(1), self._body())})
                m = re.match(r"^/api/routines/(\d+)$", p)
                if m:
                    return self._json({"routine": routine_update(m.group(1), self._body())})
                return self._json({"error": "not found"}, 404)

            if method == "PUT":
                m = re.match(r"^/api/schedules/(\d+)$", p)
                if m:
                    return self._json({"ok": True, "schedule": update_work_schedule(m.group(1), self._body())})
                m = re.match(r"^/api/memories/(\d+)$", p)
                if m:
                    return self._json({"memory": update_memory(m.group(1), self._body().get("content"))})
                return self._json({"error": "not found"}, 404)

            if method == "DELETE":
                m = re.match(r"^/api/schedules/(\d+)$", p)
                if m:
                    return self._json({"deleted": delete_work_schedule(m.group(1))})
                m = re.match(r"^/api/conversations/(\d+)$", p)
                if m:
                    return self._json(conversation_delete(m.group(1)))
                m = re.match(r"^/api/skills/(\d+)$", p)
                if m:
                    return self._json({"deleted": skill_delete(m.group(1))})
                m = re.match(r"^/api/routines/(\d+)$", p)
                if m:
                    return self._json({"deleted": routine_delete(m.group(1))})
                m = re.match(r"^/api/knowledge/(\d+)$", p)
                if m:
                    return self._json({"deleted": kb_delete(m.group(1))})
                m = re.match(r"^/api/memories/(\d+)$", p)
                mid = m.group(1) if m else q.get("id", [None])[0]
                if p.startswith("/api/memories") and mid:
                    return self._json({"deleted": delete_memory(mid)})
                return self._json({"error": "not found"}, 404)
        except urllib.error.HTTPError as e:
            return self._json({"error": "upstream returned HTTP %d" % e.code, "status": e.code}, 502)
        except KeyError as e:
            return self._json({"error": str(e).strip("'\"")}, 404)
        except ReadOnlyError as e:
            return self._json({"error": str(e)}, 403)
        except FileExistsError:
            return self._json({"error": "a file or folder with that name already exists"}, 409)
        except (ValueError, PermissionError, FileNotFoundError) as e:
            return self._json({"error": str(e)}, 400)
        except (BrokenPipeError, ConnectionResetError):
            return None
        except Exception as e:  # noqa: BLE001
            return self._json({"error": str(e)[:300]}, 500)

    def _upload_chunk(self):
        try:
            self.connection.settimeout(60)
        except OSError:
            pass
        h = self.headers
        uid = h.get("X-Upload-Id") or ""
        cidx = h.get("X-Chunk-Index")
        tc = h.get("X-Total-Chunks")
        fn = h.get("X-Filename") or h.get("X-File-Name") or ""
        root = (h.get("X-Upload-Root") or "usb-files").strip()
        rel = h.get("X-Upload-Path") or ""
        tsize = h.get("X-Total-Size")
        try:
            clen = int(h.get("Content-Length"))
        except (TypeError, ValueError):
            clen = None
        res = save_upload_chunk(uid, cidx, tc, fn, root, rel, self.rfile.read, clen, total_size=tsize)
        if res.get("done"):
            s0 = res["saved"][0]
            print("chunk-upload | %s/%s | %s (%d B)" % (root, res["dir"], s0["name"], s0["size"]), flush=True)
        return self._json(res, 201 if res.get("done") else 200)

    def _upload_abort(self):
        uid = (self.headers.get("X-Upload-Id") or "").strip()
        if not uid:
            try:
                b = self._body()
                uid = str(b.get("upload_id") or "").strip()
            except ValueError:
                uid = ""
        uid = _validate_upload_id(uid)
        cleaned = _cleanup_chunk_files(uid)
        return self._json({"ok": True, "upload_id": uid, "cleaned": cleaned})

    def _upload(self, q):
        root = q.get("root", ["usb-files"])[0]
        rel = q.get("path", [""])[0]
        ctype = self.headers.get("Content-Type") or ""
        try:
            length = int(self.headers.get("Content-Length"))
        except (TypeError, ValueError):
            length = None
        if ctype.lower().startswith("multipart/form-data"):
            _writable_dir(root, rel)   # reject read-only/traversal before reading the body
            if length is None or length > MULTIPART_MAX:
                raise ValueError("multipart uploads are limited to 32 MB; use raw upload for bigger files")
            raw = self.rfile.read(length)
            msg = BytesParser(policy=EMAIL_HTTP).parsebytes(b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + raw)
            saved = []
            for part in msg.iter_parts():
                fn = part.get_filename()
                if not fn:
                    continue
                data = part.get_payload(decode=True) or b""
                pos = [0]

                def rd(n, data=data, pos=pos):
                    chunk = data[pos[0]:pos[0] + n]
                    pos[0] += len(chunk)
                    return chunk
                saved.append(save_upload(root, rel, os.path.basename(fn.replace("\\", "/")), rd, len(data)))
            if not saved:
                raise ValueError("no file in upload")
        else:
            saved = [save_upload(root, rel, q.get("name", [""])[0] or self.headers.get("X-File-Name", ""),
                                 self.rfile.read, length)]
        print("upload | %s/%s | %s" % (root, rel, ", ".join("%s (%d B)" % (x["name"], x["size"]) for x in saved)), flush=True)
        return self._json({"root": root, "dir": rel, "saved": saved}, 201)

    def _download(self, root, rel):
        base, real = _jail(root, rel)
        if not os.path.isfile(real):
            raise FileNotFoundError("file not found")
        size = os.path.getsize(real)
        name = os.path.basename(real)
        ext = os.path.splitext(name)[1].lower()
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        if ext in TEXT_EXT:
            ctype = "text/plain; charset=utf-8"
        disp = "inline" if ext in INLINE_EXT else "attachment"
        start, end = 0, size - 1
        rng = self.headers.get("Range") or ""
        m = re.match(r"bytes=(\d*)-(\d*)$", rng.strip())
        partial = bool(m and size and (m.group(1) or m.group(2)))
        if partial:
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
            else:
                start = max(0, size - int(m.group(2)))
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.end_headers()
                return None
        length = end - start + 1 if size else 0
        self.send_response(206 if partial else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if partial:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        from urllib.parse import quote
        self.send_header("Content-Disposition", "%s; filename*=UTF-8''%s" % (disp, quote(name)))
        self.send_header("Cache-Control", "private, max-age=300")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        with open(real, "rb") as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(262144, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)
        return None

    def _serve_upload(self, uid):
        r = upload_record(uid)
        path = os.path.join(UPLOADS_DIR, r["id"] + r["ext"])
        if not os.path.isfile(path) or os.path.dirname(os.path.realpath(path)) != os.path.realpath(UPLOADS_DIR):
            raise FileNotFoundError("upload not found")
        with open(path, "rb") as f:
            data = f.read()
        self.send_response(200)
        is_img = r["kind"] == "image"
        self.send_header("Content-Type", r["mime"] if is_img else "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        from urllib.parse import quote
        self.send_header("Content-Disposition", "%s; filename*=UTF-8''%s" % ("inline" if is_img else "attachment", quote(r["name"])))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; img-src 'self'; sandbox")
        self.send_header("Cache-Control", "private, max-age=3600")
        self.end_headers()
        self.wfile.write(data)
        return None

    def _stream(self, message, conversation_id=None, attachments=None):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            for ev in respond(message, conversation_id, attachments):
                self.wfile.write(("data: " + json.dumps(ev, default=str) + "\n\n").encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_PATCH(self):
        self._route("PATCH")

    def do_PUT(self):
        self._route("PUT")

    def do_DELETE(self):
        self._route("DELETE")


def main():
    init_db()
    media_dl.init(db, _vet_url)
    init_v21()
    init_v22()
    init_v23()
    init_v24()
    init_v241()
    init_v242()
    db_maintain()
    match_skill("warm up the skills router")   # compile trigger patterns before the first chat
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.daemon_threads = True
    print("Gracie %s listening on http://%s:%d" % (VERSION, HOST, PORT), flush=True)
    threading.Thread(target=lambda: warm_model(), daemon=True).start()
    threading.Thread(target=scheduler_loop, name="routines", daemon=True).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()

