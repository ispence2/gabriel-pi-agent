"""Gabriel v2.3.8 media downloader: official-source ranking (yt-dlp) + rich tags (MusicBrainz, Cover Art Archive, mutagen).

Downloads go into Jellyfin's media folders on the USB drive:
  audio -> /mnt/usbdata/media/music/<Artist>/<Album|Singles>/<Title>.mp3
  video -> /mnt/usbdata/media/movies/<Title>.mp4   (Maid Bot's video destination; Jellyfin library is Music only today)
One background worker thread, one download at a time, so the Pi stays responsive next to Ollama and Docker.
"""
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HOME = os.path.expanduser("~")
YTDLP = os.environ.get("GABRIEL_YTDLP") or (os.path.join(HOME, ".local/bin/yt-dlp") if os.path.exists(os.path.join(HOME, ".local/bin/yt-dlp")) else (shutil.which("yt-dlp") or "yt-dlp"))
DENO = os.environ.get("GABRIEL_DENO") or (os.path.join(HOME, ".local/bin/deno") if os.path.exists(os.path.join(HOME, ".local/bin/deno")) else (shutil.which("deno") or ""))
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
MUSIC_DIR = os.environ.get("GABRIEL_MUSIC_DIR", "/mnt/usbdata/media/music")
VIDEO_DIR = os.environ.get("GABRIEL_VIDEO_DIR", "/mnt/usbdata/media/movies")
WORK_DIR = os.environ.get("GABRIEL_DL_WORK", os.path.join(HOME, "homelab/gabriel/.downloads"))
MB_UA = "GabrielPiAgent/2.3.8 (https://github.com/ispence2/gabriel-pi-agent)"
MB_BASE = "https://musicbrainz.org/ws/2"
CAA_BASE = "https://coverartarchive.org"
MIN_FREE = 1024 ** 3

_db = None          # set by init(): Gabriel's db() context manager factory
_vet_url = None     # set by init(): Gabriel's SSRF-safe URL checker
_wake = threading.Event()
_worker_started = False
_worker_lock = threading.Lock()
_mb_lock = threading.Lock()
_mb_last = [0.0]
_procs = {}
_procs_lock = threading.Lock()


