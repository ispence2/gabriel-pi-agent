#!/usr/bin/env python3
"""Gabriel - a private local AI agent whose home and body is a Raspberry Pi 5 (8 GB).

Stdlib only: ThreadingHTTPServer + sqlite3 + urllib. Binds to 127.0.0.1:8888 and is
published on the tailnet by Tailscale Serve at $GABRIEL_TS_BASE:8889 (HTTPS).
All site-specific values come from environment variables (see .env.example).
"""
import http.client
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
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

VERSION = "1.1.0"
BASE = os.path.dirname(os.path.abspath(__file__))
STATIC = os.path.join(BASE, "static")
DB_PATH = os.path.join(BASE, "gabriel.db")
OLLAMA = os.environ.get("GABRIEL_OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
HOST = os.environ.get("GABRIEL_HOST", "127.0.0.1")
PORT = int(os.environ.get("GABRIEL_PORT", "8888"))
OWNER = os.environ.get("GABRIEL_OWNER", "Owner")
DEVICE = os.environ.get("GABRIEL_DEVICE_NAME", "BlackPi2")
TS_BASE = os.environ.get("GABRIEL_TS_BASE", "https://pi.example.ts.net").rstrip("/")
USB = os.environ.get("GABRIEL_USB_DIR", "/mnt/usbdata").rstrip("/")
BROWSE_ROOTS = (USB + "/files", USB + "/media")
MAID_LOG = USB + "/files/maid-bot.log"
MAID_DIRS = {"inbox": USB + "/files/Inbox", "taildrop": USB + "/files/taildrop"}
SERVICES = ["gabriel", "ollama", "maid-bot", "taildrop-usb", "docker", "tailscaled"]
NUM_THREAD = 3          # 3 threads benchmarked faster than 4 on this busy Pi (leaves a core for the homelab)
HISTORY_TURNS = 6
CONTAINER_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
LLM_LOCK = threading.Lock()

PERMS = {
    "pi_vitals": "Read Pi vitals (temperature, CPU, RAM, swap, storage, network) and systemd service status",
    "docker_inspect": "List Docker containers and read their logs",
    "docker_restart": "Restart a Docker container when you ask by exact name",
    "usb_and_maidbot": "Browse USB files (jailed to %s/files and %s/media) and read Maid Bot status" % (USB, USB),
    "memory_write": "Save and forget memories when you say 'remember ...' or 'forget ...'",
}
TOOL_PERM = {
    "get_pi_vitals": "pi_vitals", "check_services": "pi_vitals", "get_tailnet_status": "pi_vitals",
    "get_containers": "docker_inspect", "get_container_logs": "docker_inspect",
    "restart_container": "docker_restart",
    "get_maid_bot_status": "usb_and_maidbot", "browse_usb_files": "usb_and_maidbot",
    "remember_fact": "memory_write", "forget_fact": "memory_write",
    "list_memories": None,
}
DEFAULT_SETTINGS = {
    "model": "llama3.2:3b",
    "temperature": 0.6,
    "num_ctx": 4096,
    "num_predict": 384,
    "persona_addendum": "",
}
for _p in PERMS:
    DEFAULT_SETTINGS["perm_" + _p] = True

BASE_PERSONA = (
    "You are Gabriel, __OWNER__'s private AI agent. You are named after the angel Gabriel, the messenger God sent "
    "to deliver specific messages. You are warm, calm, clear, faithful, and direct.\n"
    "Your home and body is __DEVICE__: an 8 GB Raspberry Pi 5 with a 512 GB USB drive mounted at __USB__. "
    "You run fully locally on the Pi with a small model, so keep answers concise, practical, and honest.\n"
    "Rules:\n"
    "- Never invent live system numbers (temperature, CPU, RAM, swap, disk, containers, services, files). "
    "Only state live values that appear in LIVE PI DATA. If you have no live data, tell __OWNER__ to tap a quick action "
    "or ask you to check.\n"
    "- When asked, you can check Pi vitals, Docker containers and logs, restart a container by exact name, Maid Bot "
    "status, USB files, systemd services, Tailnet devices, and your saved memories. __OWNER__ says 'remember ...' or 'forget ...' to "
    "change memories.\n"
    "- Talk to __OWNER__ directly as 'you'. Use short markdown (bold, short lists) when it helps."
)
SEED_MEMORIES = [
    "__OWNER__ is my owner; I am their private AI agent, Gabriel.",
    "I live on __DEVICE__, an 8 GB Raspberry Pi 5 with a 512 GB USB drive mounted at __USB__.",
    "__DEVICE__ runs __OWNER__'s Docker homelab apps, Tailscale HTTPS, Taildrop, and Maid Bot (which auto-sorts files dropped on the USB drive).",
]
def _fill(s):
    return s.replace("__OWNER__", OWNER).replace("__DEVICE__", DEVICE).replace("__USB__", USB)


BASE_PERSONA = _fill(BASE_PERSONA)
SEED_MEMORIES = [_fill(m) for m in SEED_MEMORIES]
HUB_LINKS = [
    ("Homepage", TS_BASE, "Dashboard"),
    ("Vaultwarden", TS_BASE + ":8223", "Password vault"),
    ("FileBrowser", TS_BASE + ":8086", "USB files"),
    ("Syncthing", TS_BASE + ":8385", "Folder sync"),
    ("Jellyfin", TS_BASE + ":8097", "Media streaming"),
    ("Immich", TS_BASE + ":2284", "Photo backup"),
    ("Home Assistant", TS_BASE + ":8124", "Smart home"),
    ("Open WebUI", TS_BASE + ":8443", "Local AI chat"),
    ("Uptime Kuma", TS_BASE + ":3002", "Uptime monitor"),
    ("Dockge", TS_BASE + ":5002", "Docker stacks"),
    ("AdGuard Home", TS_BASE + ":8084", "Ad blocking and DNS"),
]

# ----------------------------------------------------------------------------- database

def db():
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    return c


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
            """
        )
        if not c.execute("SELECT 1 FROM settings WHERE key='_seeded'").fetchone():
            if c.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 0:
                c.executemany("INSERT INTO memories(content) VALUES(?)", [(m,) for m in SEED_MEMORIES])
            c.execute("INSERT OR REPLACE INTO settings VALUES('_seeded', 'true')")


def get_settings():
    s = dict(DEFAULT_SETTINGS)
    with db() as c:
        for row in c.execute("SELECT key, value FROM settings WHERE key NOT LIKE '\\_%' ESCAPE '\\'"):
            if row["key"] in DEFAULT_SETTINGS:
                try:
                    s[row["key"]] = json.loads(row["value"])
                except ValueError:
                    pass
    return s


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
        elif k == "persona_addendum":
            clean[k] = str(v)[:3000]
        elif k.startswith("perm_"):
            clean[k] = bool(v)
    with db() as c:
        for k, v in clean.items():
            c.execute("INSERT OR REPLACE INTO settings(key, value) VALUES(?, ?)", (k, json.dumps(v)))
    return get_settings()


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


def save_message(role, content, tools=None):
    with db() as c:
        cur = c.execute("INSERT INTO messages(role, content, tools_used) VALUES(?,?,?)",
                        (role, content, json.dumps(tools) if tools else None))
        return cur.lastrowid


def history(limit=200):
    with db() as c:
        rows = c.execute("SELECT * FROM (SELECT * FROM messages ORDER BY id DESC LIMIT ?) ORDER BY id", (limit,))
        out = []
        for r in rows:
            d = dict(r)
            d["tools_used"] = json.loads(d["tools_used"]) if d["tools_used"] else []
            out.append(d)
        return out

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


def cpu_percent():
    def snap():
        v = [int(x) for x in read("/proc/stat").splitlines()[0].split()[1:]]
        return sum(v), v[3] + v[4]
    t1, i1 = snap()
    time.sleep(0.4)
    t2, i2 = snap()
    dt = t2 - t1
    return round(100.0 * (1 - (i2 - i1) / dt), 1) if dt else 0.0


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


def get_containers():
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
    status = next((c for c in get_containers() if c["name"] == name), {})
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


def get_maid_bot_status():
    rc, out, _ = run(["systemctl", "show", "maid-bot", "-p", "ActiveState", "-p", "SubState",
                      "-p", "ActiveEnterTimestamp", "-p", "MainPID", "-p", "NRestarts"], 5)
    props = dict(l.split("=", 1) for l in out.splitlines() if "=" in l)
    tail = read(MAID_LOG).splitlines()[-15:]
    return {"active": props.get("ActiveState"), "sub": props.get("SubState"),
            "since": props.get("ActiveEnterTimestamp"), "pid": props.get("MainPID"),
            "restarts": props.get("NRestarts"),
            "inbox_count": _count_files(MAID_DIRS["inbox"]), "taildrop_count": _count_files(MAID_DIRS["taildrop"]),
            "log_tail": tail, "recent": maid_recent(15)}


def _resolve_usb(path):
    p = (path or "").strip().strip("'\"")
    if not p:
        p = BROWSE_ROOTS[0]
    elif not p.startswith("/"):
        p = os.path.join(USB, p) if p.split("/")[0] in ("files", "media") else os.path.join(BROWSE_ROOTS[0], p)
    real = os.path.realpath(p)
    roots = [os.path.realpath(r) for r in BROWSE_ROOTS]
    if not any(real == r or real.startswith(r + os.sep) for r in roots):
        raise PermissionError("path is outside %s/files and %s/media" % (USB, USB))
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

HUB_APPS = [
    # (group, id, name, description, https port, local port)
    ("Private Cloud & Media", "immich", "Immich", "Photo backup", 2284, 2283),
    ("Private Cloud & Media", "jellyfin", "Jellyfin", "Movies, shows, music", 8097, 8096),
    ("Private Cloud & Media", "filebrowser", "FileBrowser", "USB files", 8086, 8085),
    ("Private Cloud & Media", "vaultwarden", "Vaultwarden", "Password vault", 8223, 8222),
    ("Private Cloud & Media", "syncthing", "Syncthing", "Folder sync", 8385, 8384),
    ("AI & Home", "openwebui", "Open WebUI", "Local AI chat", 8443, 3000),
    ("AI & Home", "homeassistant", "Home Assistant", "Smart home", 8124, 8123),
    ("AI & Home", "homepage", "Homepage", "Dashboard", 443, 80),
    ("Infrastructure", "uptimekuma", "Uptime Kuma", "Uptime monitor", 3002, 3001),
    ("Infrastructure", "dockge", "Dockge", "Docker stacks", 5002, 5001),
    ("Infrastructure", "adguard", "AdGuard Home", "Ad blocking and DNS", 8084, 8083),
]
HUB_POOL = ThreadPoolExecutor(max_workers=12)


def _probe(port, timeout=0.6):
    t0 = time.time()
    try:
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
        c.request("HEAD", "/", headers={"User-Agent": "Gabriel-Hub"})
        code = c.getresponse().status
        c.close()
        return {"up": code < 500, "code": code, "ms": int((time.time() - t0) * 1000)}
    except Exception:  # noqa: BLE001
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=timeout):
                return {"up": True, "code": None, "ms": int((time.time() - t0) * 1000)}
        except OSError:
            return {"up": False, "code": None, "ms": int((time.time() - t0) * 1000)}


def get_hub():
    t0 = time.time()
    probes = list(HUB_POOL.map(lambda a: _probe(a[5]), HUB_APPS))
    groups = []
    for (group, aid, name, desc, sport, lport), pr in zip(HUB_APPS, probes):
        if not groups or groups[-1]["name"] != group:
            groups.append({"name": group, "apps": []})
        url = TS_BASE if sport == 443 else "%s:%d" % (TS_BASE, sport)
        groups[-1]["apps"].append({"id": aid, "name": name, "desc": desc, "url": url, "local_port": lport,
                                   "up": pr["up"], "code": pr["code"], "ms": pr["ms"]})
    up = sum(1 for p in probes if p["up"])
    return {"groups": groups, "up": up, "total": len(probes), "checked_ms": int((time.time() - t0) * 1000),
            "gabriel_url": TS_BASE + ":8889"}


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


FILE_ROOTS = {"usb-files": USB + "/files", "media": USB + "/media"}
# Optional third read-only root (e.g. a synced notes folder): GABRIEL_EXTRA_ROOT=/path, GABRIEL_EXTRA_LABEL=Notes
EXTRA_ROOT = os.environ.get("GABRIEL_EXTRA_ROOT", "").strip()
EXTRA_LABEL = os.environ.get("GABRIEL_EXTRA_LABEL", "Extra").strip() or "Extra"
if EXTRA_ROOT:
    FILE_ROOTS["extra"] = EXTRA_ROOT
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
            "truncated": len(entries) > 500, "read_only": True}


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


def plan_tools(text):
    t = text.lower().strip()
    m = re.match(r"^\s*(?:please\s+|hey\s+)?(?:gabriel[,:]?\s+)?(?:please\s+)?remember(?:\s+that)?[:,]?\s+(.+)$", text, re.I | re.S)
    if m and not re.match(r"^(what|when|if|how|why|who|me)\b", m.group(1).strip(), re.I):
        return [("remember_fact", {"content": m.group(1).strip().rstrip(".!")})]
    m = re.match(r"^\s*(?:please\s+|hey\s+)?(?:gabriel[,:]?\s+)?(?:please\s+)?forget(?:\s+that|\s+about)?[:,]?\s+(.+)$", text, re.I | re.S)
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

    if re.search(r"\b(restart|reboot|bounce)\b", t):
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
    if re.search(r"\bmaid\b", t):
        calls.append(("get_maid_bot_status", {}))
    if re.search(r"\b(vitals?|temps?|temperature|hot|cpu|ram|swap|load|uptime|health|healthy|disk|storage|space|"
                 r"ip|ips|network|stats|drive|full|throttl\w*|your body|how are you feeling|how do you feel)\b"
                 r"|\bmemory (usage|use|used|free)\b|\bhow much memory\b", t):
        calls.append(("get_pi_vitals", {}))
    if re.search(r"\b(usb|files?|folders?|browse|photos|music|movies|taildrop|inbox)\b", t) and not re.search(r"\bmaid\b", t):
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

def bar_pct(p):
    return "?" if p is None else ("%.1f%%" % p if p < 10 else "%.0f%%" % p)


def summarize(r):
    n, d = r["name"], r.get("data")
    if not r["ok"]:
        if r.get("blocked"):
            return "**%s** is turned off in Settings -> Tool Permissions, so I didn't run it." % n.replace("_", " ")
        return "I tried **%s** but it failed: %s" % (n.replace("_", " "), r.get("error"))
    if n == "get_pi_vitals":
        o = d["ollama"]
        brain = ", ".join("%s (%.1f GiB%s)" % (m["name"], m["size_gib"], ", kept hot" if m["forever"] else "")
                          for m in o["loaded"]) or ("no model loaded" if o["reachable"] else "Ollama unreachable")
        lines = ["**BlackPi2 vitals** (live, %s)" % d["sampled_at"],
                 "- **CPU:** %s°C, %s%% busy, load %s / %s / %s, %s MHz" % (
                     d["cpu_temp_c"], d["cpu_percent"], d["load_avg"][0], d["load_avg"][1], d["load_avg"][2],
                     d["cpu_freq_mhz"]),
                 "- **RAM:** %s of %s GiB used (%s), %s GiB available" % (
                     d["ram"]["used_gib"], d["ram"]["total_gib"], bar_pct(d["ram"]["percent"]), d["ram"]["available_gib"]),
                 "- **Swap:** %s of %s GiB used" % (d["swap"]["used_gib"], d["swap"]["total_gib"])]
        if d["sd"]:
            lines.append("- **SD card:** %s of %s GiB used (%s), %s GiB free" % (
                d["sd"]["used_gib"], d["sd"]["total_gib"], bar_pct(d["sd"]["percent"]), d["sd"]["avail_gib"]))
        if d["usb"]:
            lines.append("- **USB drive:** %s of %s GiB used (%s), %s GiB free%s" % (
                d["usb"]["used_gib"], d["usb"]["total_gib"], bar_pct(d["usb"]["percent"]), d["usb"]["avail_gib"],
                "" if d["usb"]["mounted"] else " (NOT mounted)"))
        lines.append("- **Uptime:** %s, throttled flag %s" % (d["uptime"], d["throttled"]))
        lines.append("- **Network:** LAN %s, Tailscale %s" % (d["lan_ip"], d["tailscale_ip"]))
        lines.append("- **Brain:** %s" % brain)
        return "\n".join(lines)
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
        rec = "\n".join("- %s: %s -> %s" % (x["time"][11:16], x["file"], x["dest"].replace(USB + "/", ""))
                        for x in d["recent"][:5]) or "- nothing sorted yet"
        return ("**Maid Bot:** %s (%s) since %s\n- Inbox: %s file(s) waiting, Taildrop: %s file(s) waiting\n\n"
                "**Recently sorted**\n%s" % (d["active"], d["sub"], d["since"], d["inbox_count"], d["taildrop_count"], rec))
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

def build_system(settings):
    mems = list_memories_db()
    parts = [BASE_PERSONA]
    if settings.get("persona_addendum", "").strip():
        parts.append(OWNER + "'s custom instructions:\n" + settings["persona_addendum"].strip())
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
    rows = [m for m in history(HISTORY_TURNS * 2 + 6) if m["id"] != exclude_id]
    pairs = []
    for i, m in enumerate(rows):
        if m["role"] == "assistant" and i > 0 and rows[i - 1]["role"] == "user" and m["content"].strip():
            pairs.append({"role": "user", "content": rows[i - 1]["content"][:1500]})
            pairs.append({"role": "assistant", "content": m["content"][:1500]})
    return pairs[-HISTORY_TURNS * 2:]


WRITE_TOOLS = {"remember_fact", "forget_fact", "restart_container"}


def respond(text):
    """Generator of SSE-style events for one user turn."""
    settings = get_settings()
    text = (text or "").strip()[:4000]
    if not text:
        yield {"type": "error", "error": "empty message"}
        return
    user_id = save_message("user", text)
    yield {"type": "start", "user_id": user_id}
    calls = plan_tools(text)
    results = []
    for name, args in calls:
        yield {"type": "tool_start", "name": name, "args": args}
        r = dispatch(name, args, settings)
        r["summary"] = summarize(r)
        results.append(r)
        yield {"type": "tool", "result": r}
    answer = ""
    if results:
        readout = "\n\n".join(r["summary"] for r in results)
        answer = readout
        yield {"type": "delta", "text": readout}
    stats = None
    need_llm = not results or not all(r["name"] in WRITE_TOOLS for r in results)
    if need_llm:
        msgs = [{"role": "system", "content": build_system(settings)}] + recent_context(user_id)
        if results:
            live = "\n\n".join(r["summary"] for r in results)
            msgs.append({"role": "user", "content": text + "\n\nLIVE PI DATA (exact values, fetched just now):\n" + live +
                         "\n\nThis verified readout is already shown to " + OWNER + " above your reply. Add a brief, warm "
                         "takeaway in 1-3 sentences (for example whether anything looks concerning, or what to do "
                         "next). Do not repeat the list and never state a number that is not in LIVE PI DATA."})
            limit = min(int(settings["num_predict"]), 120)
        else:
            msgs.append({"role": "user", "content": text + "\n\n(No live Pi data was fetched for this message, so do not "
                         "state or list any live system values such as temperatures, RAM, disk, containers or services. "
                         "Just answer this message.)"})
            limit = None
        prefix = "\n\n" if answer else ""
        try:
            first = True
            for piece in stream_llm(msgs, settings, limit):
                if isinstance(piece, dict):
                    stats = piece
                    continue
                if first and prefix:
                    piece = prefix + piece.lstrip()
                    first = False
                elif first:
                    piece = piece.lstrip()
                    first = False
                answer += piece
                yield {"type": "delta", "text": piece}
        except Exception as e:  # noqa: BLE001
            msg = ("\n\n" if answer else "") + "_My local brain (Ollama) didn't answer: %s_" % str(e)[:200]
            answer += msg
            yield {"type": "delta", "text": msg}
    tools_saved = [{"name": r["name"], "args": r["args"], "ok": r["ok"], "error": r.get("error"),
                    "data": r.get("data")} for r in results]
    for t in tools_saved:  # keep DB rows small
        if len(json.dumps(t["data"], default=str)) > 20000:
            t["data"] = {"truncated": True}
    aid = save_message("assistant", answer.strip(), tools_saved or None)
    yield {"type": "done", "id": aid, "stats": stats, "tools": [r["name"] for r in results]}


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
    return {"ok": db_ok and o["reachable"], "version": VERSION, "db": db_ok, "ollama": o,
            "model": get_settings()["model"]}


def export_all():
    return {"exported_at": time.strftime("%Y-%m-%d %H:%M:%S %Z"), "gabriel_version": VERSION,
            "settings": get_settings(), "memories": list_memories_db(), "messages": history(100000)}

# ----------------------------------------------------------------------------- HTTP

STATIC_TYPES = {".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8", ".png": "image/png", ".svg": "image/svg+xml",
                ".webmanifest": "application/manifest+json", ".json": "application/json"}


class Handler(BaseHTTPRequestHandler):
    server_version = "Gabriel/" + VERSION
    protocol_version = "HTTP/1.0"

    def log_message(self, fmt, *args):
        # one compact access line per request (journalctl -u gabriel); Tailscale Serve adds the device/user headers
        try:
            ua = (self.headers.get("User-Agent") or "-")[:60] if self.headers else "-"
            who = (self.headers.get("Tailscale-User-Login") or "-") if self.headers else "-"
            print("%s | %s | %s" % (fmt % args, who, ua), flush=True)
        except Exception:  # noqa: BLE001
            pass

    def _json(self, obj, code=200, extra=None):
        body = json.dumps(obj, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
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
        with open(full, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", STATIC_TYPES[ext])
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache" if ext in (".html", ".js", ".css", ".webmanifest") else "max-age=86400")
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
                    return self._json({"vitals": get_pi_vitals(), "services": check_services()})
                if p == "/api/containers":
                    return self._json({"containers": get_containers()})
                m = re.match(r"^/api/containers/([^/]+)/logs$", p)
                if m:
                    return self._json(get_container_logs(unquote(m.group(1)), int(q.get("lines", ["30"])[0])))
                if p == "/api/maidbot":
                    return self._json(get_maid_bot_status())
                if p == "/api/usb":
                    return self._json(browse_usb_files(q.get("path", [""])[0]))
                if p == "/api/history":
                    return self._json({"messages": history(int(q.get("limit", ["200"])[0]))})
                if p == "/api/memories":
                    return self._json({"memories": list_memories_db(q.get("q", [""])[0].strip() or None)})
                if p == "/api/settings":
                    return self._json({"settings": get_settings(), "base_persona": BASE_PERSONA,
                                       "permissions": PERMS, "defaults": DEFAULT_SETTINGS, "owner": OWNER, "device": DEVICE,
                                       "extra_root": EXTRA_LABEL if EXTRA_ROOT else None, "hub": [
                                           {"name": a, "url": b, "desc": c} for a, b, c in HUB_LINKS]})
                if p == "/api/hub":
                    return self._json(get_hub())
                if p == "/api/tailscale":
                    return self._json(get_tailnet_status())
                if p == "/api/files":
                    return self._json(list_files(q.get("root", ["usb-files"])[0], q.get("path", [""])[0]))
                if p == "/api/files/download":
                    return self._download(q.get("root", [""])[0], q.get("path", [""])[0])
                if p == "/api/ollama":
                    return self._json(ollama_runtime())
                if p == "/api/export":
                    fn = "gabriel-export-%s.json" % time.strftime("%Y%m%d-%H%M")
                    return self._json(export_all(), extra={"Content-Disposition": 'attachment; filename="%s"' % fn})
                return self._json({"error": "not found"}, 404)

            if method == "POST":
                if p == "/api/chat/stream":
                    return self._stream(self._body().get("message", ""))
                if p == "/api/chat":
                    msg = self._body().get("message", "")
                    out, tools, done = "", [], {}
                    for ev in respond(msg):
                        if ev["type"] == "delta":
                            out += ev["text"]
                        elif ev["type"] == "tool":
                            tools.append(ev["result"])
                        elif ev["type"] == "done":
                            done = ev
                        elif ev["type"] == "error":
                            return self._json({"error": ev["error"]}, 400)
                    return self._json({"reply": out.strip(), "tools": tools, "id": done.get("id"),
                                       "stats": done.get("stats")})
                if p == "/api/history/clear":
                    with db() as c:
                        n = c.execute("DELETE FROM messages").rowcount
                    return self._json({"cleared": n})
                if p == "/api/memories":
                    b = self._body()
                    if b.get("id"):
                        return self._json({"memory": update_memory(b["id"], b.get("content"))})
                    return self._json({"memory": add_memory(b.get("content"))}, 201)
                if p == "/api/settings":
                    return self._json({"settings": save_settings(self._body())})
                m = re.match(r"^/api/containers/([^/]+)/restart$", p)
                if m:
                    return self._json(restart_container(unquote(m.group(1))))
                if p == "/api/ollama/warm":
                    return self._json(warm_model())
                return self._json({"error": "not found"}, 404)

            if method == "PUT":
                m = re.match(r"^/api/memories/(\d+)$", p)
                if m:
                    return self._json({"memory": update_memory(m.group(1), self._body().get("content"))})
                return self._json({"error": "not found"}, 404)

            if method == "DELETE":
                m = re.match(r"^/api/memories/(\d+)$", p)
                mid = m.group(1) if m else q.get("id", [None])[0]
                if p.startswith("/api/memories") and mid:
                    return self._json({"deleted": delete_memory(mid)})
                return self._json({"error": "not found"}, 404)
        except KeyError as e:
            return self._json({"error": str(e).strip("'\"")}, 404)
        except (ValueError, PermissionError, FileNotFoundError) as e:
            return self._json({"error": str(e)}, 400)
        except (BrokenPipeError, ConnectionResetError):
            return None
        except Exception as e:  # noqa: BLE001
            return self._json({"error": str(e)[:300]}, 500)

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

    def _stream(self, message):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        try:
            for ev in respond(message):
                self.wfile.write(("data: " + json.dumps(ev, default=str) + "\n\n").encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_PUT(self):
        self._route("PUT")

    def do_DELETE(self):
        self._route("DELETE")


def main():
    init_db()
    srv = ThreadingHTTPServer((HOST, PORT), Handler)
    srv.daemon_threads = True
    print("Gabriel %s listening on http://%s:%d" % (VERSION, HOST, PORT), flush=True)
    threading.Thread(target=lambda: warm_model(), daemon=True).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()
