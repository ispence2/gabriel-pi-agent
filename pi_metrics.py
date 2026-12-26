"""Raspberry Pi / Linux system telemetry and formatting helpers (exact server.py contracts)."""
import os
import subprocess
import threading
import time

_CPU_LOCK = threading.Lock()
_CPU_PREV = {"t": 0.0, "tot": 0, "idle": 0, "pct": 0.0}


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
    """CPU busy % since the previous reading (System tab polls every 15s), thread-safe."""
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
        if ":" in line:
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
    return {
        "path": path, "total": total, "used": used, "avail": avail, "percent": pct,
        "total_gib": gib(total), "used_gib": gib(used), "avail_gib": gib(avail),
        "mounted": os.path.ismount(path) or path == "/",
    }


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


def c_to_f(c):
    return None if c is None else round(c * 9.0 / 5.0 + 32.0, 1)