def init(db_factory, vet_url):
    global _db, _vet_url, _worker_started
    _db, _vet_url = db_factory, vet_url
    with db_factory() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS downloads(
          id INTEGER PRIMARY KEY AUTOINCREMENT, query_or_url TEXT NOT NULL, kind TEXT NOT NULL DEFAULT 'audio',
          artist_hint TEXT, album_hint TEXT, year_hint TEXT,
          status TEXT NOT NULL DEFAULT 'queued', progress_pct REAL DEFAULT 0,
          chosen_title TEXT, chosen_channel TEXT, source_badge TEXT, source_url TEXT, file_path TEXT,
          metadata_json TEXT, error TEXT,
          created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')), finished_at TEXT);
        """)
        # a restart mid-download: mark interrupted jobs so the user can re-ask
        c.execute("UPDATE downloads SET status='error', error='interrupted by a Gabriel restart', "
                  "finished_at=datetime('now','localtime') WHERE status IN ('searching','downloading','tagging')")
    with _worker_lock:
        if not _worker_started:
            threading.Thread(target=_worker, name="media-downloads", daemon=True).start()
            _worker_started = True


# ---------------------------------------------------------------- helpers
def _run(args, timeout=120):
    p = subprocess.run(args, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    return p.returncode, p.stdout, p.stderr


def _ytdlp_base():
    a = [YTDLP, "--no-warnings", "--no-playlist", "--socket-timeout", "20"]
    if DENO:
        a += ["--js-runtimes", "deno:" + DENO]
    return a


def is_url(s):
    return bool(re.match(r"^\s*(https?://|www\.)", str(s or ""), re.I))


DRM_HOSTS = ("spotify.com", "music.apple.com", "tidal.com", "deezer.com", "netflix.com", "hulu.com", "disneyplus.com",
             "max.com", "hbomax.com", "primevideo.com", "amazon.com", "peacocktv.com", "paramountplus.com")


def check_url(url):
    url = str(url or "").strip()
    if url.lower().startswith("www."):
        url = "https://" + url
    if len(url) > 2000 or re.search(r"[\s\x00-\x1f]", url):
        raise ValueError("that doesn't look like a valid URL")
    u = urllib.parse.urlparse(url)
    if u.scheme not in ("http", "https"):
        raise ValueError("only http:// and https:// links can be downloaded")
    host = (u.hostname or "").lower()
    if any(host == h or host.endswith("." + h) for h in DRM_HOSTS):
        raise ValueError("%s uses DRM-protected streams, which the downloader can't fetch; give me the song/video name and "
                         "I'll find the official upload instead" % host)
    _vet_url(url)   # raises for private / loopback / Tailnet / unresolvable hosts
    return url


def safe_part(s, fallback="Unknown"):
    s = re.sub(r'[\x00-\x1f\x7f/\\:*?"<>|]', " ", str(s or ""))
    s = re.sub(r"\s+", " ", s).strip().strip(".").strip()
    if len(s.encode()) > 120:
        s = s.encode()[:120].decode("utf-8", "ignore").strip()
    return s or fallback


def _norm(s):
    s = str(s or "").lower().replace("&", " and ")
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


JUNK_WORDS = (r"official\s*(music\s*)?(video|audio|visuali[sz]er|lyric\s*video|hd\s*video)?|lyrics?\s*(video)?|letra|"
              r"audio|visuali[sz]er|hd|hq|4k|mv|m/v|video\s*oficial|videoclip|official|explicit|clean|"
              r"with\s*lyrics|subtitulado|legendado|color\s*coded\s*lyrics")
JUNK_RE = re.compile(r"\s*[\(\[\{]\s*(?:" + JUNK_WORDS + r")\s*[\)\]\}]", re.I)


def clean_title(t):
    t = str(t or "")
    prev = None
    while prev != t:
        prev, t = t, JUNK_RE.sub("", t)
    t = re.sub(r"\s*[|｜]\s*(official.*|lyrics?.*|audio.*|hd|4k)\s*$", "", t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip(" -–—|") or str(t)


def split_artist_title(title, channel=""):
    """'Artist - Song (Official Video)' -> (artist, song); otherwise ('', cleaned title)."""
    t = clean_title(title)
    m = re.match(r"^(.{1,80}?)\s+[-–—]\s+(.+)$", t)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    ch = re.sub(r"\s*-\s*Topic$", "", channel or "", flags=re.I)
    ch = re.sub(r"VEVO$", "", ch, flags=re.I).strip()
    return ch, t


def strip_topic(ch):
    return re.sub(r"\s*-\s*Topic$", "", str(ch or ""), flags=re.I).strip()


# ---------------------------------------------------------------- search + official/OP ranking
BAD_VARIANTS = [
    (r"\b(lyrics?|letra|lyric video|with lyrics|subtitulado|color coded)\b", "lyrics video"),
    (r"\bslowed\b|\breverb\b|\bsped\s*up\b|\bspeed\s*up\b|\bnightcore\b", "slowed/sped-up edit"),
    (r"\b8d\b", "8D audio"), (r"\bbass\s*boosted\b", "bass boosted"), (r"\bkaraoke\b", "karaoke"),
    (r"\binstrumental\b", "instrumental"), (r"\bcover(ed)?\b", "cover"), (r"\blive\b", "live version"),
    (r"\breaction\b|\breacts?\b", "reaction"), (r"\b(1|one)\s*hour\b|\bloop(ed)?\b|\b10\s*hours?\b", "loop/1 hour"),
    (r"\bclean version\b", "clean version"), (r"\btiktok\b|\bshorts?\b", "TikTok/short clip"),
    (r"\bedit\b|\bfan\s*made\b|\bfanmade\b", "fan edit"), (r"\bremix\b", "remix"),
    (r"\b(full album|playlist|mix|megamix|compilation)\b", "mix/compilation"),
    (r"\b(acceptance speech|interview|behind the scenes|making of|teaser|trailer)\b", "not the song/video itself"),
]


def _candidates(query, n=10):
    rc, out, err = _run(_ytdlp_base() + ["--flat-playlist", "--dump-json", "ytsearch%d:%s" % (n, query)], timeout=60)
    rows = []
    for line in out.splitlines():
        try:
            rows.append(json.loads(line))
        except ValueError:
            pass
    if not rows and rc != 0:
        raise RuntimeError("YouTube search failed: " + (err.strip().splitlines() or ["unknown error"])[-1][:200])
    return rows


def _full_info(url):
    rc, out, err = _run(_ytdlp_base() + ["--dump-json", "--skip-download", url], timeout=90)
    for line in out.splitlines():
        try:
            return json.loads(line)
        except ValueError:
            pass
    raise RuntimeError("couldn't read that link: " + (err.strip().splitlines() or ["no metadata"])[-1][:220])


def score_candidate(c, query, kind, artist_hint="", rank=0):
    title = c.get("title") or ""
    channel = c.get("channel") or c.get("uploader") or ""
    ch_clean = strip_topic(re.sub(r"VEVO$", "", channel, flags=re.I))
    t_norm, q_norm, ch_norm = _norm(title), _norm(query), _norm(ch_clean)
    verified = bool(c.get("channel_is_verified"))
    dur = c.get("duration") or 0
    views = c.get("view_count") or 0
    score, why, flags = 0.0, [], []
    t_artist, t_song = split_artist_title(title, channel)
    hint = _norm(artist_hint)
    # who is the requested artist / creator?
    wanted = hint
    if not wanted:
        if t_artist and _norm(t_artist) != ch_norm and _norm(t_artist) in q_norm:
            wanted = _norm(t_artist)
        else:
            # query words that appear in some candidate channel are likely the creator; fall back to query minus title words
            wanted = ""
    topic = bool(re.search(r"\s-\sTopic$", channel, re.I))
    vevo = bool(re.search(r"vevo$", channel, re.I)) or "vevo" in _norm(c.get("uploader_id") or "")
    if kind == "audio" and topic:
        score += 60; why.append("Official Topic channel (YouTube Music studio audio)")
    if vevo:
        score += 40; why.append("VEVO artist channel")
    name_match = False
    if wanted and ch_norm:
        if ch_norm == wanted or wanted in ch_norm or ch_norm in wanted:
            name_match = True
    dashed = bool(re.match(r"^(.{1,80}?)\s+[-–—]\s+(.+)$", clean_title(title)))
    if not name_match and not wanted and ch_norm and len(ch_norm) > 2:
        # channel name appears in the query (e.g. "NetworkChuck CompTIA" / channel NetworkChuck)
        if ch_norm in q_norm or (dashed and t_artist and _norm(t_artist) == ch_norm and kind == "audio"):
            name_match = True
    if not name_match and wanted and dashed and kind == "audio" and _norm(t_artist) and (_norm(t_artist) == wanted):
        # "Artist - Song" titled upload from the artist's own channel spelled differently
        if ch_norm and (wanted in ch_norm or ch_norm in wanted):
            name_match = True
    if name_match and not topic:
        score += 45
        why.append("Matches requested artist" if kind == "audio" else "Matches requested creator")
        if verified:
            score += 12
            why.append("Verified artist channel" if kind == "audio" else "Verified creator channel")
    elif verified and not topic:
        score += 6
    if re.search(r"\bofficial\s*(music\s*)?(video|audio|visuali[sz]er)\b", title, re.I) and (name_match or topic or vevo):
        score += 10; why.append("Marked Official by the artist" if kind == "audio" else "Official upload")
    elif re.search(r"\bofficial\b", title, re.I):
        score += 2
    # title relevance: song words from the query should appear in the title
    q_words = set(q_norm.split()) - set(_norm(t_artist).split() if name_match else []) - {"official", "audio", "video", "song", "the"}
    if kind == "video" and wanted:
        q_words -= set(wanted.split())   # the creator's name says who, not what: score the topic words
    if q_words:
        hit = len([w for w in q_words if w in t_norm.split() or w in t_norm]) / len(q_words)
        score += (20 if kind == "audio" else 45) * hit   # videos: the requested topic matters more than the channel alone
        if hit < 0.34:
            score -= 15
        if kind == "video" and t_norm == q_norm:
            why.append("Exact title match")
    for pat, label in BAD_VARIANTS:
        if re.search(pat, title, re.I) and not re.search(pat, query, re.I):
            score -= 35; flags.append(label)
    if kind == "audio":
        if dur and (dur < 60 or dur > 600) and not re.search(r"\b(mix|live|album|hour|extended)\b", query, re.I):
            score -= 15; flags.append("unusual length for a song")
    if views:
        score += min(8.0, math.log10(max(views, 1)))
    score -= rank * 0.3   # gentle tie-break toward YouTube's own order
    if flags:
        why.append("re-upload signs: " + ", ".join(flags))
    elif not (topic or vevo or name_match):
        why.append("no official artist/OP channel signal" if kind == "audio" else "channel not confirmed as the original creator")
    return score, why, flags, {"topic": topic, "vevo": vevo, "name_match": name_match, "verified": verified}


def _guess_artist(cands, query, artist_hint):
    if artist_hint:
        return artist_hint
    q = _norm(query)
    # a "- Topic" or verified channel whose name is in the query is the artist
    for c in cands:
        ch = strip_topic(c.get("channel") or c.get("uploader") or "")
        if ch and _norm(ch) in q and (re.search(r"-\s*Topic$", c.get("channel") or "", re.I) or c.get("channel_is_verified")):
            return ch
    for c in cands:
        t = c.get("title") or ""
        # "Song (Artist)" / "Artist: Song" / "Song by Artist"
        for pat in (r"[\(\[]\s*([^\)\]]{2,60})\s*[\)\]]", r"^(.{2,60}?)\s*:\s+\S", r"\sby\s+(.{2,60})$"):
            m = re.search(pat, clean_title(t), re.I)
            if m and _norm(m.group(1)) and _norm(m.group(1)) in q and _norm(m.group(1)) != q \
                    and not re.search(r"official|lyrics|audio|video|hd|remix|live|version|feat", m.group(1), re.I):
                return m.group(1).strip()
    for c in cands:
        t = clean_title(c.get("title") or "")
        if not re.search(r"\s[-–—]\s", t):
            continue
        a, song = split_artist_title(t)
        ch = _norm(strip_topic(c.get("channel") or c.get("uploader") or ""))
        # only trust "Left - Right" as "Artist - Song" when the channel backs up the left side
        if a and _norm(a) in q and _norm(a) != q and ch and (_norm(a) in ch or ch in _norm(a)):
            return a
    # the query itself often starts with the artist: fall back to nothing rather than guessing wrong
    return ""


def rank_candidates(query, kind="audio", artist_hint="", n=10):
    cands = _candidates(query, n)
    artist = _guess_artist(cands, query, artist_hint) if kind == "audio" else (artist_hint or "")
    if kind == "audio" and artist and not any(
            re.search(r"-\s*Topic$", c.get("channel") or "", re.I) or _norm(artist) in _norm(strip_topic(c.get("channel") or ""))
            for c in cands):
        # the artist's own / Topic channel didn't show up: one extra search "<artist> <song> official audio" and merge
        try:
            extra = _candidates("%s official audio" % query if _norm(artist) in _norm(query) else "%s %s official audio" % (artist, query), n)
        except Exception:  # noqa: BLE001
            extra = []
        seen = {c.get("id") for c in cands}
        cands += [c for c in extra if c.get("id") not in seen]
    if kind == "video" and not artist:
        q = _norm(query)
        for c in cands:
            ch = c.get("channel") or c.get("uploader") or ""
            if ch and _norm(ch) in q:
                artist = ch
                break
    out = []
    for i, c in enumerate(cands):
        sc, why, flags, sig = score_candidate(c, query, kind, artist, i)
        out.append((sc, i, c, why, flags, sig))
    out.sort(key=lambda x: (-x[0], x[1]))
    res = []
    for pos, (sc, i, c, why, flags, sig) in enumerate(out):
        official = (sig["topic"] or sig["vevo"] or sig["name_match"]) and not flags
        if official:
            badge = "Official" if kind == "audio" else "Original creator (OP)"
        elif not flags and pos == 0 and _norm(artist) and _norm(artist) in t_norm_c:
            badge = "Likely official"
        else:
            badge = "Re-upload / unofficial" if flags or not sig["verified"] else "Unconfirmed"
        channel = c.get("channel") or c.get("uploader") or ""
        t_norm_c = _norm(c.get("title") or "")
        vid = c.get("id")
        url = c.get("url") or c.get("webpage_url") or ""
        if vid and (not url.startswith("http") or "youtube" not in url):
            url = "https://www.youtube.com/watch?v=" + vid
        res.append({
            "rank": pos + 1, "title": c.get("title"), "channel": channel, "verified": sig["verified"],
            "duration": c.get("duration"), "duration_text": _dur(c.get("duration")), "views": c.get("view_count"),
            "url": url, "score": round(sc, 1), "badge": badge, "official": official,
            "why": "; ".join(w for w in why if w) or ("no official-channel signal" if not official else ""),
        })
    note = ""
    if res and not res[0]["official"] and res[0]["badge"] != "Likely official":
        note = "No clear official artist/OP upload found in the top results; the best available match is shown first."
    elif res and res[0]["badge"] == "Likely official":
        note = "The top result names the artist but isn't on the artist's own or Topic channel, so I couldn't confirm it is the official upload."
    return {"query": query, "kind": kind, "artist_guess": artist, "candidates": res, "note": note}


def _dur(s):
    try:
        s = int(s or 0)
    except (TypeError, ValueError):
        return ""
    if not s:
        return ""
    h, r = divmod(s, 3600)
    m, s = divmod(r, 60)
    return ("%d:%02d:%02d" % (h, m, s)) if h else ("%d:%02d" % (m, s))


def search_media(query, kind="audio", artist=""):
    query = str(query or "").strip()[:300]
    kind = "video" if str(kind or "").lower().startswith("v") else "audio"
    if not query:
        raise ValueError("tell me what to search for")
    if is_url(query):
        url = check_url(query)
        info = _full_info(url)
        ch = info.get("channel") or info.get("uploader") or ""
        sc, why, flags, sig = score_candidate(info, info.get("title") or "", kind, artist, 0)
        official = (sig["topic"] or sig["vevo"] or sig["name_match"] or (sig["verified"] and not flags))
        return {"query": query, "kind": kind, "direct_url": True, "candidates": [{
            "rank": 1, "title": info.get("title"), "channel": ch, "verified": sig["verified"], "duration": info.get("duration"),
            "duration_text": _dur(info.get("duration")), "url": info.get("webpage_url") or url,
            "badge": ("Official" if official else "Direct link (not confirmed official)"), "official": bool(official),
            "why": "; ".join(why) or "direct link from the user"}], "note": "Direct link: this exact upload will be downloaded."}
    r = rank_candidates(query, kind, str(artist or "").strip()[:120])
    r["candidates"] = r["candidates"][:5]
    return r


# ---------------------------------------------------------------- MusicBrainz + Cover Art Archive
def _mb_get(path, params):
    with _mb_lock:
        wait = 1.1 - (time.time() - _mb_last[0])
        if wait > 0:
            time.sleep(wait)
        url = MB_BASE + path + "?" + urllib.parse.urlencode(dict(params, fmt="json"))
        for attempt in range(4):   # MusicBrainz often answers 503 "busy" under its 1 req/s limit: back off and retry
            try:
                req = urllib.request.Request(url, headers={"User-Agent": MB_UA, "Accept": "application/json"})
                with urllib.request.urlopen(req, timeout=8) as r:
                    return json.loads(r.read(4 * 1024 * 1024).decode("utf-8", "replace"))
            except urllib.error.HTTPError as e:
                if e.code not in (429, 500, 502, 503, 504):
                    return None
            except Exception:  # noqa: BLE001
                return None
            finally:
                _mb_last[0] = time.time()
            time.sleep(1.5 * (attempt + 1))
        return None


def _lucene(s):
    return re.sub(r'([+\-&|!(){}\[\]^"~*?:\\/])', r"\\\1", str(s or ""))


def _artist_names(credit):
    out = ""
    for a in credit or []:
        if isinstance(a, dict):
            out += (a.get("name") or (a.get("artist") or {}).get("name") or "") + (a.get("joinphrase") or "")
        elif isinstance(a, str):
            out += a
    return out.strip()


def _release_rank(rel, want_live=False):
    rg = rel.get("release-group") or {}
    prim = (rg.get("primary-type") or "").lower()
    sec = [s.lower() for s in (rg.get("secondary-types") or [])]
    s = 0
    if (rel.get("status") or "").lower() == "official":
        s += 30
    s += {"album": 25, "single": 18, "ep": 15}.get(prim, 0)
    for bad in ("compilation", "live", "dj-mix", "remix", "mixtape/street", "soundtrack", "interview", "demo"):
        if bad in sec:
            s -= 5 if (bad == "live" and want_live) else 25
    if (rel.get("release-group") or {}).get("secondary-types") is None and prim == "other":
        s -= 5
    if (rel.get("country") or "") in ("US", "XW", "GB"):
        s += 2
    return s


def musicbrainz_lookup(title, artist, duration=None, want_live=False):
    title, artist = str(title or "").strip(), str(artist or "").strip()
    if not title:
        return None
    q = 'recording:"%s"' % _lucene(title)
    if artist:
        q += ' AND artist:"%s"' % _lucene(artist)
    data = _mb_get("/recording/", {"query": q, "limit": 8})
    if not data or not data.get("recordings"):
        if artist:   # looser second try
            data = _mb_get("/recording/", {"query": "recording:%s AND artist:%s" % (_lucene(title), _lucene(artist)), "limit": 8})
        if not data or not data.get("recordings"):
            return None
    best = None
    for rec in data["recordings"]:
        sc = float(rec.get("score") or 0)
        if _norm(rec.get("title")) != _norm(title):
            sc -= 25
            if _norm(title) not in _norm(rec.get("title")):
                sc -= 25
        names = _norm(_artist_names(rec.get("artist-credit")))
        if artist and _norm(artist) not in names and not any(p and p in names for p in _norm(artist).split(" and ")):
            sc -= 40
        if duration and rec.get("length"):
            diff = abs(rec["length"] / 1000.0 - float(duration))
            sc += 10 if diff <= 4 else (3 if diff <= 12 else (-15 if diff > 45 else 0))
        rels = rec.get("releases") or []
        if rels:
            sc += max(_release_rank(r, want_live) for r in rels) * 0.3
        if best is None or sc > best[0]:
            best = (sc, rec)
    if not best or best[0] < 60:
        return None
    rec = best[1]
    # full details: releases with media/track positions, genres, artist credits
    det = _mb_get("/recording/" + rec["id"], {"inc": "releases+media+artist-credits+genres+release-groups+tags"}) or rec
    rels = det.get("releases") or rec.get("releases") or []
    chosen, chosen_track = None, None
    for rel in sorted(rels, key=lambda r: -_release_rank(r, want_live)):
        chosen = rel
        for med in rel.get("media") or []:
            for tr in med.get("tracks") or med.get("track") or []:
                chosen_track = tr.get("number") or (str(tr.get("position")) if tr.get("position") else None)
                break
            if chosen_track:
                break
        break
    genres = sorted((det.get("genres") or det.get("tags") or []), key=lambda g: -(g.get("count") or 0))
    rg = (chosen or {}).get("release-group") or {}
    date = (rg.get("first-release-date") or (chosen or {}).get("date") or det.get("first-release-date") or "")
    year = date[:4] if re.match(r"^\d{4}", date or "") else ""
    album = (chosen or {}).get("title") or ""
    prim = (rg.get("primary-type") or "")
    return {
        "title": det.get("title") or rec.get("title"),
        "artist": _artist_names(det.get("artist-credit") or rec.get("artist-credit")),
        "album": album, "album_type": prim, "date": date, "year": year,
        "track": chosen_track, "genre": (genres[0]["name"].title() if genres else ""),
        "release_mbid": (chosen or {}).get("id"), "release_group_mbid": rg.get("id"), "recording_mbid": rec.get("id"),
        "release_status": (chosen or {}).get("status"), "match_score": round(best[0], 1),
    }


def cover_art(release_mbid, release_group_mbid, dest):
    for kind, mbid in (("release", release_mbid), ("release-group", release_group_mbid)):
        if not mbid or not re.match(r"^[0-9a-f-]{36}$", mbid):
            continue
        for size in ("front-500", "front"):
            try:
                req = urllib.request.Request("%s/%s/%s/%s" % (CAA_BASE, kind, mbid, size), headers={"User-Agent": MB_UA})
                with urllib.request.urlopen(req, timeout=12) as r:
                    data = r.read(12 * 1024 * 1024)
                    ctype = r.headers.get("Content-Type", "")
                if len(data) > 1000 and ("image" in ctype or data[:3] == b"\xff\xd8\xff" or data[:8] == b"\x89PNG\r\n\x1a\n"):
                    with open(dest, "wb") as f:
                        f.write(data)
                    return True
            except Exception:  # noqa: BLE001  (404 = no art)
                continue
    return False


def square_cover(src, dest):
    """Center-crop to a square JPEG so album art looks right in Jellyfin."""
    rc, _, _ = _run([FFMPEG, "-y", "-loglevel", "error", "-i", src, "-vf",
                     "crop='min(iw,ih)':'min(iw,ih)',scale=800:800:force_original_aspect_ratio=decrease", "-q:v", "2", dest], timeout=60)
    return rc == 0 and os.path.exists(dest) and os.path.getsize(dest) > 500


def _find_thumb(folder):
    for f in sorted(os.listdir(folder)):
        if f.lower().endswith((".jpg", ".jpeg", ".png", ".webp")) and not f.startswith("cover"):
            return os.path.join(folder, f)
    return None


# ---------------------------------------------------------------- tagging
def tag_audio(path, meta, cover_path):
    from mutagen.id3 import ID3, TIT2, TPE1, TPE2, TALB, TDRC, TRCK, TCON, COMM, APIC, ID3NoHeaderError
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        tags = ID3()
    tags.delall("APIC")

    def put(frame, key, val):
        if val not in (None, ""):
            tags.delall(key)
            tags.add(frame(encoding=3, text=str(val)))
    put(TIT2, "TIT2", meta.get("title"))
    put(TPE1, "TPE1", meta.get("artist"))
    put(TPE2, "TPE2", meta.get("album_artist") or meta.get("artist"))
    put(TALB, "TALB", meta.get("album"))
    put(TDRC, "TDRC", meta.get("date") or meta.get("year"))
    put(TRCK, "TRCK", meta.get("track"))
    put(TCON, "TCON", meta.get("genre"))
    if not meta.get("genre"):
        tags.delall("TCON")   # drop YouTube's category (e.g. "People & Blogs") that yt-dlp embedded as genre
    if meta.get("source_url"):
        tags.delall("COMM")
        tags.add(COMM(encoding=3, lang="eng", desc="", text="Source: " + meta["source_url"]))
    art = False
    if cover_path and os.path.exists(cover_path):
        with open(cover_path, "rb") as f:
            data = f.read()
        mime = "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
        tags.add(APIC(encoding=3, mime=mime, type=3, desc="Cover", data=data))
        art = True
    tags.save(path, v2_version=3)
    return art


def tag_video(path, meta, cover_path):
    from mutagen.mp4 import MP4, MP4Cover
    m = MP4(path)
    if meta.get("title"):
        m["\xa9nam"] = [meta["title"]]
    if meta.get("artist"):
        m["\xa9ART"] = [meta["artist"]]
    if meta.get("year"):
        m["\xa9day"] = [str(meta.get("date") or meta["year"])]
    if meta.get("description"):
        m["\xa9des"] = [meta["description"][:4000]]
        m["desc"] = [meta["description"][:4000]]
    if meta.get("source_url"):
        m["\xa9cmt"] = ["Source: " + meta["source_url"]]
    art = False
    if cover_path and os.path.exists(cover_path):
        with open(cover_path, "rb") as f:
            data = f.read()
        fmt = MP4Cover.FORMAT_PNG if data[:8] == b"\x89PNG\r\n\x1a\n" else MP4Cover.FORMAT_JPEG
        m["covr"] = [MP4Cover(data, imageformat=fmt)]
        art = True
    m.save()
    return art


def read_tags(path):
    """Verify helper: returns tags + cover info."""
    import mutagen
    f = mutagen.File(path)
    out = {"tags": {}, "cover": None}
    if f is None:
        return out
    t = f.tags
    if path.lower().endswith(".mp3") and t is not None:
        for k, name in (("TIT2", "title"), ("TPE1", "artist"), ("TALB", "album"), ("TDRC", "date"), ("TRCK", "track"), ("TCON", "genre")):
            if k in t:
                out["tags"][name] = str(t[k])
        apics = t.getall("APIC") if hasattr(t, "getall") else []
        if apics:
            out["cover"] = {"bytes": len(apics[0].data), "mime": apics[0].mime}
        if "COMM" in str(list(t.keys())):
            out["tags"]["comment"] = str(t.getall("COMM")[0])
    elif t is not None:
        for k, name in (("\xa9nam", "title"), ("\xa9ART", "artist"), ("\xa9day", "date"), ("\xa9alb", "album")):
            if k in t:
                out["tags"][name] = str(t[k][0])
        if "covr" in t:
            out["cover"] = {"bytes": len(t["covr"][0])}
    if getattr(f, "info", None) is not None:
        out["duration"] = round(getattr(f.info, "length", 0), 1)
    return out


# ---------------------------------------------------------------- jobs
def _job_row(r):
    d = dict(r)
    try:
        d["metadata"] = json.loads(d.pop("metadata_json") or "null")
    except ValueError:
        d["metadata"] = None
    if d.get("file_path"):
        d["saved_to"] = d["file_path"].replace("/mnt/usbdata/", "")
    return d


def get_job(jid):
    with _db() as c:
        r = c.execute("SELECT * FROM downloads WHERE id=?", (int(jid),)).fetchone()
    return _job_row(r) if r else None


def list_jobs(limit=20):
    with _db() as c:
        rows = c.execute("SELECT * FROM downloads ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    jobs = [_job_row(r) for r in rows]
    active = [j for j in jobs if j["status"] in ("queued", "searching", "downloading", "tagging")]
    return {"jobs": jobs, "active": len(active), "count": len(jobs),
            "tools": {"yt_dlp": os.path.exists(YTDLP) or bool(shutil.which("yt-dlp"))}}


def _update(jid, **kw):
    if not kw:
        return
    cols = ", ".join("%s=?" % k for k in kw)
    with _db() as c:
        c.execute("UPDATE downloads SET %s WHERE id=?" % cols, list(kw.values()) + [jid])


def download_media(target, kind="audio", artist="", album="", year=""):
    target = str(target or "").strip()[:2000]
    kind = "video" if str(kind or "").lower().startswith("v") else "audio"
    if not target:
        raise ValueError("tell me a song/video name or a link to download")
    if is_url(target):
        target = check_url(target)
    root = MUSIC_DIR if kind == "audio" else VIDEO_DIR
    if not os.path.isdir(os.path.dirname(root.rstrip("/"))):
        raise RuntimeError("the USB media drive isn't mounted (%s)" % root)
    if shutil.disk_usage(os.path.dirname(root.rstrip("/"))).free < MIN_FREE:
        raise RuntimeError("not enough free space on the USB drive")
    with _db() as c:
        cur = c.execute("INSERT INTO downloads(query_or_url, kind, artist_hint, album_hint, year_hint, status) VALUES(?,?,?,?,?, 'queued')",
                        (target, kind, str(artist or "")[:120] or None, str(album or "")[:200] or None, str(year or "")[:10] or None))
        jid = cur.lastrowid
    _wake.set()
    # give the worker a moment to search so chat can report the chosen source when it's quick
    deadline = time.time() + (14 if not is_url(target) else 10)
    while time.time() < deadline:
        j = get_job(jid)
        if j["status"] not in ("queued", "searching") or j.get("chosen_title"):
            break
        time.sleep(0.4)
    j = get_job(jid)
    j["message"] = _job_message(j)
    return j


def _job_message(j):
    st = j["status"]
    if st == "error":
        return "Download #%d failed: %s" % (j["id"], j.get("error") or "unknown error")
    if j.get("chosen_title"):
        return "Download #%d queued: \"%s\" from %s (%s). It runs in the background; ask for download status to check." % (
            j["id"], j["chosen_title"], j.get("chosen_channel") or "?", j.get("source_badge") or "")
    return "Download #%d is queued and searching for the best official source." % j["id"]


def download_status(job_id=None):
    if job_id not in (None, "", 0, "0"):
        try:
            jid = int(re.sub(r"\D", "", str(job_id)) or 0)
        except ValueError:
            jid = 0
        j = get_job(jid) if jid else None
        if not j:
            raise ValueError("no download job #%s" % job_id)
        return {"jobs": [j], "active": 1 if j["status"] in ("queued", "searching", "downloading", "tagging") else 0}
    return list_jobs(8)


def _worker():
    while True:
        try:
            with _db() as c:
                r = c.execute("SELECT id FROM downloads WHERE status='queued' ORDER BY id LIMIT 1").fetchone()
            if not r:
                _wake.wait(5)
                _wake.clear()
                continue
            jid = r["id"]
            try:
                _process(jid)
            except Exception as e:  # noqa: BLE001
                _update(jid, status="error", error=str(e)[:400] or type(e).__name__, finished_at=time.strftime("%Y-%m-%d %H:%M:%S"))
        except Exception:  # noqa: BLE001
            time.sleep(5)


def _download_to(jid, url, kind, folder):
    if kind == "audio":
        args = _ytdlp_base() + ["-f", "bestaudio/best", "-x", "--audio-format", "mp3", "--audio-quality", "0",
                                "--embed-metadata", "--write-thumbnail", "--convert-thumbnails", "jpg", "--write-info-json"]
    else:
        args = _ytdlp_base() + ["-f", "bv*[vcodec^=avc1][height<=1080]+ba[acodec^=mp4a]/b[ext=mp4][vcodec^=avc1][height<=1080]/"
                                "bv*[height<=1080][vcodec^=avc1]+ba/bv*[height<=1080]+ba/b[height<=1080]/b",
                                "--merge-output-format", "mp4", "--remux-video", "mp4",
                                "--embed-metadata", "--write-thumbnail", "--convert-thumbnails", "jpg", "--write-info-json",
                                "--write-subs", "--embed-subs", "--sub-langs", "en.*,en"]
    args += ["--newline", "--progress", "--max-filesize", "6G", "-o", os.path.join(folder, "media.%(ext)s"), url]
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True)
    with _procs_lock:
        _procs[jid] = p
    tail, last = [], 0
    try:
        for line in p.stdout:
            line = line.rstrip()
            tail.append(line)
            tail = tail[-15:]
            m = re.search(r"\[download\]\s+([\d.]+)%", line)
            if m and time.time() - last > 1:
                last = time.time()
                _update(jid, progress_pct=round(min(float(m.group(1)), 100) * 0.9, 1))
        rc = p.wait(timeout=3600)
    finally:
        with _procs_lock:
            _procs.pop(jid, None)
    if rc != 0:
        errs = [l for l in tail if "ERROR" in l] or tail[-2:]
        raise RuntimeError("download failed: " + " | ".join(errs)[:300])


def _process(jid):
    job = get_job(jid)
    kind, target = job["kind"], job["query_or_url"]
    artist_hint, album_hint, year_hint = job.get("artist_hint") or "", job.get("album_hint") or "", job.get("year_hint") or ""
    _update(jid, status="searching", progress_pct=0)
    note = ""
    if is_url(target):
        url = check_url(target)
        info = _full_info(url)
        ch = info.get("channel") or info.get("uploader") or ""
        _, why, flags, sig = score_candidate(info, info.get("title") or "", kind, artist_hint, 0)
        official = sig["topic"] or sig["vevo"] or sig["name_match"] or (sig["verified"] and not flags)
        badge = "Direct link · " + ("official source" if official else "not confirmed official")
        why_txt = "; ".join(why)
        url = info.get("webpage_url") or url
    else:
        ranked = rank_candidates(target, kind, artist_hint)
        if not ranked["candidates"]:
            raise RuntimeError("no results found for %r" % target)
        best = ranked["candidates"][0]
        url, ch, badge, why_txt = best["url"], best["channel"], best["badge"], best["why"]
        note = ranked["note"]
        artist_hint = artist_hint or ranked.get("artist_guess") or ""
        info = _full_info(url)
        ch = info.get("channel") or info.get("uploader") or ch
    _update(jid, chosen_title=info.get("title"), chosen_channel=ch, source_badge=badge, source_url=url, status="downloading")
    os.makedirs(WORK_DIR, exist_ok=True)
    tmp = tempfile.mkdtemp(prefix="job%d-" % jid, dir=WORK_DIR)
    try:
        _download_to(jid, url, kind, tmp)
        _update(jid, status="tagging", progress_pct=92)
        ij = os.path.join(tmp, "media.info.json")
        if os.path.exists(ij):
            try:
                with open(ij) as f:
                    info = dict(info, **json.load(f))
            except (OSError, ValueError):
                pass
        media = [os.path.join(tmp, f) for f in os.listdir(tmp)
                 if f.startswith("media.") and not f.endswith((".json", ".jpg", ".png", ".webp", ".part", ".ytdl", ".vtt", ".srt"))]
        if not media:
            raise RuntimeError("download finished but no media file was produced")
        src = media[0]
        if kind == "audio":
            meta, final = _finish_audio(src, tmp, info, ch, artist_hint, album_hint, year_hint, url)
        else:
            meta, final = _finish_video(src, tmp, info, ch, url)
        meta["source_badge"] = badge
        meta["source_why"] = why_txt
        if note:
            meta["note"] = note
        _update(jid, status="done", progress_pct=100, file_path=final, metadata_json=json.dumps(meta, ensure_ascii=False),
                finished_at=time.strftime("%Y-%m-%d %H:%M:%S"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def guess_title_artist(raw_title, channel, artist_hint=""):
    """Best-effort (title, artist) from a plain upload title such as
    'Artist - Song (Official Audio)', 'Artist: Song', 'Song (Artist) - Background Music', 'Song – Artist (No Copyright Music)'."""
    t = clean_title(raw_title)
    t = re.sub(r"\s*[\(\[]\s*(no copyright( music)?|background music|royalty[- ]free( music)?|copyright[- ]free( music)?)\s*[\)\]]", "", t, flags=re.I)
    t = re.sub(r"\s*[-–—|:]\s*(background music|no copyright music|royalty[- ]free music)\s*$", "", t, flags=re.I).strip()
    ch = strip_topic(re.sub(r"VEVO$", "", channel or "", flags=re.I)).strip()
    hint = (artist_hint or "").strip()
    parts = [p.strip() for p in re.split(r"\s+[-–—]\s+|\s*[-–—]\s+", t) if p.strip()]
    if len(parts) >= 2:
        left, right = parts[0], " - ".join(parts[1:])
        ln, rn, hn, cn = _norm(left), _norm(right), _norm(hint), _norm(ch)
        # artist on the right: "Song - Artist", especially when the right side names the hinted artist / channel
        right_is_artist = (hn and hn in rn and hn not in ln) or (cn and (rn == cn or rn in cn or cn in rn) and not (ln == cn))
        if right_is_artist and len(parts) == 2:
            artist, title = right, left
        else:
            artist, title = left, right
        # "Song (Artist)" on the left
        m = re.match(r"^(.*?)\s*[\(\[]\s*([^\)\]]+)\s*[\)\]]$", title)
        if m and artist and _norm(m.group(2)) and (_norm(m.group(2)) in _norm(artist)):
            title = m.group(1).strip()
        if hint and hn not in _norm(artist) and hn in _norm(t):
            artist = hint
        return clean_title(title), artist.strip()
    m = re.match(r"^(.{1,60}?)\s*:\s+(.+)$", t)   # "Artist: Song"
    if m:
        return clean_title(m.group(2)), m.group(1).strip()
    m = re.match(r"^(.+?)\s+by\s+(.{1,60})$", t, re.I)   # "Song by Artist"
    if m:
        return clean_title(m.group(1)), m.group(2).strip()
    m = re.match(r"^(.*?)\s*[\(\[]\s*([^\)\]]+)\s*[\)\]]$", t)   # "Song (Artist)"
    if m and m.group(1).strip() and not re.search(r"official|lyrics|audio|video|hd|remix|live|version|feat\.?|prod", m.group(2), re.I):
        if hint and _norm(hint) in _norm(m.group(2)):
            return clean_title(m.group(1)), hint
        if not hint and _norm(m.group(2)) != _norm(ch):
            return clean_title(m.group(1)), m.group(2).strip()
    artist = hint or ch
    if m and ch and _norm(m.group(2)) == _norm(ch):
        return clean_title(m.group(1)), ch
    return clean_title(t), artist


YT_CATEGORIES = {"Film & Animation", "Autos & Vehicles", "Music", "Pets & Animals", "Sports", "Travel & Events", "Gaming",
                 "People & Blogs", "Comedy", "Entertainment", "News & Politics", "Howto & Style", "Education",
                 "Science & Technology", "Nonprofits & Activism"}


def _yt_date(info):
    d = info.get("release_date") or info.get("upload_date") or ""
    if re.match(r"^\d{8}$", d):
        return "%s-%s-%s" % (d[:4], d[4:6], d[6:])
    return ""


def _unique(folder, name, ext):
    os.makedirs(folder, exist_ok=True)
    base = os.path.join(folder, name + ext)
    if not os.path.exists(base):
        return base
    for i in range(2, 100):
        p = os.path.join(folder, "%s (%d)%s" % (name, i, ext))
        if not os.path.exists(p):
            return p
    return os.path.join(folder, "%s %s%s" % (name, time.strftime("%H%M%S"), ext))


def _finish_audio(src, tmp, info, channel, artist_hint, album_hint, year_hint, url):
    if not src.endswith(".mp3"):
        out = os.path.join(tmp, "media.conv.mp3")
        _run([FFMPEG, "-y", "-loglevel", "error", "-i", src, "-vn", "-codec:a", "libmp3lame", "-q:a", "0", out], timeout=900)
        src = out
    raw_title = info.get("title") or "Untitled"
    if info.get("track"):
        # YouTube Music metadata (Topic channels, Art Tracks): already clean
        title = clean_title(info["track"])
        artist = strip_topic(info.get("artist") or info.get("creator") or "") or artist_hint or strip_topic(channel)
    else:
        title, artist = guess_title_artist(raw_title, channel, artist_hint)
    artist = strip_topic(artist or "")
    album = info.get("album") or ""
    date = _yt_date(info) if info.get("release_date") else ""
    year = date[:4] or (str(info.get("release_year")) if info.get("release_year") else "")
    track = str(info.get("track_number") or "") or ""
    gl = info.get("genres") if isinstance(info.get("genres"), list) else ([info["genre"]] if info.get("genre") else [])
    genre = ", ".join(g for g in gl if g and g not in YT_CATEGORIES)
    yt_meta = bool(album or year)
    meta = {"title": title, "artist": artist, "album": album, "year": year, "date": date, "track": track, "genre": genre,
            "album_artist": strip_topic(info.get("album_artist") or "") or artist, "source_url": url}
    sources = ["YouTube" if "youtu" in url else "Source site"]
    # MusicBrainz: first-class step on every audio download
    mb = None
    try:
        mb = musicbrainz_lookup(title, artist.split(",")[0].split(" feat")[0].strip() if artist else artist_hint,
                                info.get("duration"), want_live=bool(re.search(r"\blive\b", info.get("title") or "", re.I)))
    except Exception:  # noqa: BLE001
        mb = None
    if mb:
        sources = ["MusicBrainz"]
        meta["title"] = mb.get("title") or meta["title"]
        if mb.get("artist"):
            meta["artist"] = mb["artist"]
            meta["album_artist"] = mb["artist"]
        if mb.get("album"):
            meta["album"] = mb["album"]
        if mb.get("year"):
            meta["year"], meta["date"] = mb["year"], mb.get("date") or mb["year"]
        if mb.get("track"):
            meta["track"] = mb["track"]
        if mb.get("genre"):
            meta["genre"] = mb["genre"]
        meta["musicbrainz"] = {k: mb.get(k) for k in ("recording_mbid", "release_mbid", "release_group_mbid", "album_type", "release_status", "match_score")}
    if album_hint:
        meta["album"] = album_hint
    if year_hint and re.match(r"^\d{4}", str(year_hint)):
        meta["year"] = str(year_hint)[:4]
        meta["date"] = meta["year"]
    if not meta.get("album"):
        meta["album"] = meta["title"]   # single with no album info: name the album after the track
    if not meta.get("year"):
        meta["year"] = _yt_date(info)[:4]
        meta["date"] = meta["date"] or _yt_date(info)
    # cover art: Cover Art Archive first, then square-cropped thumbnail
    cover = None
    caa = os.path.join(tmp, "cover_caa.img")
    if mb and cover_art(mb.get("release_mbid"), mb.get("release_group_mbid"), caa):
        sq = os.path.join(tmp, "cover_sq.jpg")
        cover = sq if square_cover(caa, sq) else caa
        sources.append("Cover Art Archive")
    if not cover:
        th = _find_thumb(tmp)
        if th:
            sq = os.path.join(tmp, "cover_sq.jpg")
            if square_cover(th, sq):
                cover = sq
                sources.append("square YouTube thumbnail" if "youtu" in url else "square thumbnail")
    art = tag_audio(src, meta, cover)
    meta["cover_art"] = bool(art)
    meta["metadata_source"] = " + ".join(sources) if mb else (sources[0] + (" + square thumbnail" if art else ""))
    album_dir = meta["album"] if meta.get("album") and _norm(meta["album"]) != _norm(meta["title"]) else "Singles"
    if mb and (mb.get("album_type") or "").lower() == "single" and _norm(meta["album"]) == _norm(meta["title"]):
        album_dir = "Singles"
    folder = os.path.join(MUSIC_DIR, safe_part(meta["artist"].split(" feat")[0], "Unknown Artist"), safe_part(album_dir, "Singles"))
    final = _unique(folder, safe_part(meta["title"], "Untitled"), ".mp3")
    shutil.move(src, final)
    os.chmod(final, 0o644)
    meta["file"] = final
    return meta, final


def _finish_video(src, tmp, info, channel, url):
    if not src.endswith(".mp4"):
        out = os.path.join(tmp, "media.conv.mp4")
        _run([FFMPEG, "-y", "-loglevel", "error", "-i", src, "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
              "-c:a", "aac", "-movflags", "+faststart", out], timeout=7200)
        src = out
    else:
        # make sure codecs are H.264/AAC; transcode only if needed
        rc, outp, _ = _run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name", "-of", "csv=p=0", src], timeout=60)
        streams = [l.split(",") for l in outp.strip().splitlines() if "," in l] if rc == 0 else []
        v = [x[0] for x in streams if x[1] == "video"]
        a = [x[0] for x in streams if x[1] == "audio"]
        if (v and v[0] != "h264") or (a and a[0] != "aac"):
            out = os.path.join(tmp, "media.conv.mp4")
            _run([FFMPEG, "-y", "-loglevel", "error", "-i", src, "-c:v", "libx264" if (v and v[0] != "h264") else "copy",
                  "-preset", "veryfast", "-crf", "22", "-c:a", "aac" if (a and a[0] != "aac") else "copy",
                  "-movflags", "+faststart", out], timeout=7200)
            if os.path.exists(out):
                src = out
    date = _yt_date(info)
    title = info.get("title") or "Untitled"
    meta = {"title": title, "artist": info.get("channel") or info.get("uploader") or channel, "year": date[:4], "date": date,
            "description": info.get("description") or "", "source_url": url}
    th = _find_thumb(tmp)
    if th and not th.endswith(".jpg"):
        jpg = os.path.join(tmp, "cover_thumb.jpg")
        _run([FFMPEG, "-y", "-loglevel", "error", "-i", th, jpg], timeout=60)
        th = jpg if os.path.exists(jpg) else None
    try:
        art = tag_video(src, meta, th)
    except Exception:  # noqa: BLE001
        art = False
    meta["cover_art"] = bool(art)
    meta["metadata_source"] = "YouTube" if "youtu" in url else "Source site"
    final = _unique(os.path.join(VIDEO_DIR, safe_part(meta["artist"], "Videos")), safe_part(title, "video"), ".mp4")
    shutil.move(src, final)
    os.chmod(final, 0o644)
    meta["file"] = final
    return meta, final


# ---------------------------------------------------------------- text for the chat model
def _meta_line(m):
    if not m:
        return ""
    bits = [x for x in [("Title: " + m["title"]) if m.get("title") else "", ("Artist: " + m["artist"]) if m.get("artist") else "",
                        ("Album: " + m["album"]) if m.get("album") else "", ("Year: " + str(m["year"])) if m.get("year") else "",
                        ("Track: " + str(m["track"])) if m.get("track") else "", ("Genre: " + m["genre"]) if m.get("genre") else "",
                        "cover art embedded" if m.get("cover_art") else "no cover art",
                        ("metadata from " + m["metadata_source"]) if m.get("metadata_source") else ""] if x]
    return "; ".join(bits)


def job_text(j):
    s = "#%d [%s] %s" % (j["id"], j["kind"], j["query_or_url"])
    if j["status"] in ("downloading", "tagging"):
        s += " - %s %d%%" % (j["status"], int(j.get("progress_pct") or 0))
    else:
        s += " - " + j["status"]
    if j.get("chosen_title"):
        s += '\n  source: "%s" by %s (%s) %s' % (j["chosen_title"], j.get("chosen_channel") or "?", j.get("source_badge") or "", j.get("source_url") or "")
    m = j.get("metadata")
    if m:
        if m.get("source_why"):
            s += "\n  why: " + m["source_why"]
        if m.get("note"):
            s += "\n  note: " + m["note"]
        s += "\n  tags: " + _meta_line(m)
    if j.get("file_path"):
        s += "\n  saved: " + j["file_path"]
    if j.get("error"):
        s += "\n  error: " + j["error"]
    return s


def search_text(d):
    lines = []
    for c in d["candidates"]:
        lines.append("%d. \"%s\" - %s%s [%s] %s\n   %s | %s" % (c["rank"], c["title"], c["channel"], " (verified)" if c.get("verified") else "",
                                                          c.get("duration_text") or "?", c["badge"], c.get("why") or "", c["url"]))
    if d.get("note"):
        lines.append("Note: " + d["note"])
    return "\n".join(lines) or "no results"
