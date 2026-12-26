"""Gracie On-Demand Voice Engine (Piper TTS, v2.8.0).

Runs Piper on-demand via subprocess (0 MB idle RAM) with EN + ES_MX voices on USB,
markdown/emoji sanitization, Spanish auto-routing when pissed(3/3), and bounded /tmp cache.
"""
import hashlib
import os
import re
import subprocess
import threading

PIPER_BIN = os.path.expanduser(os.environ.get("GRACIE_PIPER_BIN", "~/homelab/piper-venv/bin/piper"))
VOICE_DIR = os.environ.get("GRACIE_VOICE_DIR", "/mnt/usbdata/piper-voices")
CACHE_DIR = os.environ.get("GRACIE_TTS_CACHE", "/tmp/gracie-tts")
MAX_CACHE_FILES = 20
MAX_CHARS = 900

VOICES = {
    "en": os.path.join(VOICE_DIR, "en_US-kristin-medium.onnx"),
    "es": os.path.join(VOICE_DIR, "es_MX-claude-high.onnx"),
}

_TTS_LOCK = threading.Lock()
_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)")
_URL_RE = re.compile(r"https?://\S+")
_MOOD_TAG_RE = re.compile(r"\[(?:mood|feel|state):[^\]]+\]", re.I)
_EMOJI_RE = re.compile(r"[\U00010000-\U0010ffff\u2600-\u27bf\ufe0f]+")
_ES_WORDS_RE = re.compile(
    r"\b(estoy|estás|estas|eres|mira|hablando|contigo|porque|quiero|harta|basta|escucha|dime|tienes|puedo|nada|siempre|nunca|qué|cómo|por qué|así|aquí)\b",
    re.I,
)


def clean_for_speech(text):
    """Strip markdown, code blocks, URLs, mood tags, and emojis for natural spoken TTS."""
    t = text or ""
    t = _MOOD_TAG_RE.sub("", t)
    t = _CODE_BLOCK_RE.sub(" code snippet omitted. ", t)
    t = _MD_LINK_RE.sub(r"\1", t)
    t = _URL_RE.sub("", t)
    t = t.replace("**", "").replace("__", "").replace("`", "")
    t = re.sub(r"(?m)^\s*#{1,6}\s+", "", t)
    t = re.sub(r"(?m)^\s*[-*•]\s+", "", t)
    t = re.sub(r"\*([^*\n]+)\*", r"\1", t)
    t = _EMOJI_RE.sub("", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > MAX_CHARS:
        cut = t[:MAX_CHARS]
        last_p = max(cut.rfind("."), cut.rfind("!"), cut.rfind("?"))
        t = cut[:last_p + 1] if last_p > MAX_CHARS // 2 else cut
    return t


def choose_voice_lang(text, mood=None, level=1):
    """Auto-select Latin-American Spanish when furious (pissed 3/3) or Spanish text dominates."""
    if mood == "pissed" and int(level or 1) >= 3:
        return "es"
    t = text or ""
    if ("¡" in t or "¿" in t) and len(_ES_WORDS_RE.findall(t)) >= 2:
        return "es"
    if len(_ES_WORDS_RE.findall(t)) >= 4:
        return "es"
    return "en"


def tts_available():
    return os.path.isfile(PIPER_BIN) and os.access(PIPER_BIN, os.X_OK) and os.path.isfile(VOICES["en"])


def _prune_cache():
    try:
        files = [
            os.path.join(CACHE_DIR, fn)
            for fn in os.listdir(CACHE_DIR)
            if fn.endswith(".wav")
        ]
        if len(files) <= MAX_CACHE_FILES:
            return
        files.sort(key=lambda p: os.path.getmtime(p))
        for old in files[:len(files) - MAX_CACHE_FILES]:
            try:
                os.remove(old)
            except OSError:
                pass
    except OSError:
        pass


def synthesize(text, mood=None, level=1):
    """Synthesize text to a cached WAV file in /tmp/gracie-tts and return metadata."""
    clean = clean_for_speech(text)
    if not clean:
        raise ValueError("nothing speakable in message")
    lang = choose_voice_lang(clean, mood=mood, level=level)
    model_path = VOICES.get(lang)
    if not model_path or not os.path.isfile(model_path):
        lang = "en"
        model_path = VOICES["en"]
    if not os.path.isfile(PIPER_BIN) or not os.path.isfile(model_path):
        raise RuntimeError("Piper TTS voice model is not installed")
    os.makedirs(CACHE_DIR, exist_ok=True)
    clip_id = hashlib.sha256(f"{lang}:{clean}".encode("utf-8")).hexdigest()[:16]
    wav_path = os.path.join(CACHE_DIR, clip_id + ".wav")
    if os.path.isfile(wav_path) and os.path.getsize(wav_path) > 44:
        os.utime(wav_path, None)
        return {"id": clip_id, "url": f"/api/tts/{clip_id}.wav", "lang": lang, "cached": True}
    tmp_path = wav_path + ".tmp"
    with _TTS_LOCK:
        if os.path.isfile(wav_path) and os.path.getsize(wav_path) > 44:
            return {"id": clip_id, "url": f"/api/tts/{clip_id}.wav", "lang": lang, "cached": True}
        p = subprocess.run(
            [PIPER_BIN, "-m", model_path, "-f", tmp_path],
            input=clean.encode("utf-8"),
            capture_output=True,
            timeout=35,
        )
        if p.returncode != 0 or not os.path.isfile(tmp_path) or os.path.getsize(tmp_path) <= 44:
            if os.path.exists(tmp_path):
                try:
                    os.remove(tmp_path)
                except OSError:
                    pass
            raise RuntimeError("Piper synthesis failed: " + (p.stderr.decode("utf-8", "ignore")[:160]))
        os.replace(tmp_path, wav_path)
        _prune_cache()
    return {"id": clip_id, "url": f"/api/tts/{clip_id}.wav", "lang": lang, "cached": False}


def wav_path_for(clip_id):
    if not re.fullmatch(r"[0-9a-f]{16}", clip_id or ""):
        return None
    p = os.path.join(CACHE_DIR, clip_id + ".wav")
    return p if os.path.isfile(p) else None
