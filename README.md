# Gabriel - Private Local AI Agent for Raspberry Pi 5

> A private AI agent that lives on a Raspberry Pi 5 and treats the Pi as its body: it chats through a local LLM, reads its own live vitals, manages Docker containers, browses the USB drive, remembers facts, and ships as an installable iPhone-first PWA over Tailscale HTTPS.

![Python](https://img.shields.io/badge/Python-3.13%20stdlib-3776AB?logo=python&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-llama3.2%3A3b-000000)
![Raspberry Pi](https://img.shields.io/badge/Raspberry%20Pi%205-8%20GB-C51A4A?logo=raspberrypi&logoColor=white)
![Tailscale](https://img.shields.io/badge/Tailscale-HTTPS%20Serve-242424?logo=tailscale)
![License: MIT](https://img.shields.io/badge/License-MIT-green)

## Highlights

- **Zero dependencies:** one Python file using only the standard library (`ThreadingHTTPServer`, `sqlite3`, `urllib`). No pip, no virtualenv, no framework.
- **Tiny footprint:** about **33-35 MB RSS** in production on a Pi 5, capped by systemd (`MemoryHigh=200M`).
- **Grounded answers:** tool results are fetched *before* the model speaks and are shown to the user verbatim, so the model never invents temperatures, RAM, disk, or container numbers.
- **Tuned for an 8 GB Pi 5:** `llama3.2:3b` stays loaded permanently (`keep_alive=-1`) at 4K context and **3 CPU threads**, which benchmarked at **3.2-3.6 tok/s vs 2.7 tok/s on 4 threads** because it leaves a core free for the rest of the homelab.
- **Security first:** binds to `127.0.0.1` only, published to the tailnet with Tailscale Serve (HTTPS, tailnet-only); file browsing is path-jailed and read-only; every tool is behind a permission toggle.
- **Professional mobile UI:** five-tab PWA (Chat, Hub, Body, Memory, Settings) designed for the iPhone first, with Home Screen install, safe-area insets, and dark mode.

## Architecture

```mermaid
flowchart LR
    subgraph Phone["iPhone (Safari PWA)"]
        UI["Gabriel PWA<br/>Chat · Hub · Body · Memory · Settings"]
    end
    subgraph Pi["Raspberry Pi 5 (8 GB)"]
        TS["Tailscale Serve<br/>HTTPS :8889"]
        G["server.py<br/>stdlib HTTP + streaming<br/>127.0.0.1:8888"]
        DB[("SQLite<br/>memories · chat · settings")]
        O["Ollama<br/>llama3.2:3b (kept hot)"]
        T["Tool layer"]
        SYS["/proc, /sys, systemd"]
        DK["Docker Engine<br/>homelab containers"]
        USB[("USB drive<br/>files/ · media/")]
        MB["Maid Bot log"]
    end
    UI -- "tailnet HTTPS" --> TS --> G
    G <--> DB
    G -- "streaming chat" --> O
    G --> T
    T --> SYS
    T --> DK
    T -- "read-only, jailed" --> USB
    T --> MB
```

**Request flow for a chat message:** intent routing picks the tools a question needs (vitals, containers, Tailnet, files, memory), tools run with permission checks, the verified readout streams to the phone, and then the local model adds a short takeaway using only the live data it was given.

## Features

| Tab | What it does |
| --- | --- |
| **Chat** | Streaming Markdown replies, code copy buttons, quick-action chips, expandable "Live from the Pi" tool cards |
| **Hub** | Live status dots for every self-hosted app (parallel probes, about 50 ms), Tailnet devices and Taildrop queue, read-only file browser with inline image/PDF/audio/video preview |
| **Body** | CPU temperature, load, RAM, swap, SD and USB storage, Ollama status, systemd services, Docker containers with one-tap logs and confirmed restarts, Maid Bot activity feed |
| **Memory** | Search, add, edit, and delete persistent memories (SQLite); also "remember ..." / "forget ..." in chat |
| **Settings** | Model, temperature, context size, max tokens, warm-model button, persona instructions, five tool permission toggles, JSON export, clear history |

## API (selected)

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/api/health` | Liveness, model readiness, version |
| POST | `/api/chat` | Chat with tool routing (streamed) |
| GET | `/api/hub` | App directory with live status |
| GET | `/api/tailscale` | Tailnet self, peers, Taildrop queue |
| GET | `/api/files` | Jailed, read-only directory listing |
| GET | `/api/files/download` | Jailed file download / inline preview |
| GET | `/api/memories` | List and search memories |
| GET | `/api/settings` | Settings, persona, permissions, hub links |
| GET | `/api/export` | Export chat + memories as JSON |

See `server.py` for the full route table (vitals, containers, logs, restarts, memory edits, settings updates).

## Security model

- **Network:** listens on `127.0.0.1:8888` only. Remote access is exclusively through Tailscale Serve (tailnet-only HTTPS with automatic certificates); nothing is port-forwarded to the internet.
- **Files:** every path is resolved with `realpath` and must stay inside an allowed root; listings and downloads are read-only.
- **Containers:** names are validated against a strict regex before any `docker` call; restarts require an exact container name and a confirmation in the UI.
- **Permissions:** each tool family (vitals, Docker inspect, Docker restart, USB/Maid Bot, memory writes) can be switched off in Settings.
- **Secrets:** none in the code. Site-specific values come from `.env` (see `.env.example`), which is git-ignored.

## Install

```bash
# On the Pi (Raspberry Pi OS / Debian 13, Python 3.11+, Ollama installed)
ollama pull llama3.2:3b
mkdir -p ~/homelab && git clone https://github.com/ispence2/gabriel-pi-agent ~/homelab/gabriel
cd ~/homelab/gabriel && cp .env.example .env && nano .env

# systemd service (replace <USER> with your username)
sed "s/<USER>/$USER/g" deploy/gabriel.service | sudo tee /etc/systemd/system/gabriel.service
sudo systemctl daemon-reload && sudo systemctl enable --now gabriel

# Publish to your tailnet over HTTPS
sudo tailscale serve --bg --https=8889 http://127.0.0.1:8888
```

### Add it to your iPhone Home Screen

1. Install Tailscale on the iPhone, sign in, and turn on **VPN On Demand** so it reconnects automatically.
2. Open `https://<your-pi>.<tailnet>.ts.net:8889` in **Safari**.
3. Tap **Share**, then **Add to Home Screen**, then **Add**. Gabriel opens full-screen like a native app.

## Tech stack

Python 3 standard library · SQLite (WAL) · streaming HTTP · Ollama · vanilla JavaScript/CSS PWA · systemd · Docker CLI · Tailscale Serve

## Related

- [maid-bot](https://github.com/ispence2/maid-bot) - the file auto-sorter whose activity Gabriel reports
- [blackpi2-homelab](https://github.com/ispence2/blackpi2-homelab) - the full Pi 5 homelab Gabriel lives on

## License

MIT
