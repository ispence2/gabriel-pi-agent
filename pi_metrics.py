"""Raspberry Pi / Linux system telemetry and formatting helpers (zero DB or HTTP coupling)."""
import os
import shutil
import subprocess
import time

_CPU_PREV = None


def run(args, timeout=10):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except Exception as e:
        return -1, "", str(e)


def read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def gib(n):
    return round(n / (1024 ** 3), 2)


def human(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024.0


def fmt_uptime(sec):
    sec = int(sec)
    d, rem = divmod(sec, 86400)
    h, rem = divmod(rem, 3600)
    m, _ = divmod(rem, 60)
    parts = []
    if d:
        parts.append(f"{d}d")
    if h or d:
        parts.append(f"{h}h")
    parts.append(f"{m}m")
    return " ".join(parts)


def cpu_percent():
    global _CPU_PREV
    try:
        with open("/proc/stat") as f:
            parts = [int(x) for x in f.readline().split()[1:8]]
        idle = parts[3] + parts[4]
        total = sum(parts)
        prev = _CPU_PREV
        _CPU_PREV = (idle, total)
        if prev is None:
            time.sleep(0.12)
            with open("/proc/stat") as f:
                parts2 = [int(x) for x in f.readline().split()[1:8]]
            idle2 = parts2[3] + parts2[4]
            total2 = sum(parts2)
            _CPU_PREV = (idle2, total2)
            dt = total2 - total
            return round(100.0 * (1.0 - (idle2 - idle) / dt), 1) if dt > 0 else 0.0
        dt = total - prev[1]
        return round(100.0 * (1.0 - (idle - prev[0]) / dt), 1) if dt > 0 else 0.0
    except Exception:
        return 0.0


def meminfo():
    out = {}
    for line in read("/proc/meminfo").splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            out[k] = int(v.strip().split()[0]) * 1024
    return out


def disk(path):
    try:
        u = shutil.disk_usage(path)
        return {
            "path": path,
            "total_gib": gib(u.total),
            "used_gib": gib(u.used),
            "free_gib": gib(u.free),
            "percent": round(100.0 * u.used / u.total, 1) if u.total else 0.0,
        }
    except OSError:
        return None


def ips():
    out = {}
    rc, txt, _ = run(["ip", "-4", "-o", "addr", "show"])
    if rc == 0:
        for line in txt.splitlines():
            p = line.split()
            if len(p) >= 4 and p[1] != "lo":
                out[p[1]] = p[3].split("/")[0]
    return out


def c_to_f(c):
    return round(c * 9.0 / 5.0 + 32.0, 1)
