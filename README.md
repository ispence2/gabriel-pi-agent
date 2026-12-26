# Gracie — Private Personal AI Companion for Raspberry Pi 5

> A fast, private, modular AI companion that lives on your Raspberry Pi 5 and uses the Pi as her body: unified personality across local and cloud models, 16 emotion-reactive UI moods, offline Piper voice, Google AI Mode web search, a headless CLI browser, homelab control, and an iPhone-first installable PWA over Tailscale HTTPS.

![Python](https://img.shields.io/badge/Python-3.13%20stdlib-3776AB?logo=python&logoColor=white)
![Raspberry Pi 5](https://img.shields.io/badge/Raspberry%20Pi%205-8%20GB-C51A4A?logo=raspberrypi&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-On--Demand%205m-000000)
![Tailscale](https://img.shields.io/badge/Tailscale-HTTPS%20Serve-242424?logo=tailscale)
![Tests](https://img.shields.io/badge/Tests-24%2F24%20Strict-22C55E)
![License: MIT](https://img.shields.io/badge/License-MIT-green)

---

## Why Gracie?

- **Tiny, modular footprint:** ~64 MB RSS on a Raspberry Pi 5, built on Python 3.13's standard library (`ThreadingHTTPServer`, `sqlite3`, `urllib`) with zero heavy web frameworks.
- **On-demand RAM discipline:** Ollama loads local models only when called and auto-unloads after `5m` idle (`OLLAMA_KV_CACHE_TYPE=q8_0`, `OLLAMA_FLASH_ATTENTION=1`), keeping **5+ GiB RAM free at rest** on an 8 GB Pi 5.
- **Unified soul & 16 live moods:** Smooth `700ms` full-UI mood palettes, emotional inertia/cooldowns, rolling zero-leak stream scrubbing, and a runtime Novelty Guard across `Default`, `Turbo`, and `NSFW` modes.
- **Real abilities (zero idle RAM):** Google Search + Google AI Mode (with automatic DuckDuckGo fallback), fast CLI browser (`/usr/bin/lynx` + BeautifulSoup4), path-jailed USB file studio, sandboxed Python runner, SQLite reminders/lists, Piper TTS voice (`Listen` / `Auto-Speak`), Docker/network diagnostics, and optional Home Assistant, Jellyfin, AdGuard Home, `ntfy`, and iPhone Shortcuts hooks.
- **Private & secure by default:** Binds to `127.0.0.1` only (exposed strictly to your tailnet via Tailscale Serve HTTPS), SQLite files locked to `0600`, path-jailed file access, SSRF-blocked browsing, fail-closed `401` Shortcuts endpoint, and a SQLite tool audit log.

---

## Architecture

| Module | Responsibility |
| --- | --- |
| `server.py` | HTTP/SSE server, chat router, schedule OCR, routines, and Settings API |
| `db_layer.py` | Auto-closing SQLite persistence (`WAL`, `foreign_keys=ON`, FTS5, `0600` perms) |
| `pi_metrics.py` | Thread-safe Pi 5 hardware telemetry (CPU, temp, RAM, disk, Tailscale/LAN IPs) |
| `mood_engine.py` | Unified Gracie persona, 16 mood palettes, stream scrubber, inertia & Novelty Guard |
| `voice_tts.py` | Offline Piper TTS (English & Spanish voices) with `HTTP 206` byte-range WAV streaming |
| `autonomy.py` | Always-on 60s Heartbeat, somatic self-model, 2h Proactive Arbiter (`10 PM–8 AM` Quiet Hours), 3 AM Nightly Dreaming |
| `abilities.py` | Modular tool plugins (Google AI Mode search, CLI browser, USB studio, Python sandbox, reminders/lists, homelab/smart-home, audit log) |
| `media_dl.py` | Official-upload YouTube audio/video downloader (`yt-dlp` + MusicBrainz tagging for Jellyfin) |
| `static/` | iPhone-first PWA (`index.html`, `app.js`, `app.css`, `sw.js`, `manifest.webmanifest`) |
| `tests/test_gracie.py` | 19-test strict regression suite (`python3 -W error::ResourceWarning`) |

---

## Quick Start (Raspberry Pi 5 — ~5 Minutes)

### 1. Prerequisites
- Raspberry Pi 5 (8 GB recommended) running **Raspberry Pi OS 64-bit (Debian 13 Trixie)**
- Python 3.11+, [Ollama](https://ollama.com/), and [Tailscale](https://tailscale.com/)
- Optional: `lynx`, `python3-bs4`, `yt-dlp`, `ffmpeg`, and `piper-tts` (for local voice)

```bash
sudo apt update && sudo apt install -y git curl lynx python3-bs4 ffmpeg
```

### 2. Clone & Configure
```bash
mkdir -p ~/homelab
git clone https://github.com/ispence2/gracie-pi-agent.git ~/homelab/gracie
cd ~/homelab/gracie
cp .env.example .env
nano .env   # set GRACIE_OWNER, GRACIE_DEVICE_NAME, GRACIE_USB_DIR, GRACIE_TS_BASE
```

### 3. Pull a Local Model (On-Demand 5m TTL)
```bash
ollama pull qwen2.5:3b
```
*(Recommended Ollama systemd drop-in: `OLLAMA_KEEP_ALIVE=5m`, `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_NUM_PARALLEL=1`, `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_KV_CACHE_TYPE=q8_0`.)*

### 4. Install as a Systemd Service
```bash
sudo cp deploy/gracie.service /etc/systemd/system/gracie.service
sudo sed -i "s|/home/pi|/home/$USER|g; s|User=pi|User=$USER|g" /etc/systemd/system/gracie.service
sudo systemctl daemon-reload
sudo systemctl enable --now gracie
```

### 5. Publish Privately Over Tailscale HTTPS
```bash
sudo tailscale serve --bg http://127.0.0.1:8888
```
Open your `https://<your-pi>.<your-tailnet>.ts.net` URL on your iPhone (Chrome or Safari) and tap **Add to Home Screen**.

---

## Optional Superpowers

Configure any of these in **Settings** (or `.env`) — nothing runs in the background until enabled:

- **Turbo Mode & Google AI Mode Search:** Add a Gemini API key in Settings to unlock cloud Turbo replies and live Google Search with Google AI Mode synthesis (automatically falls back to DuckDuckGo if rate-limited or unset).
- **Local Voice (Piper TTS):** Install `piper-tts` into `~/homelab/piper-venv` and place ONNX voice models in `/mnt/usbdata/piper-voices/` for instant **Listen** buttons and **Auto-Speak**.
- **Smart Home, Media & DNS:** Add optional tokens for **Home Assistant** (`ha_token`), **Jellyfin** (`jellyfin_key`), **AdGuard Home** (`adguard_auth`), and **ntfy** (`ntfy_topic`).
- **iPhone Action Button / Siri (`POST /api/shortcut`):** Set `shortcut_token` in Settings, then call `POST /api/shortcut` with `Authorization: Bearer <token>` and `{"ability": "...", "args": {...}}`.

---

## Running Tests

```bash
python3 -W error::ResourceWarning tests/test_gracie.py
```

All 24 tests run against an isolated temporary SQLite database in ~2 seconds with zero `ResourceWarning`s.

---

## License

MIT — see [LICENSE](LICENSE).
