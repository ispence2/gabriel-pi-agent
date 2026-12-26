# Gracie - Private Personal AI Companion for Raspberry Pi 5

> A private AI agent that lives on a Raspberry Pi 5 and treats the Pi as its body: it chats through a local LLM, reads its own live vitals, manages Docker containers, browses the USB drive, remembers facts, and ships as an installable iPhone-first PWA over Tailscale HTTPS.

![Python](https://img.shields.io/badge/Python-3.13%20stdlib-3776AB?logo=python&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-qwen2.5%3A3b-000000)
![Raspberry Pi](https://img.shields.io/badge/Raspberry%20Pi%205-8%20GB-C51A4A?logo=raspberrypi&logoColor=white)
![Tailscale](https://img.shields.io/badge/Tailscale-HTTPS%20Serve-242424?logo=tailscale)
![License: MIT](https://img.shields.io/badge/License-MIT-green)

## Highlights

- **Clean modular stdlib core:** cohesive Python modules (`server.py`, `db_layer.py`, `pi_metrics.py`, `mood_engine.py`, `voice_tts.py`, `abilities.py`, `media_dl.py`) built on Python 3.13 stdlib (`ThreadingHTTPServer`, `sqlite3`, `urllib`) with optional Piper TTS and BeautifulSoup/Lynx CLI browsing.
- **Tiny footprint:** about **33-35 MB RSS** in production on a Pi 5, capped by systemd (`MemoryHigh=200M`).
- **Smart routing (v1.2.1):** simple lookups (apps, temperature, RAM, USB space, Maid Bot) are answered instantly from live data without waiting on the LLM (**~33-42 s -> under 0.5 s**); judgment questions ("is my Pi too hot?") get live data plus Pi 5 thresholds; advice questions ("what apps should I add?") go to the model with the app list as quiet background instead of a status dump.
- **Grounded answers:** tool results are fetched *before* the model speaks, the prompt carries an explicit CAN / CANNOT list, and partial replies are saved if a stream drops, so the model never invents temperatures, RAM, disk, or container numbers.
- **Tuned for an 8 GB Pi 5 (on-demand RAM):** Ollama loads local models on demand with `keep_alive: 5m` (`OLLAMA_KV_CACHE_TYPE=q8_0`, `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_MAX_LOADED_MODELS=1`), keeping **5+ GiB RAM free at rest** while leaving cores free for the homelab.
- **Security first:** binds to `127.0.0.1` only, published to the tailnet with Tailscale Serve (HTTPS, tailnet-only); file access is path-jailed (uploads only into the USB roots, the notes root is read-only); every tool is behind a permission toggle.
- **One place per job:** a chat-first PWA with a color-coded slide-out drawer (**Chats**, **Files**, **Schedule**, **System**, **Memory**, **Settings**) and collapsible desktop sidebar, designed for the iPhone first with Home Screen install, safe-area insets, and dark mode.

## What's new in v3.0.2 (Full Abilities Engine, Modular Architecture, Piper Voice & On-Demand RAM)

- **Modular architecture (`v2.9.0`–`v3.0.2`):** Extracted dedicated, zero-circular-import modules out of `server.py`:
  - `db_layer.py` — auto-closing `_ClosingConnection` SQLite wrapper (`WAL`, `foreign_keys=ON`, `chmod 600`), eliminating all unclosed descriptor `ResourceWarning`s.
  - `pi_metrics.py` — thread-safe Raspberry Pi / Linux hardware telemetry (`cpu_percent`, `meminfo`, `disk`, `ips`, `fmt_uptime`, `c_to_f`).
  - `mood_engine.py` — unified Gracie personality across `Default`, `Turbo`, and `NSFW`, 16 full-UI emotion palettes with `700ms` transitions, rolling `MoodStreamScrubber`, Novelty Guard, and smooth `pissed -> annoyed` cooldown inertia.
  - `voice_tts.py` — local offline **Piper TTS** (`POST /api/tts`, `GET /api/tts/<id>.wav` with `HTTP 206` byte-range streaming for iOS Chrome), auto-routing English and Spanish voices, plus **Listen / Stop** buttons and **Auto-Speak** toggle.
  - `abilities.py` — **Full Abilities Engine** with 3-tier safety classification and SQLite `tool_audit_log`:
    - **Google Search + Google AI Mode** (via Gemini native `google_search` grounding with automatic DuckDuckGo fallback).
    - **Fast CLI Browser (`cli_browse`):** headless `/usr/bin/lynx` + BeautifulSoup4 reader (`read`, `links`, `tables`, `lynx` modes) with SSRF loopback/private-IP blocking.
    - **Scoped USB Studio (`/mnt/usbdata/files`):** path-jailed `usb_read_file` & `usb_write_file` (create/overwrite/append, 2 MB cap).
    - **Sandboxed Python Compute (`run_python`):** isolated temp dir, 8s timeout, 256 MB RAM cap.
    - **Personal Ops & Homelab Hands:** SQLite `manage_reminders` & `manage_lists`, `ntfy` push hook, live `docker_stats`, allowlisted `net_diag`, and optional Home Assistant, Jellyfin, and AdGuard Home connectors.
    - **iPhone Shortcuts / Action Button (`POST /api/shortcut`):** fail-closed `401 Unauthorized` Bearer-token endpoint + `GET /api/abilities`, `GET /api/reminders`, `GET /api/lists`.
- **On-demand RAM optimization (`v3.0.2`):** Switched Gracie's Ollama calls and systemd drop-in from `keep_alive=-1` to `5m` idle auto-unload and skipped pre-warming in cloud `Turbo` mode, reclaiming **~3.7 GiB** of idle RAM on an 8 GB Pi 5 without touching 24/7 automations.
- **19-test strict regression suite (`tests/test_gracie.py`):** Passes **19/19** under `python3 -W error::ResourceWarning` covering mood scrubbing, FTS5 self-healing, ETag/304 & security headers, TTS `206` byte ranges, `index.html` cache-bust parity, DB auto-closing, `pi_metrics` contracts, USB jail, Python sandbox, reminders/lists, audit logging, and fail-closed `/api/shortcut`.

## What's new in v2.5.0 (Gracie Rebrand, Emotion-Reactive Mood Themes & iPhone 16 Chrome-iOS Precision Fix)

- **Original Gracie rebrand:** Visible UI, personas (`Default` & `Turbo`), empty-state greeting, drawer header, about note, and PWA manifest (`name: "Gracie"`, `theme_color: "#0F172A"`) are rebranded to **Gracie** — sleek, warm, feminine-presenting personal AI companion — while keeping all underlying file paths, `gabriel.db`, systemd service (`gabriel.service`), and `/api/*` routes 100% backwards-compatible.
- **Emotion-reactive mood theme system:** Deep midnight slate shell (`#0B1120` / `#0F172A` / `#162033`) paired with **Royal Purple** (`#9333EA`) & **Warm Amber Gold** (`#F59E0B`) by default (`content`), plus 5 additional live mood palettes (`caring` `#EC4899`, `excited` `#F59E0B`, `thoughtful` `#6366F1`, `playful` `#C026D3`, `passionate` `#E11D48`) transitioning smoothly over `600ms ease` with subtle ambient glow on topbar & composer. NSFW mode stays isolated with its own rose/crimson styling.
- **Zero-leak mood tag streaming parser (`_MoodTagFilter`):** Gracie optionally opens replies with `[mood:<key>]`; the backend parses and strips the tag across arbitrary SSE chunk splits (and resets cleanly on Turbo fallback), emitting `{"type": "mood", "mood": "<key>"}` over SSE and including `mood` in `/api/chat` + `stats` without ever leaking `[mood:...]` into chat bubbles or SQLite. Invalid tags are silently stripped and ignored.
- **Appearance & Mood settings:** New Settings card with **Auto Mood | Pinned** toggle and 6 color-swatch pills that preview live and persist `theme_mode` / `theme_mood` via `/api/settings`. Chat topbar shows a subtle live mood dot/label in Auto Mood.
- **iPhone 16 (`393×852`) + Chrome-iOS (`393×710`) precision sizing & swipe-first controls:**
  - `#app` defaults to `100dvh` and only overrides `--app-height` with `visualViewport.height` while the keyboard is actively open (`vv.height < window.innerHeight - 100`), eliminating dead gaps behind Chrome's bottom toolbar.
  - Consistent `var(--sb)` safe-area usage with `0px` fallbacks everywhere outside `:root`.
  - Compact `51px` single-row topbar, refined `14.5px`/`15px` mobile typography (keeping all inputs/textareas strictly `16px` to prevent iOS focus zoom), sleek `34–38px` secondary chips/pills/buttons, and full `>=44px` primary nav/send buttons.
  - Chrome-iOS-safe swipe-first drawer: right-swipe inside the main body (`startX >= 28`, `dx > 55`, `|dx| > 1.8*|dy|`) opens the drawer without fighting Chrome's `0–24px` Back/Forward edge gesture; skips horizontal scrollers; swipe-left closes drawer; swipe-down dismisses bottom sheets.

## What's new in v2.4.2 (Full-Roster Work Schedule OCR + Coworkers)

- **Full store roster Vision OCR (`SCHEDULE_OCR_SCHEMA`):** Upgrades `POST /api/schedules/ocr` to extract the **entire weekly store schedule** for every employee shown on the sheet, using `gemini-3-flash-preview` with automatic fallback (`gemini-2.5-flash` -> configured Turbo model -> `gemini-flash-lite-latest`), `maxOutputTokens: 8192`, and `temperature: 0.1` so dense printed multi-column schedules parse accurately without truncating.
- **Coworkers & overlap computation:** Idempotent `init_v242()` migration adds `roster_json` to `work_schedules`. Smart owner matching handles formats like `LAST, FIRST`, `Last, F`, and `First L`, populates each day card with overlapping/same-day coworkers (`coworkers[]` with `overlaps`), and **never fails with 422 when shifts were parsed** (unmatched rosters still save `201` with a **This is me** prompt). `PUT /api/schedules/<id>` supports switching `owner_employee_name` or updating `roster`/`shifts`.
- **Upgraded Schedule UI:** `My Shifts | Full Roster` toggle, automatic **Today** card highlight, compact coworker pills (`Name · 8a–4p`) under each shift, day-grouped **Full Roster** (Mon–Sun cards with your row highlighted in emerald and **This is me** buttons), immediate Gemini Vision parsing spinner, and prominent dismissible error banners on any failure/`422`.
- **`get_work_schedule` chat tool:** Now reports who you are working with each day (and overlap status) so you can ask *"Who am I working with Friday?"*.

## What's new in v2.4.1 (Phase 1B: Work Schedule OCR + v2.4.0 QA fixes)

- **Work Schedule OCR (Gemini Vision Structured Outputs):** Upload a photo or screenshot of a weekly schedule right in the **Schedule** view (`POST /api/schedules/ocr`). Uses Gemini's native `generateContent` JSON `responseSchema` (via the configured Turbo API key, header auth `x-goog-api-key`, zero extra dependencies) to extract only your shifts from multi-employee rosters, normalize ISO dates and 24-hour times, validate weekly hours against printed totals, and flag uncertain/blurry cells instead of guessing.
- **Persistent schedule storage:** New `work_schedules` SQLite table in `gabriel.db` (covered automatically by nightly DB backups and `/api/export`), with original photos saved safely under `/mnt/usbdata/files/Work/schedules/` and served with `nosniff` + sandbox CSP.
- **Full REST API & chat tool:** `GET /api/schedules`, `GET /api/schedules/<id>`, `GET /api/schedules/<id>/image`, `POST /api/schedules`, `POST /api/schedules/ocr`, `PUT /api/schedules/<id>`, `DELETE /api/schedules/<id>`, plus the new `get_work_schedule` tool in `Default` and `Turbo` modes (strictly disabled in `NSFW` mode).
- **Mobile-first Schedule UI:** Emerald-accented 7-day shift cards with 12-hour times, durations, role badges, warnings, week switcher, original photo lightbox, manual **+ Add Week**, inline 2-tap delete confirmation, and a tap-to-edit bottom sheet for fixing any shift or week detail in two seconds.
- **v2.4.0 QA fixes:** Fixed `search_past_chats` so `exclude_cid` strictly excludes the active conversation; removed duplicate `#chatSearch` focus timer on `Cmd/Ctrl+K` so focus stays on `#drawerChatSearch`; updated `#setTempUnit` to refresh via `loadSysTab(true)`.

## What's new in v2.4.0 (Phase 1A: Chunked uploads, slide-out drawer, iOS PWA fixes, recall & KB isolation)

- **100 MB+ chunked streaming uploads:** Both **Sorter** and **Manual Upload** now slice files sequentially in **3 MB chunks** (zero-copy `file.slice()`, concurrency = 1) with 3× retry, live progress %, and Cancel/abort support. The server streams each chunk in **64 KB blocks** directly to `/mnt/usbdata/.upload-tmp/` (same mount for instant atomic `os.replace()` with zero `EXDEV` and zero microSD wear), enforces strict path sanitization and a 500 MB cap, cleans up `.part` files on abort, and auto-sweeps stale chunks older than 2 hours. Opening large (>10 MB) or binary files now shows a safe metadata + Download card instead of hanging mobile WebViews.
- **iOS standalone PWA keyboard & composer fixes:** Replaced `position: fixed` on `#app` and the composer with a normal-flow flex shell synced to `visualViewport.height` (`--app-height`) plus shrink-heal reflow on blur/visibility change and no `transform` layer desync. On mobile/touch keyboards, Return/Enter inserts a newline and only the Send button submits (desktop keeps Enter = send, Shift+Enter = newline). Streaming auto-scroll now pauses immediately when scrolling up (>80 px from bottom) and resumes at the bottom.
- **Slide-out drawer UI with color coding:** Replaced the bottom tab bar with a clean ChatGPT/Grok-style left **slide-out drawer** (collapsible docked sidebar on desktop `>=1024px`, native `inert` on mobile to prevent ghost taps) containing color-coded navigation (**Chats**, **Files**, **Schedule** Phase 1B OCR placeholder, **System**, **Memory**, **Settings**) plus searchable chat history right inside the drawer. Every existing feature (Brain Mode pill switcher, Sorter, Manual Upload folder picker, Maid Bot status bar, media downloader `#dlLive`, Routines, KB, Skills) is preserved.
- **Recall, KB isolation & Fahrenheit preference:** Added FTS5-indexed past-chat recall (`search_past_chats`, strictly filtered by `conversations.mode` so Gabriel never sees NSFW chats and disabled in NSFW mode) with compact snippets for `Default` and richer snippets + wider history window (up to 28 messages) for `Turbo`. Stopped over-aggressive `auto_context` KB injection on general/system questions and disabled it completely in `NSFW` mode. Added a **Temperature unit (°F / °C)** setting (defaulting to **°F** with memory fallback) honored by **Pi Vitals**, `get_vitals`, health alerts, and System UI tiles.
- API: `POST /api/upload/chunk`, `POST /api/upload/abort`, `GET /api/chat/search?mode=`, `GET /api/context?mode=`, `temp_unit` in `/api/settings`, `/api/health`, and `/api/vitals`.

## What's new in v2.3.0 (Chat threads, attachments, Save to Knowledge, full Drive sync)

- **Multiple chat threads + chat search:** a **Chats** button in the Chat header opens a sheet listing every conversation (newest first, with message count and last-message preview). From there you can start **+ New Chat**, switch threads, **Rename** inline, or **Delete** (with a confirm). **Search chats…** searches messages across all threads and jumps straight to the matching message. Existing history is migrated into a **Main Chat** thread. A "New Chat" thread is auto-titled from its first message. Chat, streaming, clear, and Retry are all scoped to the current thread, so threads never share context.
- **Photo & file uploads in Chat:** a paperclip button (44x44) next to the composer attaches photos, PDF, Word (.docx), and text/code files; images can also be pasted or dropped in. Large photos are resized in the browser (max 1280 px, JPEG 0.82) before upload. Attachments show as removable preview chips, and sent photos stay visible inline in the chat (tap to view full size). With Turbo Brain on, photos go to the cloud model as OpenAI-compatible `image_url` parts; on the local text-only model, Gabriel says photos need Turbo Brain. Documents are converted to text (UTF-8 text/code, `pdftotext` for PDF, stdlib `zipfile` for .docx) so both Turbo and local models can read them. Uploads are capped at 15 MB, limited to known types, stored under random ids, and served with `nosniff`.
- **Save to Knowledge:** every Gabriel reply has a **Save** button next to Copy that stores the reply in the FTS5 knowledge base as a note (title taken from its first heading or line). **Memory -> Knowledge** gets **+ Upload File** for .txt, .md, .pdf, .docx, .csv and .json; the file is copied to `USB files/GabrielKB/` and indexed right away.
- **Full Google Drive sync:** `scripts/sync_lore_rclone.sh` now copies your whole Google Drive (`gdrive:`) into `USB files/GoogleDrive/` (shown in Files -> USB Files), exporting Google Docs/Sheets/Slides as docx/csv/pdf, skipping OS junk and files over 50 MB, and never deleting local copies. The knowledge re-index picks up `GoogleDrive/` and `GabrielKB/` (including .csv, plus .json in those folders). One-time setup: `rclone config` with a remote named `gdrive` (type drive, read-only scope).
- API: `GET/POST /api/conversations`, `PATCH/DELETE /api/conversations/{id}`, `GET /api/history?conversation_id=`, `GET /api/chat/search?q=`, `POST /api/chat/upload`, `GET /api/uploads/{id}`, `POST /api/knowledge/upload`, `POST /api/knowledge/save-reply`. Still 4 bottom tabs + Settings gear.

## What's new in v2.2.1 (UI polish + everyday QoL)

- **Copy everywhere:** a one-tap **Copy** button under every message (yours and Gabriel's) with a "Copied" checkmark, plus the existing code-block Copy button, now with an icon and a friendly language label (e.g. "Python", "Bash"). Copying uses the Clipboard API and falls back to `execCommand` where it isn't available. Memory cards get a small copy icon, file rows get a copy-path button, and the note/log sheet gets **Copy**.
- **Composer:** auto-grows up to about 6 lines (then scrolls inside), resizes right after a paste, stays at 16 px so iOS Safari doesn't zoom, and tapping Send keeps the keyboard open. On desktop, Enter sends and Shift+Enter adds a new line. The Send button is 44x44 px and turns into **Stop** while Gabriel replies; stopping keeps the partial text and leaves the composer usable.
- **Retry / Edit:** **Retry** on the latest reply regenerates it (the old turn is removed first, so history has no duplicates). **Edit** on your messages loads the text back into the composer.
- **Scroll-to-latest button** appears when you scroll up. While a reply streams, scrolling up stops auto-follow, and the button gets a gold ring when new text arrives.
- **Engine pill:** shows **Turbo · Gemini** or **Local · Qwen**. Tapping it switches Turbo on or off if an API key is saved; if not, it opens Settings -> Turbo Brain.
- **Markdown:** tables scroll sideways on phones and keep whole words intact, multi-line blockquotes render as one quote, and the skill / Auto-RAG context lines are collapsible pills.
- **Toasts** now appear just above the composer and tab bar. Desktop shortcuts: `/` or `Cmd/Ctrl+K` focuses the chat box, and `Esc` closes Settings or a sheet. Touch targets are larger, and there's a wider layout on desktop. Still vanilla HTML/CSS/JS and still 4 bottom tabs + Settings gear.
- API: `POST /api/history/drop-last-turn` (used by Retry).

## What's new in v2.2.0 (Skills + Auto-RAG + Gemini)

- **Skills / playbooks**: a `skills` table with 4 built-in playbooks (CompTIA A+ Tutor, Homelab Troubleshooter, Lore Helper, Daily Brief). A fast intent router (`match_skill`, ~1 ms warm) scores whole-word/phrase triggers with a threshold so ordinary chat doesn't trigger a skill, then adds a compact `[Active Skill: ...]` block to that turn only (Local and Turbo modes).
- **`save_skill` tool**: teach Gabriel in chat ("save a skill for...", "next time I ask..., do it this way") and it saves a learned playbook. The tool is only offered on teaching turns, which keeps small models focused.
- **Fabric starter pack**: `scripts/import_fabric_skills.py` imports 12 short playbooks adapted from [danielmiessler/Fabric](https://github.com/danielmiessler/Fabric) (MIT). It is idempotent and keeps your edits.
- **Auto-Context Pre-Fetch (Auto-RAG)**: before the model runs, an FTS5 + term-specificity lookup (~5-15 ms) adds up to 2 strong knowledge snippets plus any matching memories that aren't already in the prompt, capped at about 1,200 characters, to the current turn. The chat shows "Using skill: ..." and "Loaded context: ..." status lines. There's a Settings toggle.
- **Gemini (free tier) is the default Turbo preset** (`gemini-flash-lite-latest` via the OpenAI-compatible endpoint; `gemini-2.5-flash` now returns 404 for new keys, so saved settings are migrated). Turbo handles tool calls that omit index/id, final usage chunks with empty `choices`, empty-parameter tool schemas, and Gemini 3 thought signatures (`extra_content`), which are passed back on tool turns. A 503 is retried once. It keeps thinking low so answers aren't cut off. Gemini's HTTP 400 for a bad key reads as "invalid API key". Turbo still falls back to the local model.
- UI: **Memory -> Memories | Knowledge | Skills** (trigger chips, on/off switch, view/edit/delete, + Add Skill, Test a Message), still 4 bottom tabs.
- API: `GET/POST /api/skills`, `GET/PATCH/DELETE /api/skills/{id}`, `GET /api/skills/match?q=`, `GET /api/context?q=`.

## What's new in v2.1.0 (Standalone Bundle)

- **Local routines + scheduler:** a lightweight background scheduler (60 s tick, Pi local time, one worker so chat is never blocked) runs routines such as a nightly knowledge re-index, a morning Pi health & backup check, an optional daily CompTIA A+ study quiz, and an rclone-based Google Drive lore sync. Runs are logged in SQLite (`routines` and `routine_runs`), missed daily slots catch up within 6 h, and a new `routines` chat tool can list routines or run one on request. The System tab has a **Status | Routines** toggle.
- **Free iPhone push alerts with ntfy:** routine results can be pushed to a private, randomly generated ntfy topic (`gabriel-pi-<16 hex>`), with a **Send Test Push** button in Settings.
- **Optional Turbo Brain:** flip a switch in Settings to let any OpenAI-compatible API (Groq, OpenRouter, xAI, OpenAI, Gemini, or custom) do the thinking with the **same native tools**, streamed over SSE. If the cloud call fails for any reason (bad key, rate limit, network, timeout), Gabriel shows a short notice and finishes the turn on the local model. The API key never leaves the server: GET endpoints only return `turbo_api_key_set` and a masked hint. Off by default, so the default cost stays $0.
- **Handoff knowledge notes:** a new `handoff` knowledge source for reference notes seeded from outside the app.
- A small **Local / Turbo** pill in the Chat header shows which brain is active and opens Settings.

## What's new in v2.0.0

- **Model:** `qwen2.5:3b` is the default local model (chosen over `llama3.2:3b` in an A/B benchmark on the Pi: faster tokens/s, lower RAM, cleaner tool calls).
- **Native 12-tool agent loop (Phase 1):** the model calls Ollama tools itself (`get_vitals`, `get_apps`, `list_files`, `kb_search`, `web_search`, `fetch_page`, ...), can call several tools in parallel, and streams live tool steps plus the reply word by word. Instant shortcuts for simple lookups are kept.
- **Live web search (Phase 2):** DuckDuckGo search with fallbacks, with source links in answers. `fetch_page` is SSRF-guarded: loopback, private, link-local, Tailscale (`100.64.0.0/10`, `*.ts.net`) and non-HTTP(S) URLs are blocked. Web access can be switched off in Settings.
- **SQLite FTS5 knowledge base (Phase 3):** indexes `.txt`, `.md`, `.pdf` and `.docx` files from the USB files folder and the notes root, plus saved notes; searched with BM25 ranking via `kb_search`. Folders named `Previous USB contents...` (pre-format backups) are excluded and pruned. The Memory tab has a **Memories | Knowledge** toggle.

## Architecture

```mermaid
flowchart LR
    subgraph Phone["iPhone (Safari PWA)"]
        UI["Gabriel PWA<br/>Chat · Files · System · Memory · Settings"]
    end
    subgraph Pi["Raspberry Pi 5 (8 GB)"]
        TS["Tailscale Serve<br/>HTTPS :8889"]
        G["server.py<br/>stdlib HTTP + streaming<br/>127.0.0.1:8888"]
        DB[("SQLite + FTS5<br/>memories · chat · settings · knowledge")]
        O["Ollama<br/>qwen2.5:3b (kept hot)"]
        T["Tool layer"]
        SYS["/proc, /sys, systemd"]
        DK["Docker Engine<br/>homelab containers"]
        USB[("USB drive<br/>files/ · media/ · Inbox")]
        MB["Maid Bot log"]
    end
    UI -- "tailnet HTTPS" --> TS --> G
    G <--> DB
    G -- "streaming chat" --> O
    G --> T
    T --> SYS
    T --> DK
    T -- "jailed browse + upload" --> USB
    T --> MB
    WEB["Web search / pages<br/>(SSRF-guarded)"]
    T --> WEB
```

**Request flow for a chat message:** instant lookups are answered directly from live data; other messages go to the native tool-calling agent loop, which calls tools as needed and streams the answer. Legacy routing: classifies the message as an instant lookup, a judgment question, advice, or plain chat. Lookups run their tools with permission checks and stream the verified readout immediately; judgment and advice questions pass the live data (with Pi 5 temperature and disk thresholds pre-computed) to the local model, which answers the actual question.

## Features

| Tab | What it does |
| --- | --- |
| **Chat** | Streaming Markdown replies, copy buttons on messages and code blocks, Retry, Edit/reuse, Stop, quick actions (Pi Vitals, Apps, USB Storage, Maid Bot), expandable "Live from the Pi" tool cards |
| **Files** | Browse USB Files, Media, and a read-only notes folder; **Upload here**, **Send to Inbox** (Maid Bot sorts it), **New folder**, inline image/PDF/audio/video preview, and Maid Bot's recent moves |
| **System** | CPU temperature, load, RAM, swap, SD and USB storage, Tailnet devices and Taildrop queue, core systemd services, and **one unified list of the 5 self-hosted apps** (Immich, Jellyfin, Vaultwarden, Home Assistant, AdGuard Home) with status dot, **Open**, **Logs**, and confirmed **Restart**; a **Routines** view with enable switches, Run now, last results, and + Add Routine |
| **Memory** | Search, add, edit, and delete persistent memories (SQLite); also "remember ..." / "forget ..." in chat; **Memories / Knowledge** toggle for knowledge-base notes and indexed docs |
| **Settings (gear)** | Model, temperature, context size, max tokens, warm-model button, persona instructions, tool permission toggles, iPhone push alerts (ntfy), optional Turbo Brain cloud API, JSON export, clear history |

## API (selected)

| Method | Endpoint | Purpose |
| --- | --- | --- |
| GET | `/api/health` | Liveness, model readiness, version |
| POST | `/api/chat/stream` | Chat with smart routing (streamed) |
| GET | `/api/vitals` | Live Pi vitals |
| GET | `/api/apps` | The 5 apps with live status |
| GET | `/api/tailscale` | Tailnet self, peers, Taildrop queue |
| GET | `/api/files` | Jailed directory listing |
| GET | `/api/files/download` | Jailed file download / inline preview |
| POST | `/api/files/upload` | Upload into a writable root (USB Files, Media, Inbox) |
| POST | `/api/files/mkdir` | Create a folder in a writable root |
| GET | `/api/memories` | List and search memories |
| GET | `/api/settings` | Settings, persona, permissions |
| GET | `/api/export` | Export chat + memories as JSON |
| GET / POST | `/api/routines` | List routines with recent runs / create a routine |
| PATCH / DELETE | `/api/routines/{id}` | Enable, disable, or edit a routine / delete it |
| POST | `/api/routines/{id}/run` | Run a routine now and return its summary |
| POST | `/api/ntfy/test` | Send a test push to the configured ntfy topic |
| POST | `/api/turbo/test` | Check the optional cloud API settings |
| GET / POST | `/api/conversations` | List chat threads / create a thread |
| PATCH / DELETE | `/api/conversations/{id}` | Rename / delete a thread (and its messages) |
| GET | `/api/chat/search?q=` | Search messages across all threads |
| POST | `/api/chat/upload` | Upload a chat attachment (multipart or base64 JSON, max 15 MB) |
| GET | `/api/uploads/{id}` | Fetch a stored chat attachment |
| POST | `/api/knowledge/upload` | Upload a document into the knowledge base |
| POST | `/api/knowledge/save-reply` | Save an assistant reply to the knowledge base |

See `server.py` for the full route table (vitals, containers, logs, restarts, memory edits, settings updates).

## Security model

- **Network:** listens on `127.0.0.1:8888` only. Remote access is exclusively through Tailscale Serve (tailnet-only HTTPS with automatic certificates); nothing is port-forwarded to the internet.
- **Files:** every path is resolved with `realpath` and must stay inside an allowed root; uploads and new folders are only allowed in the USB roots, and the notes root is strictly read-only.
- **Containers:** names are validated against a strict regex before any `docker` call; restarts require an exact container name and a confirmation in the UI.
- **Permissions:** each tool family (vitals, Docker inspect, Docker restart, USB/Maid Bot, memory writes) can be switched off in Settings.
- **Cloud key (optional Turbo Brain):** stored only in the local SQLite database (keep it `chmod 600`), never returned by any GET endpoint, and scrubbed from logs, stream events, and error messages.
- **Secrets:** none in the code. Site-specific values come from `.env` (see `.env.example`), which is git-ignored.

## Install

```bash
# On the Pi (Raspberry Pi OS / Debian 13, Python 3.11+, Ollama installed)
ollama pull qwen2.5:3b
mkdir -p ~/homelab && git clone https://github.com/ispence2/gabriel-pi-agent ~/homelab/gabriel
cd ~/homelab/gabriel && cp .env.example .env && nano .env

# systemd service (replace <USER> with your username)
sed "s/<USER>/$USER/g" deploy/gabriel.service | sudo tee /etc/systemd/system/gabriel.service
sudo systemctl daemon-reload && sudo systemctl enable --now gabriel

# Publish to your tailnet over HTTPS
sudo tailscale serve --bg http://127.0.0.1:8888              # https://your-pi.your-tailnet.ts.net
sudo tailscale serve --bg --https=8889 http://127.0.0.1:8888 # optional second URL
```

### Add it to your iPhone Home Screen

1. Install Tailscale on the iPhone, sign in, and turn on **VPN On Demand** so it reconnects automatically.
2. Open `https://your-pi.your-tailnet.ts.net` (or `:8889`) in **Safari**.
3. Tap **Share**, then **Add to Home Screen**, then **Add**. Gabriel opens full-screen like a native app.

## Changelog

- **v2.3.9** - **Wide Turbo Knowledge Base reading**: in Turbo (cloud Gemini) mode, `kb_search` now returns full document bodies instead of ~24-word snippets (up to 20 documents / ~160,000 characters, grouped with the primary canon first, near-identical copies such as a Markdown bible and its Google Drive export de-duplicated, and limited to the named project when the question names one). New Turbo-only tool `kb_read_doc` reads whole documents by id, title, or series/project name (up to ~220,000 characters per call, with an `offset` to continue). When the owner asks about a story, lore bible, project or document, Turbo pre-loads the matching documents' full text (up to ~150,000 characters) before answering, and Turbo's system prompt tells the model to read the body rather than titles or link lists. Turbo auto-context (when enabled) now gets up to ~32,000 characters of document body and skips link-only paragraphs. Default and NSFW keep the compact Knowledge Base behaviour and are not offered `kb_read_doc`. If Turbo falls back to the local model, the wide Knowledge Base text is stripped so the local context stays small. Fix: the nightly Knowledge Base re-index no longer reports `warn` for password-protected `.docx` files (legacy OLE containers); they are counted as skipped.
- **v2.3.8** - **Media downloader**: ask Gabriel in chat to download a song or video, by name or by pasting a direct link (YouTube, SoundCloud, Bandcamp, Vimeo and other non-DRM sites supported by yt-dlp; DRM services such as Spotify, Apple Music and Netflix are refused). New tools: `search_media` ranks results so official artist / original-poster uploads (artist `- Topic` channels, VEVO, the verified artist or creator channel) come before lyrics videos, re-uploads, slowed/sped-up edits, covers and reactions; `download_media` queues a background download (one at a time) and `download_status` reports progress. Songs are saved as MP3 under `<USB>/media/music/<Artist>/<Album|Singles>/` with Title, Artist, Album, Album Artist, Year, Track and embedded square cover art, enriched from **MusicBrainz** and the **Cover Art Archive** (falling back to the source tags and a square thumbnail). Videos are saved as H.264/AAC MP4 under `<USB>/media/movies/<Channel>/` with title, channel, year and thumbnail metadata. The Files tab shows a live download progress banner. Requires `yt-dlp`, `ffmpeg`/`ffprobe`, `mutagen`, and a JavaScript runtime such as Deno for YouTube; paths can be overridden with `GABRIEL_MUSIC_DIR`, `GABRIEL_VIDEO_DIR`, `GABRIEL_DL_WORK`, `GABRIEL_YTDLP` and `GABRIEL_DENO`. The downloader lives in `media_dl.py` next to `server.py`.
- **v2.3.7** - **Brain Mode** replaces the Turbo switch: a Settings dropdown and a header pill menu pick **Default** (local Gabriel), **Turbo** (cloud Gabriel) or **NSFW** (a local uncensored model, default `huihui_ai/llama3.2-abliterate:3b-instruct-q4_K_M`: 2.2 GB on disk, ~2.6 GB loaded, ~3 tok/s on a Pi 5; any installed model can be chosen). NSFW mode has its own built-in persona that is NOT Gabriel and never receives Gabriel's persona, custom instructions or memories; it only gets knowledge-base search, and only when you ask about your notes or lore. Gabriel and NSFW chats never share a thread (switching opens a separate chat, and the server forks a thread if the modes are mixed). Per-mode custom personalities (`persona_default`, `persona_turbo`, `persona_nsfw`) are edited in Settings with a Default | Turbo | NSFW picker. Settings migrate automatically (`turbo_enabled` → `brain_mode`, `persona_addendum` → `persona_default`; `turbo_enabled` stays as a mirror for older clients). NSFW mode shows a rose pill, its own empty state and a "Message NSFW mode…" composer. Switching modes pre-loads the right local model (only one fits in RAM at a time).
- **v2.3.6** - Files: **Sorter** (formerly Drop to Downloads) drops files into the Downloads hopper for Maid Bot; **Manual Upload** (formerly Upload here) is always visible and opens a folder picker to choose the exact destination (step into subfolders, go up a level, pick files, upload). A live **Maid Bot status bar** reads Maid Bot's atomic status file through `/api/maidbot` (`live_status`, stale after 120 s) and shows Classifying / Sorting file → destination / Idle · last sorted file, polling every 2 s only while sorting or right after a Sorter upload (10 s otherwise, Files tab only). Chat: the keyboard's Send key sends on every device and the on-screen keyboard drops after sending so the full layout returns (desktop keeps focus). The chat Maid Bot tool also reports what is being sorted right now.
- **v2.3.5** - iOS Home Screen app fixes: the shell is pinned edge to edge and only uses a pixel height while the keyboard is open (no more dead gap under the tab bar when iOS reports a short visual viewport); works around WebKit bug 301994 on iOS 26.5+/27, where an installed app's web view stops ~62px above the screen bottom, by dropping the doubled bottom safe-area padding only in that case; a top-edge strip stops the iOS 26/27 status-bar blur from softening the header, plus extra header clearance in standalone mode; solid (non-blurred) top and tab bars; rounded keyboard offsets; a Display readout in Settings (screen, view, safe areas, app vs browser) for diagnosing devices. Verified at 7 viewports plus simulated standalone, WebKit-gap, keyboard-open and Safari-tab cases.
- **v2.3.4** - Universal adaptive app: one layout from 320 px phones to 1920 px+ desktops. Bottom tab bar on phones, an icon rail at 768 px and a 220 px sidebar at 1024 px+ (same 4 tabs, single Settings button pinned at the bottom), compact landscape mode, multi-column grids for Files/System/Memory/Settings, a centered 860 px chat column, centered dialogs for Chats/Logs/KB on larger screens, fluid clamp() type, all four safe-area insets, native-app feel (locked shell, no rubber-banding, no text selection on chrome, press states, swipe-down sheets, view transitions, desktop scrollbars), Ctrl/Cmd+K opens Chats, and a manifest with any orientation and a maskable icon. No service worker. Verified with headless Chromium at 320x568, 375x667, 390x844, 844x390, 768x1024, 1280x800 and 1920x1080 (0 overflow, 0 cropped/overlapping controls, 0 touch targets under 44 px, 0 console errors).
- **v2.3.3** - Flagship frontend pass: 44px touch targets everywhere on phones, one-line header titles, uncropped Files actions, two-line Turbo model presets, focus management + Esc for sheets, race-safe chat/folder/KB loads, O(n) history rendering, keep-scroll after replies, subtle elevation and motion polish. Verified with a headless-Chromium layout audit at 375/390/1280 px (0 overflow, 0 clipped or cropped controls, 0 console errors).
- **v2.3.0** - Multiple chat threads + cross-thread chat search, photo/file attachments in Chat (Gemini vision on Turbo, text extraction for both engines), Save to Knowledge on replies, knowledge-base file upload, full Google Drive sync + indexing.
- **v2.2.1** - UI polish + QoL: copy buttons on messages/code/memories/files/notes, auto-growing composer, Stop, Retry, Edit/reuse, scroll-to-latest, engine pill toggle, scrollable tables, desktop shortcuts.
- **v2.2.0** - Skills/playbooks + router + save_skill, Fabric starter pack importer, Auto-RAG context pre-fetch, Gemini free tier as default Turbo preset, Memory **Memories | Knowledge | Skills**.
- **v2.1.0** - Standalone Bundle: local routines + scheduler, free ntfy push alerts, optional OpenAI-compatible Turbo Brain with automatic local fallback, handoff knowledge notes, System **Status | Routines** toggle, Local/Turbo pill.
- **v2.0.0** - `qwen2.5:3b`, native 12-tool agent loop with streamed tool steps, DuckDuckGo web search and SSRF-guarded page fetch, SQLite FTS5 knowledge base with a Memories | Knowledge UI.

- **v1.2.1** - smart routing (instant lookups, judgment and advice modes), Pi 5 thresholds and a CAN/CANNOT list in the prompt, partial replies saved on dropped streams. Live test suite went from 2 pass / 4 partial / 3 fail to 8 pass / 1 partial / 0 fail.
- **v1.2.0** - one place per job: Chat, Files, System, Memory + Settings gear; file uploads, Send to Inbox, New folder; unified 5-app list; Gabriel served at the tailnet root.
- **v1.1.0** - Hub, Tailnet, and file browser.

## Tech stack

Python 3 standard library (optional media downloader: yt-dlp, ffmpeg, mutagen) · SQLite (WAL) + FTS5 · streaming HTTP · Ollama · vanilla JavaScript/CSS PWA · systemd · Docker CLI · Tailscale Serve

## Related

- [maid-bot](https://github.com/ispence2/maid-bot) - the file auto-sorter whose activity Gabriel reports
- [blackpi2-homelab](https://github.com/ispence2/blackpi2-homelab) - the full Pi 5 homelab Gabriel lives on

## License

MIT
