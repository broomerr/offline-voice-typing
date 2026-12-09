# -*- coding: utf-8 -*-
"""
Ukrainian Voice Typing for Windows - live dictation in uk / ru / en / de.

Double-tap Ctrl (or Num Lock / Scroll Lock / Pause) toggles dictation ON/OFF.
While ON the script listens continuously, cuts speech into phrases at natural
pauses, transcribes each one and pastes it into whatever field has focus - so
text appears while you keep talking. A small always-on-top badge shows state.

https://github.com/alex80674097219/ukrainian-voice-typing
"""

import base64
import ctypes
import faulthandler
import hashlib
import io
import json
import os
import queue
import re
import shutil
import sys
import threading
import time
import uuid
import wave
import traceback
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import numpy as np
import requests
import sounddevice as sd
import keyboard
import pyperclip
import tkinter as tk

import glossary

BASE_DIR = Path(__file__).resolve().parent
LOG_FILE = BASE_DIR / "dictate.log"
KEY_FILE = BASE_DIR / "api_key.txt"
SETTINGS_FILE = BASE_DIR / "settings.txt"
LAST_WAV = BASE_DIR / "last_phrase.wav"
REPL_FILE = BASE_DIR / "replacements.txt"
GLOSSARY_FILE = BASE_DIR / "glossary.tsv"

_settings = {}
if SETTINGS_FILE.exists():
    for _raw in SETTINGS_FILE.read_text(encoding="utf-8").splitlines():
        _line = _raw.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _v = _line.split("=", 1)
            _settings[_k.strip().upper()] = _v.strip()


def cfg(name, default):
    return _settings.get(name, os.environ.get("GD_" + name, default))


# ENGINE: "local" = Parakeet on this PC, no network (primary since 13.09.2026),
#         "stt"   = dedicated cloud speech-to-text via OpenRouter (reserve),
#         "chat"  = Gemini via chat completions (old fallback).
ENGINE = cfg("ENGINE", "local").lower()
STT_MODEL = cfg("STT_MODEL", "openai/whisper-large-v3-turbo")
CHAT_MODEL = cfg("CHAT_MODEL", "google/gemini-2.5-flash")
# Локальна модель. Заміряно 13.09.2026 на 40 архівних фразах, i9-12900F:
#   8 потоків: медіана 0.16 с, p95 0.34 с, найгірша (11 с мови) 0.48 с,
#   RAM +730 МБ. 14 потоків ПОВІЛЬНІШЕ (0.34 с) - E-ядра гальмують.
LOCAL_MODEL = cfg("LOCAL_MODEL", "nemo-parakeet-tdt-0.6b-v3")
LOCAL_QUANT = cfg("LOCAL_QUANT", "int8")
LOCAL_THREADS = int(cfg("LOCAL_THREADS", "8"))
# Якщо локальна модель впала або ще вантажиться - фраза йде у хмару.
LOCAL_FALLBACK = cfg("LOCAL_FALLBACK", "1").strip().lower() not in ("0", "no", "")
MODELS_DIR = BASE_DIR / "models"
# Empty LANGUAGE = auto-detect per phrase. The allowed set is now the tray
# selection (state/languages.json, default LANGUAGES; see languages.py). If
# the cloud model reports a language outside it, the phrase is transcribed
# again as FALLBACK_LANG. ALLOWED_LANGS below is no longer used (kept so old
# settings files still load).
LANGUAGE = cfg("LANGUAGE", "").strip()
ALLOWED_LANGS = {x.strip().lower()
                 for x in cfg("ALLOWED_LANGS", "uk,ru,en,de").split(",")
                 if x.strip()}
FALLBACK_LANG = cfg("FALLBACK_LANG", "uk").strip()
LANG_MAP = {
    "ukrainian": "uk", "russian": "ru", "english": "en", "german": "de",
    "belarusian": "be", "polish": "pl", "bulgarian": "bg",
    "serbian": "sr", "macedonian": "mk", "czech": "cs", "slovak": "sk",
    "croatian": "hr", "dutch": "nl", "kazakh": "kk", "romanian": "ro",
}
HOTKEY = cfg("HOTKEY", "num lock, scroll lock, pause")
# Keys listed here are swallowed so the focused app never sees them.
SUPPRESS = cfg("SUPPRESS", "num lock, scroll lock")
# Double-tap of this modifier toggles dictation. Empty = disabled.
DOUBLE_TAP = cfg("DOUBLE_TAP", "ctrl").strip().lower()
TAP_GAP = float(cfg("TAP_GAP", "0.45"))
TAP_MAX_HOLD = float(cfg("TAP_MAX_HOLD", "0.40"))
CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
STT_URL = "https://openrouter.ai/api/v1/audio/transcriptions"
# Provider preference. The 12-22 s outliers in the log came from routing to a
# cold provider; Groq serves whisper fastest, DeepInfra stays as fallback.
PROVIDER_ORDER = [p.strip() for p in cfg("PROVIDER_ORDER", "Groq,DeepInfra")
                  .split(",") if p.strip()]
# If a request has not answered within this many seconds, fire a duplicate in
# parallel and use whichever comes back first. Kills the long tail.
HEDGE_AFTER = float(cfg("HEDGE_AFTER", "2.5"))
LANG_HOTKEY = cfg("LANG_HOTKEY", "ctrl+alt+l")
LANG_CYCLE = [x.strip() for x in
              cfg("LANG_CYCLE", ",uk,ru,de,en").split(",")]

SAMPLE_RATE = 16000
CHANNELS = 1
BLOCK = 512
BLOCK_SEC = BLOCK / float(SAMPLE_RATE)

SILENCE_TAIL = float(cfg("SILENCE_TAIL", "0.45"))
# Пауза на подумати - не кінець речення. Фраза йде на розпізнавання
# одразу після SILENCE_TAIL, але крапку ставимо лише якщо мовчання
# протривало довше за JOIN_WINDOW. Розпізнавання встигає за цей час,
# тому затримка не зростає.
JOIN_WINDOW = float(cfg("JOIN_WINDOW", "1.1"))
# Автовимкнення після тиші: щоб увімкнений мікрофон не ловив чужу
# розмову і не вставляв її у відкритий чат. 0 = вимкнути.
IDLE_OFF = float(cfg("IDLE_OFF", "120"))
IDLE_WARN = float(cfg("IDLE_WARN", "10"))
# How many phrases may be transcribed at the same time. Output order is
# always preserved - this only overlaps the network waits.
MAX_PARALLEL = int(cfg("MAX_PARALLEL", "3"))
PASTE_DELAY = float(cfg("PASTE_DELAY", "0.05"))
# Volume of the ON/OFF/error notification tones (0.0 to 1.0).
BEEP_VOLUME = max(0.0, min(1.0, float(cfg("BEEP_VOLUME", "0.12"))))
MIN_PHRASE = float(cfg("MIN_PHRASE", "0.7"))
MAX_PHRASE = 25.0
PRE_ROLL_SEC = 0.30
# Поріг тиші раніше був абсолютним (0.030). Це працювало, поки мікрофон
# давав пік 0.10-0.18. Коли рівень входу впав утричі (сесія 13.09: медіана
# піку 0.036, підсилення вперлося в стелю x12 у 72% фраз), той самий поріг
# почав з'їдати справжні слова: 24 відкидання з піками 0.013-0.028 при
# шумі в кімнаті 0.0006 - тобто у 20-45 разів гучніше за шум.
# Тепер поріг рахується від виміряного шуму: у тихій кімнаті пропускає
# тиху мову, у гучній - навпаки суворіший за старі 0.030.
MIN_PEAK = float(cfg("MIN_PEAK", "0.010"))       # жорстка нижня межа
PEAK_SNR = float(cfg("PEAK_SNR", "8.0"))         # пік фрази / рівень шуму
MIN_VOICED = float(cfg("MIN_VOICED", "0.45"))
ABS_FLOOR = float(cfg("ABS_FLOOR", "0.004"))
SNR_FACTOR = float(cfg("SNR_FACTOR", "3.5"))
TARGET_PEAK = 0.5
MAX_GAIN = float(cfg("MAX_GAIN", "25.0"))

# Діагностика (див. розділ "diagnostics" нижче). Лише журнали і дампи,
# на розпізнавання, пороги і вставку не впливає.
DIAG = cfg("DIAG", "1").strip().lower() not in ("0", "no", "off", "")
DIAG_ENVELOPE = cfg("DIAG_ENVELOPE", "0").strip().lower() \
    not in ("0", "no", "off", "")
MARK_HOTKEY = cfg("MARK_HOTKEY", "ctrl+alt+b").strip()
MARK_KEEP = max(1, int(cfg("MARK_KEEP", "10")))
MARK_DAYS = float(cfg("MARK_DAYS", "7"))
# Ручна мітка (і ctrl+alt+b, і трей) додатково дописує ще MARK_AFTER секунд
# звуку ПІСЛЯ натискання у audio_after.wav (0 = вимкнено, максимум 12 с:
# кільце 15 с). Так можна натиснути мітку і одразу прочитати еталонний текст.
MARK_AFTER = min(12.0, max(0.0, float(cfg("MARK_AFTER", "10"))))
# Авто-мітки (спрацювання детекторів) мають власний бюджет ротації і за
# замовчуванням не пишуть звук: детектори ще не перевірені на цьому мікрофоні.
AUTO_MARK_KEEP = max(0, int(cfg("AUTO_MARK_KEEP", "5")))
AUTO_MARK_AUDIO = cfg("AUTO_MARK_AUDIO", "0").strip().lower() \
    not in ("0", "no", "off", "")
LOGS_DIR = BASE_DIR / "logs"
STATE_DIR = BASE_DIR / "state"
MARKS_DIR = LOGS_DIR / "marks"
TRIGGER_FILE = STATE_DIR / "mark.trigger"

# --- tray status file (docs/tray-contract.md, Phase A) ----------------------
HEARTBEAT_FILE = STATE_DIR / "heartbeat.json"
HB_FILE_EVERY = 2.0
_phase = ["starting"]
_last_err = {"kind": None, "t": 0.0}
_hook_last = [0.0]
_wd_tick = [0.0]
_hotkeys = {"toggle": [], "double_tap": None, "lang": None, "mark": None}
_launcher = os.environ.get("DICTATE_LAUNCHER", "")


def _read_status_period():
    raw = cfg("STATUS_PERIOD", "2")
    try:
        v = float(raw)
        if 0.5 <= v <= 30.0:
            return v, None
    except Exception:
        pass
    return 2.0, raw


STATUS_PERIOD, _STATUS_PERIOD_BAD = _read_status_period()

# Whisper-family models emit these on silence/noise instead of nothing.
FILLERS = {
    "дякую", "дякую!", "дякую.", "дякуємо", "спасибо", "спасибо.",
    "спасибо!", "спасибо за просмотр", "спасибо за внимание",
    "thank you", "thank you.", "thanks", "thanks for watching",
    "so", "so.", "you", "bye", "bye.", "продовження далі", "субтитри",
    "субтитры", "редактор субтитров", "так", "так.", "да", "да.",
    "ага", "угу", "the end", "аминь", "amen",
}

TRANSCRIBE_PROMPT = (
    "Transcribe the audio verbatim, in the same language it is spoken. "
    "Never translate. Never continue, complete, summarise or answer what "
    "the speaker says. Output only words that are actually audible in the "
    "recording - if you are unsure, output nothing. Add natural punctuation. "
    "No labels, no comments, no quotation marks."
)

_active = False
_stream = None
_pasting = threading.Event()
_state_lock = threading.Lock()
_audio_q = queue.Queue()
_tx_q = queue.Queue()
_out_q = queue.Queue()
_last_lang = ["?"]
_forced_lang = [LANGUAGE]
_cont = {}          # seq -> True, якщо мова поновилася швидко
_cont_lock = threading.Lock()
_seq = [0]
_last_voice = [0.0]  # коли востаннє прийняли справжню фразу
_quiet_run = [0]     # скільки фраз поспіль прийшли з тихого мікрофона
_peak_ref = [0.12]   # типовий пік справжньої мови на цьому мікрофоні
_stats = {"ok": 0, "drop": 0, "took": [], "peak": []}  # зведення за сесію
_ui = None


_log_day = [None]   # день останнього запису: при зміні пишемо рядок з датою
_log_fail = [0]     # скільки записів у лог не вдалося (було б мовчки)


def log(msg):
    now = datetime.now()
    line = "[%s] %s" % (now.strftime("%H:%M:%S"), msg)
    day = now.strftime("%Y-%m-%d")
    if _log_day[0] != day:
        # Усі інші рядки лишаються з часом доби; цей рядок дає їм дату.
        # Пишеться при першому записі процесу і після кожної півночі.
        _log_day[0] = day
        line = "[%s] --- date %s (%s) ---\n%s" % (
            now.strftime("%H:%M:%S"), day, now.strftime("%a"), line)
    try:
        print(line)
    except Exception:
        pass
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        _log_fail[0] += 1


def beep(kind):
    try:
        if kind == "on":
            tones = ((1000, 0.09), (1400, 0.09))
        elif kind == "off":
            tones = ((700, 0.09), (450, 0.09))
        elif kind == "error":
            tones = ((300, 0.4),)
        else:
            return
        rate = 44100
        parts = []
        for index, (frequency, duration) in enumerate(tones):
            count = int(rate * duration)
            t = np.arange(count, dtype=np.float32) / rate
            tone = np.sin(2 * np.pi * frequency * t).astype(np.float32)
            fade = min(int(rate * 0.005), count // 2)
            if fade:
                tone[:fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)
                tone[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
            parts.append(tone * BEEP_VOLUME)
            if index + 1 < len(tones):
                parts.append(np.zeros(int(rate * 0.03), dtype=np.float32))
        sd.play(np.concatenate(parts), samplerate=rate, blocking=True)
    except Exception:
        # Notification sound must never affect dictation.
        pass
class Badge:
    """Small always-on-top status window that never takes focus."""

    COLORS = {
        "off": ("#3a3a3a", "#bdbdbd"),
        "idle": ("#1f5130", "#9ae6b4"),
        "speech": ("#7a1f1f", "#ffd0d0"),
        "work": ("#7a5a1f", "#ffe9b0"),
        "error": ("#7a1f1f", "#ffd0d0"),
        "fade": ("#2e3138", "#8b93a7"),
    }

    def __init__(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.win = tk.Toplevel(self.root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.attributes("-alpha", 0.92)
        self.label = tk.Label(
            self.win, text="", font=("Segoe UI", 11, "bold"),
            padx=14, pady=7, bg="#3a3a3a", fg="#bdbdbd",
        )
        self.label.pack()
        self.win.update_idletasks()
        self._no_activate()
        self.win.withdraw()

    def _no_activate(self):
        """WS_EX_NOACTIVATE - the badge must never steal keyboard focus."""
        try:
            hwnd = self.win.winfo_id()
            parent = ctypes.windll.user32.GetParent(hwnd)
            if parent:
                hwnd = parent
            GWL_EXSTYLE = -20
            WS_EX_NOACTIVATE = 0x08000000
            WS_EX_TOOLWINDOW = 0x00000080
            user32 = ctypes.windll.user32
            style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            user32.SetWindowLongW(
                hwnd, GWL_EXSTYLE,
                style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
        except Exception as exc:
            log("WARNING no_activate: %s" % exc)

    def _place(self):
        self.win.update_idletasks()
        sw = self.win.winfo_screenwidth()
        sh = self.win.winfo_screenheight()
        w = self.win.winfo_width()
        h = self.win.winfo_height()
        self.win.geometry("+%d+%d" % (sw - w - 24, sh - h - 90))

    def _apply(self, state, text, visible, alpha=None):
        try:
            bg, fg = self.COLORS.get(state, self.COLORS["idle"])
            self.label.configure(text=text, bg=bg, fg=fg)
            self.win.configure(bg=bg)
            self.win.attributes("-alpha", 0.92 if alpha is None
                                else max(0.15, min(0.92, alpha)))
            if visible:
                self.win.deiconify()
                self.win.attributes("-topmost", True)
                self._place()
            else:
                self.win.withdraw()
        except Exception:
            pass

    def set(self, state, text, visible=True, alpha=None):
        try:
            self.root.after(0, self._apply, state, text, visible, alpha)
        except Exception:
            pass

    def hide(self):
        self.set("off", "", False)

    def run(self):
        self.root.mainloop()


import ui_text  # noqa: E402  (tray and core strings, pure; used by the first ui() call)


def _ui_lang():
    """UI_LANG from settings.txt: uk (default, the current text), ru, en, auto (system)."""
    try:
        import ctypes
        langid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
    except Exception:
        langid = None
    return ui_text.detect_lang(cfg("UI_LANG", "uk"), langid)


UI_LANG_CODE = _ui_lang()


def _T(key, **kw):
    return ui_text.t(UI_LANG_CODE, key, **kw)


def ui(state, text, visible=True, alpha=None):
    if _ui is not None:
        _ui.set(state, text, visible, alpha)


def get_api_key():
    key = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
    if key and not key.startswith("PASTE"):
        return key
    if KEY_FILE.exists():
        for raw in KEY_FILE.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line and not line.startswith("#"):
                return line
    return ""


def wav_bytes(audio):
    audio_int16 = np.clip(audio * 32767, -32768, 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(audio_int16.tobytes())
    return buf.getvalue()


def _headers():
    api_key = get_api_key()
    if not api_key:
        raise RuntimeError("no OpenRouter API key")
    return {"Authorization": "Bearer " + api_key,
            "Content-Type": "application/json",
            "X-Title": "Ukrainian Voice Typing"}


def _make_session():
    """One reused connection instead of a fresh TLS handshake per phrase.
    Measured on 6 real phrases: 1.34s -> 0.55s median. The single largest
    speed win in this whole program."""
    s = requests.Session()
    adapter = requests.adapters.HTTPAdapter(pool_connections=4,
                                            pool_maxsize=8, max_retries=0)
    s.mount("https://", adapter)
    return s


_session = _make_session()


def _post(url, payload):
    resp = _session.post(url, headers=_headers(), json=payload, timeout=90)
    if resp.status_code >= 400:
        raise RuntimeError("HTTP %s: %s" % (resp.status_code, resp.text[:300]))
    return resp.json()


def _post_hedged(url, payload, alt_payload=None):
    """Send the request; if it is still silent after HEDGE_AFTER seconds,
    send a second one in parallel - routed to the OTHER provider - and use
    whichever answers first. A duplicate costs a fraction of a cent; a 20
    second stall costs the whole point of dictating."""
    if HEDGE_AFTER <= 0:
        return _post(url, payload)
    done = threading.Event()
    box = {}
    state = {"launched": 1, "failed": 0}
    lock = threading.Lock()

    def attempt(tag):
        try:
            body = alt_payload if (tag == "hedge" and alt_payload) else payload
            data = _post(url, body)
            with lock:
                if "data" not in box:
                    box["data"] = data
                    box["tag"] = tag
            done.set()
        except Exception as exc:
            with lock:
                box.setdefault("exc", exc)
                state["failed"] += 1
                if state["failed"] >= state["launched"]:
                    done.set()

    threading.Thread(target=attempt, args=("first",), daemon=True).start()
    if not done.wait(HEDGE_AFTER):
        with lock:
            state["launched"] += 1
        log("slow provider (>%.1fs) - sending a parallel duplicate" % HEDGE_AFTER)
        threading.Thread(target=attempt, args=("hedge",), daemon=True).start()
    if not done.wait(95):
        raise RuntimeError("no answer from the API")
    if "data" in box:
        return box["data"]
    raise box.get("exc") or RuntimeError("request failed")


def _norm_lang(value):
    v = (value or "").strip().lower()
    return LANG_MAP.get(v, v)


def transcribe_stt(data):
    """Dedicated ASR model - structurally unable to invent or translate.

    With LANGUAGE empty the model detects the language of each phrase on its
    own, so Russian stays Russian and Ukrainian stays Ukrainian. If it lands
    on a language Alex never dictates in, the phrase is redone once as
    FALLBACK_LANG."""
    forced = _forced_lang[0]
    payload = {
        "model": STT_MODEL,
        "input_audio": {"data": base64.b64encode(data).decode("utf-8"),
                        "format": "wav"},
        "temperature": 0,
        "response_format": "verbose_json",
    }
    if PROVIDER_ORDER:
        payload["provider"] = {"order": PROVIDER_ORDER,
                               "allow_fallbacks": True}
    langs = LANG_SEL.current()
    if forced:
        payload["language"] = forced
    else:
        hint, _post = _languages.cloud_hint(langs)
        if hint:
            payload["language"] = hint
    alt = None
    if len(PROVIDER_ORDER) > 1:
        alt = dict(payload)
        alt["provider"] = {"order": list(reversed(PROVIDER_ORDER)),
                           "allow_fallbacks": True}
    result = _post_hedged(STT_URL, payload, alt)
    text = (result.get("text") or "").strip()
    detected = _norm_lang(result.get("language"))
    if not forced and detected and detected not in langs:
        fallback = FALLBACK_LANG if FALLBACK_LANG in langs else langs[0]
        log("language %r is outside %s - redoing as %s"
            % (detected, langs, fallback))
        payload["language"] = fallback
        result = _post_hedged(STT_URL, payload, alt)
        text = (result.get("text") or "").strip()
        detected = fallback
    _last_lang[0] = detected or "?"
    return text


def transcribe_chat(data):
    payload = {
        "model": CHAT_MODEL,
        "temperature": 0,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "text", "text": TRANSCRIBE_PROMPT},
                {"type": "input_audio", "input_audio": {
                    "data": base64.b64encode(data).decode("utf-8"),
                    "format": "wav"}},
            ],
        }],
    }
    return (_post(CHAT_URL, payload)["choices"][0]["message"]["content"]
            or "").strip()


# ---------------------------------------------------------------- local ---
# Parakeet TDT 0.6B v3 через onnxruntime, лише CPU (відеокарта AMD, CUDA
# немає). Модель вантажиться один раз у фоні при старті (~2 с); поки її
# нема - фрази йдуть у хмару. Розпізнавання серіалізоване через lock: при
# 0.16 с на фразу паралелити нема сенсу, а два прогони одночасно лише
# б'ються за ті самі ядра.
_local = {"model": None, "error": None, "lock": threading.Lock()}
_last_engine = ["cloud"]


class _ModelMissing(Exception):
    """Файлів моделі немає (або неповні). Ядро НІКОЛИ не качає модель саме."""


def _hf_cache_dir():
    for name in ("HF_HUB_CACHE", "HUGGINGFACE_HUB_CACHE"):
        if os.environ.get(name):
            return Path(os.environ[name])
    return Path(os.environ.get("HF_HOME") or MODELS_DIR) / "hub"


def _model_location(repo):
    """Лише читання диска: де в кеші Hugging Face лежить знімок моделі.
    Повертає dict: repo, rev (повний id знімка або None), snapshot (Path або
    None, якщо немає), expected (шлях для повідомлення про помилку)."""
    if not repo:
        return {"repo": None, "rev": None, "snapshot": None,
                "expected": "(no known Hugging Face repo for LOCAL_MODEL=%r)"
                % LOCAL_MODEL}
    root = _hf_cache_dir() / ("models--" + repo.replace("/", "--"))
    snaps = root / "snapshots"
    rev = None
    try:
        rev = (root / "refs" / "main").read_text(encoding="utf-8").strip()
    except OSError:
        pass
    snap = None
    if rev and (snaps / rev).is_dir():
        snap = snaps / rev
    elif snaps.is_dir():
        cand = sorted((p for p in snaps.iterdir() if p.is_dir()),
                      key=lambda p: p.stat().st_mtime)
        if cand:
            snap = cand[-1]
            rev = snap.name
    return {"repo": repo, "rev": rev, "snapshot": snap,
            "expected": str(snaps / (rev or "<revision>"))}


def _fetch_cmd():
    py = BASE_DIR / "venv" / "Scripts" / "python.exe"
    return '"%s" "%s"' % (py if py.exists() else "python",
                          BASE_DIR / "fetch_model.py")


# Хеші файлів моделі: рахуються ОДИН раз у фоні, потім беруться з кешу
# state/model_hash_cache.json (ключ: шлях + розмір + mtime_ns).
_model_info = {}


def _hash_cache_path():
    return STATE_DIR / "model_hash_cache.json"


def _hash_cache_load():
    try:
        return json.loads(_hash_cache_path().read_text(encoding="utf-8"))
    except Exception:
        return {}


def _hash_cache_save(cache):
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = _hash_cache_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(cache, indent=1), encoding="utf-8")
        os.replace(tmp, _hash_cache_path())
    except Exception as exc:
        log("WARNING model hash cache not saved: %s" % exc)


def _hash_cached(files):
    """{ім'я: sha256}, якщо ВСІ файли є в кеші з тими ж розміром і mtime."""
    cache, out = _hash_cache_load(), {}
    try:
        for p in files:
            st, ent = p.stat(), cache.get(str(p))
            if not ent or ent.get("size") != st.st_size \
                    or ent.get("mtime_ns") != st.st_mtime_ns:
                return None
            out[p.name] = ent["sha256"]
    except Exception:
        return None
    return out


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(8 * 1048576)
            if not chunk:
                break
            h.update(chunk)
            time.sleep(0.005)       # не займати диск/CPU без перерви
    return h.hexdigest()


def _model_hash_worker(files):
    """Фоновий потік після "ready": ніколи не затримує готовність."""
    t0 = time.time()
    try:
        cache = _hash_cache_load()
        out, computed = [], False
        for p in files:
            st, ent = p.stat(), cache.get(str(p))
            if ent and ent.get("size") == st.st_size \
                    and ent.get("mtime_ns") == st.st_mtime_ns:
                h = ent["sha256"]
            else:
                h = _sha256_file(p)
                cache[str(p)] = {"size": st.st_size, "mtime_ns": st.st_mtime_ns,
                                 "sha256": h}
                computed = True
            out.append((p.name, h))
        if computed:
            _hash_cache_save(cache)
        log("model hash: %s (%s %.1f s; sha256 prefix 16 hex, full in "
            "state/model_hash_cache.json)"
            % (" ".join("%s=%s" % (n, h[:16]) for n, h in out),
               "computed" if computed else "cached", time.time() - t0))
    except Exception as exc:
        log("WARNING model hash failed: %s" % exc)


def _start_model_hash(files):
    th = threading.Thread(target=_model_hash_worker, args=(files,),
                          name="model-hash", daemon=True)
    th.start()
    return th


def _model_source():
    if "LOCAL_MODEL" in _settings:
        return "settings"
    return "env" if "GD_LOCAL_MODEL" in os.environ else "default"


def _model_line(loc, files, ort, load_s):
    import importlib.metadata as md
    try:
        v_asr = md.version("onnx-asr")
    except Exception:
        v_asr = "?"
    cached = _hash_cached(files)
    return ("model: id=%s repo=%s rev=%s quant=%s path=%s files=%s "
            "onnx_asr=%s ort=%s ep_avail=%s threads=%d/1 source=%s "
            "hash=%s load_s=%.1f"
            % (LOCAL_MODEL, loc["repo"], (loc["rev"] or "?")[:7], LOCAL_QUANT,
               loc["snapshot"],
               ",".join("%s:%d" % (p.name, p.stat().st_size) for p in files),
               v_asr, ort.__version__,
               "/".join(ort.get_available_providers()), LOCAL_THREADS,
               _model_source(), "cached" if cached else "pending", load_s))


def _load_local_model():
    t0 = time.time()
    try:
        MODELS_DIR.mkdir(exist_ok=True)
        os.environ.setdefault("HF_HOME", str(MODELS_DIR))
        # Офлайн-захист: ядро НІКОЛИ не качає модель мовчки (раніше при
        # відсутніх файлах onnx-asr тихо завантажував ~670 МБ). Прапорець
        # ставиться ДО імпорту huggingface_hub; модель вантажиться за явним
        # шляхом до знімка в кеші. Завантаження - лише вручну: fetch_model.py.
        os.environ["HF_HUB_OFFLINE"] = "1"
        # The app is often started from the Windows Startup folder, where
        # stdout/stderr are None.  Hugging Face's download progress bar then
        # crashes with "'NoneType' object has no attribute 'write'" before
        # the model can be downloaded.  Disable it before importing HF.
        os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        if sys.stdout is None:
            sys.stdout = open(os.devnull, "w", encoding="utf-8")
        if sys.stderr is None:
            sys.stderr = open(os.devnull, "w", encoding="utf-8")
        import onnxruntime as ort
        import onnx_asr
        try:    # якщо huggingface_hub уже був імпортований до прапорця
            import huggingface_hub.constants as _hfc
            _hfc.HF_HUB_OFFLINE = True
        except Exception:
            pass
        from onnx_asr.resolver import model_repos
        repo = LOCAL_MODEL if "/" in LOCAL_MODEL \
            else model_repos.get(LOCAL_MODEL)
        loc = _model_location(repo)
        if loc["snapshot"] is None:
            raise _ModelMissing("not installed (%s)" % loc["expected"])
        so = ort.SessionOptions()
        so.intra_op_num_threads = LOCAL_THREADS
        so.inter_op_num_threads = 1
        try:
            model = onnx_asr.load_model(LOCAL_MODEL, path=loc["snapshot"],
                                        quantization=LOCAL_QUANT,
                                        sess_options=so)
        except FileNotFoundError as exc:
            raise _ModelMissing("incomplete (%s; %s)"
                                % (loc["snapshot"], exc)) from exc
        # Прогрів: перший виклик завжди довший, хай він буде не на живій фразі.
        model.recognize(np.zeros(SAMPLE_RATE, dtype=np.float32),
                        sample_rate=SAMPLE_RATE)
        _local["model"] = model
        log("local model ready: %s (%s, %d threads) in %.1f s"
            % (LOCAL_MODEL, LOCAL_QUANT, LOCAL_THREADS, time.time() - t0))
        try:
            files = sorted(p for p in loc["snapshot"].iterdir() if p.is_file())
            _model_info.update(loc=loc, files=files)
            log(_model_line(loc, files, ort, time.time() - t0))
            _start_model_hash(files)
        except Exception as exc:
            log("WARNING model identity line failed: %s" % exc)
    except _ModelMissing as exc:
        _local["error"] = exc
        log("ERROR local model failed to load: %s; the app never downloads "
            "models by itself - fetch it manually (you run it): %s"
            % (exc, _fetch_cmd()))
        ui("show", _T("core.no_model"),
           True)
        threading.Timer(8.0, lambda: _ui and _ui.hide()).start()
        if LOCAL_FALLBACK:
            log("all phrases will go to the cloud (%s)" % STT_MODEL)
    except Exception as exc:
        _local["error"] = exc
        log("ERROR local model failed to load: %s" % exc)
        log(traceback.format_exc().rstrip())
        if LOCAL_FALLBACK:
            log("all phrases will go to the cloud (%s)" % STT_MODEL)
            ui("show", _T("core.local_fallback"),
               True)
            threading.Timer(4.0, lambda: _ui and _ui.hide()).start()


def _guess_lang(text):
    """Parakeet не повідомляє мову. Для плашки і для lower_first достатньо
    грубої оцінки за літерами."""
    if re.search(r"[іїєґІЇЄҐ]", text):
        return "uk"
    if re.search(r"[ыэъёЫЭЪЁ]", text):
        return "ru"
    if re.search(r"[А-Яа-я]", text):
        # Українське речення майже завжди має і/ї/є; кирилиця з "и" без них
        # на 4+ словах - це російська.
        if re.search(r"[иИ]", text) and len(text.split()) >= 4:
            return "ru"
        return "uk/ru"
    low = text.lower()
    if re.search(r"[äöüß]", low) or re.search(
            r"\b(und|ich|nicht|ist|das|die|der|wir|mit|für)\b", low):
        return "de"
    if re.search(r"[A-Za-z]", text):
        return "en"
    return "?"


def transcribe_local(data):
    model = _local["model"]
    if model is None:
        raise RuntimeError(_local["error"] or "model still loading")
    with wave.open(io.BytesIO(data)) as wf:
        sr = wf.getframerate()
        pcm = wf.readframes(wf.getnframes())
    audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
    t_lock = time.time()
    with _local["lock"]:
        t_run = time.time()
        text = (model.recognize(audio, sample_rate=sr) or "").strip()
    _tl.lock_wait = t_run - t_lock      # діагностика: черга до моделі
    _tl.run = time.time() - t_run       # діагностика: сам прогін моделі
    _last_lang[0] = _guess_lang(text)
    langs = LANG_SEL.current()
    if langs != _LANG_NOTED[0]:
        _LANG_NOTED[0] = langs
        log(_languages.local_note(langs))
    return text


def transcribe(data):
    try:
        LAST_WAV.write_bytes(data)
    except Exception:
        pass
    if ENGINE == "chat":
        _last_engine[0] = "chat"
        return transcribe_chat(data)
    if ENGINE == "local":
        # Примусова мова (Ctrl+Alt+L) локальній моделі недоступна -
        # такі фрази свідомо йдуть у хмару. Це і є шлях для німецької.
        if not _forced_lang[0]:
            try:
                text = transcribe_local(data)
                _last_engine[0] = "local"
                return text
            except Exception as exc:
                if not LOCAL_FALLBACK:
                    raise
                log("local engine failed (%s) - cloud fallback" % exc)
    _last_engine[0] = "cloud"
    return transcribe_stt(data)


def paste(text):
    _pasting.set()
    try:
        try:
            old = pyperclip.paste()
        except Exception:
            old = None
        for mod in ("ctrl", "alt", "shift", "windows"):
            try:
                keyboard.release(mod)
            except Exception:
                pass
        # Буфер обміну в Windows - спільний ресурс: поки інша програма
        # (скріншот, Telegram, браузер) його тримає, OpenClipboard падає.
        # 13.09 так втратилося 5 фраз поспіль. Тепер - до 8 спроб за ~0.4 с.
        last_exc = None
        for attempt in range(8):
            try:
                pyperclip.copy(text)
                last_exc = None
                break
            except Exception as exc:
                last_exc = exc
                time.sleep(0.05)
        if last_exc is not None:
            raise last_exc
        time.sleep(PASTE_DELAY)
        keyboard.send("ctrl+v")
        time.sleep(PASTE_DELAY * 2)
        if old is not None:
            try:
                pyperclip.copy(old)
            except Exception:
                pass
    finally:
        time.sleep(PASTE_DELAY)
        _pasting.clear()


def _load_replacements():
    """Словник власних назв: моделі нестабільні на брендах, а локальна
    заміна коштує нуль мілісекунд і нуль центів."""
    pairs = []
    if not REPL_FILE.exists():
        return pairs
    try:
        for raw in REPL_FILE.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            pat, rep = line.split("=", 1)
            pat, rep = pat.strip(), rep.strip()
            if not pat:
                continue
            rx = re.compile(r"(?<!\w)" + re.escape(pat) + r"(?!\w)",
                            re.IGNORECASE | re.UNICODE)
            pairs.append((rx, rep))
    except Exception as exc:
        log("WARNING replacements.txt: %s" % exc)
    # Довші правила застосовуються першими: інакше "пайлон" спрацює
    # раніше за "пайлон тех" і залишить хвіст "тех".
    pairs.sort(key=lambda p: -len(p[0].pattern))
    return pairs


REPLACEMENTS = _load_replacements()


def _log_terms():
    """Рядок старту: скільки правил словника завантажено. Таблиця, що не
    спрацьовує (порожня, не читається, частково пропущена), мала б бути
    видна в логу. Поведінку замін не змінює."""
    try:
        n = len(REPLACEMENTS)
        cand = 0
        if REPL_FILE.exists():
            for raw in REPL_FILE.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if line and not line.startswith("#") and "=" in line \
                        and line.split("=", 1)[0].strip():
                    cand += 1
        if not REPL_FILE.exists():
            log("WARNING terms: 0 rules - %s does not exist, brand-name "
                "replacements will not fire" % REPL_FILE.name)
        elif n == 0:
            log("WARNING terms: 0 rules loaded from %s (%d candidate lines) "
                "- brand-name replacements will not fire"
                % (REPL_FILE.name, cand))
        else:
            log("terms: %d rules loaded from %s" % (n, REPL_FILE.name))
            if n != cand:
                log("WARNING terms: %d candidate lines in %s but %d rules "
                    "loaded (see 'WARNING replacements.txt' above)"
                    % (cand, REPL_FILE.name, n))
    except Exception as exc:
        log("WARNING terms check failed: %s" % exc)


GLOSSARY, GLOSSARY_WARN = glossary.load(GLOSSARY_FILE)
for _w in GLOSSARY_WARN:
    log("WARNING glossary.tsv: %s" % _w)
log("glossary: %d active entries" % len(GLOSSARY))


def _load_glossary_index():
    """Згенеровані кириличні форми (лише в лог, поки рядок не просунуто).
    GLOSSARY_GENERATE=0 вимикає генерацію; ручні форми працюють завжди."""
    if str(cfg("GLOSSARY_GENERATE", "1")).strip() == "0" or not GLOSSARY:
        log("glossary: generated forms off")
        return None
    try:
        import glossary_gen as gg
        data = BASE_DIR / "glossary_data"
        cmu = None
        try:
            raw = (data / "cmudict.dict").read_bytes()
            if hashlib.sha256(raw).hexdigest() == gg.CMU_HASH:
                cmu = gg.Cmudict().load_text(raw.decode("utf-8"))
            else:
                log("WARNING glossary: cmudict.dict hash mismatch, rules only")
        except FileNotFoundError:
            log("glossary: cmudict.dict missing, rules only")
        idx = glossary.build_index(
            GLOSSARY, cmu,
            [data / "ru_50k.txt", data / "uk_50k.txt"],
            [h for e in GLOSSARY for h in e.heard])
        log("glossary: %d generated keys (%s); log-only until promoted"
            % (len(idx), idx.version))
        return idx
    except Exception as exc:
        log("WARNING glossary generation failed: %s" % exc)
        return None


GLOSSARY_INDEX = _load_glossary_index()

import commands  # noqa: E402  (tray command channel rules, pure)
import languages as _languages  # noqa: E402
LANG_SEL = _languages.Selection(
    BASE_DIR / "state" / "languages.json",
    _languages.parse_list(cfg("LANGUAGES", "uk,ru,en")))
_LANG_NOTED = [None]


def _log_engine_registry():
    """Тільки лог: реєстр engines.json (спец 1.2-1.3). Вибір двигуна не
    змінює; двигун із реєстру вмикається лише зміною коду."""
    try:
        import engines as _engines
        reg, warns = _engines.load(BASE_DIR / "engines.json")
        for w in warns:
            log("WARNING engines.json: %s" % w)
        if reg is None:
            return
        default = next((e for e in reg["engines"] if e["id"] == reg["default"]), None)
        ok, why = (_engines.selectable(default, _hf_cache_dir())
                   if default else (False, "no default"))
        log("engines: default=%s selectable=%s%s; %d listed, %d enabled"
            % (reg["default"], ok, "" if ok else " (" + why + ")",
               len(reg["engines"]), sum(1 for e in reg["engines"] if e.get("enabled"))))
    except Exception as exc:
        log("WARNING engine registry check failed: %s" % exc)


_log_engine_registry()


def fix_terms(text):
    for rx, rep in REPLACEMENTS:
        text = rx.sub(rep, text)
    # Глоссарій після replacements.txt: ручне правило має перевагу.
    text = glossary.apply(text, GLOSSARY)
    if GLOSSARY_INDEX is not None and len(GLOSSARY_INDEX):
        text, events = glossary.apply_generated(text, GLOSSARY_INDEX)
        for ev in events:
            log(ev)
    return text


def is_filler(text, dur, peak):
    """A lone stock phrase on a short/quiet segment is a hallucination,
    not speech. Real deliberate 'Дякую' is louder and rarely alone."""
    clean = text.strip().strip('"«»').lower()
    # Whisper позначає немовні звуки як *breath*, *ahem*, [music], (кашель).
    # Це не текст, а ремарка субтитрів - ніколи не вставляти.
    if re.fullmatch(r"[\*\[\(][^\*\]\)]{1,40}[\*\]\)][\.\s]*", clean):
        return True
    if clean.rstrip(".!…") in ("продолжение следует", "продовження далі",
                               "to be continued", "fortsetzung folgt"):
        return True
    if clean not in FILLERS:
        return False
    # Поріг гучності теж відносний: при тихому мікрофоні фіксовані 0.07
    # вбивали справжні короткі слова ("Так", "Да").
    return dur < 2.0 or peak < 0.55 * _peak_ref[0]


def archive(data, text):
    """Keep the last phrases as WAV so models can be compared on real voice."""
    try:
        d = BASE_DIR / "phrases"
        d.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%H%M%S")
        (d / ("%s.wav" % stamp)).write_bytes(data)
        with open(d / "index.txt", "a", encoding="utf-8") as fh:
            fh.write("%s.wav\t%s\n" % (stamp, text))
        old = sorted(d.glob("*.wav"))[:-40]
        for f in old:
            f.unlink(missing_ok=True)
    except Exception:
        pass


# ----------------------------------------------------------- diagnostics ---
# Тільки спостереження: нічого тут не змінює пороги, підсилення, вставку чи
# гарячі клавіші. Вимикається DIAG=0. Правила:
#  * аудіо-callback лише пише у кільце і збільшує прості лічильники (int);
#  * heartbeat, пошук аномалій і trigger-файл живуть у idle_watchdog;
#  * гаряча клавіша мітки лише додає запис у deque і ставить Event, а дамп
#    пише окремий потік;
#  * кожна проба в try/except: діагностика не має права зламати диктування.
# 15 с звуку лежать лише в пам'яті; на диск потрапляють тільки при "мітці"
# (audio.wav у logs/marks/<час>/ - там ваша мова).
RING_N = 15 * SAMPLE_RATE          # 15 с, int16 mono на частоті захоплення
HB_EVERY = 5.0                     # період heartbeat, с
AUTO_MARK_GAP = 300.0              # авто-мітка одного виду - не частіше за 5 хв
_I16 = 32767.0

_ring = np.zeros(RING_N, dtype=np.int16)   # виділено один раз
_cb_tmp = np.zeros(BLOCK * 4, dtype=np.float32)
_ring_w = 0       # скільки семплів записано всього; пише лише callback
_cb_count = 0     # скільки разів викликали callback
_cb_status = 0    # скільки разів callback приніс непорожній status
_cb_first = 0.0   # час першого callback поточного ON
_cb_last = 0.0    # час останнього callback
_cb_err = 0       # скільки разів діагностична частина callback впала

_prog = {"disp": 0.0, "dec_start": 0.0, "dec_end": 0.0,
         "paste_t0": 0.0, "paste_end": 0.0}     # час останнього прогресу
_gate = {"t": 0.0, "floor": None, "thr": None, "speaking": False}
_decoding = {}    # seq -> коли почалося розпізнавання
_pending = {}     # future -> коли відправили в пул
_stage = {}       # seq -> (черга, розпізнавання, очікування lock, прогін)
_tl = threading.local()
_on = {}          # дані поточного ON
_dstate = {"last_hb": "", "last_auto": {}, "sup_log": {}, "tick_err": 0,
           "trig": None, "hb_count": 0, "last_tick": 0.0, "pw_next": 0.0,
           "pw_key": None, "hb_pw_key": None, "hb_pf": None, "cb_stalled": None, "cb_next_log": 0.0,
           "lock_seen": None, "lock_next": 0.0, "open_next": 0.0}
_mark_ev = threading.Event()
_mark_reasons = deque(maxlen=16)
_mark_last = {"manual": 0.0, "auto": 0.0}
_marks_written = [0]
_fh_file = None
# <час>[_auto][_N]: ручні мітки і авто-мітки мають окремі бюджети ротації
_MARK_RX = re.compile(r"^\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d(_auto)?(_\d+)?$")
_SETTINGS_SHOWN = (
    "ENGINE", "LOCAL_MODEL", "LOCAL_QUANT", "LOCAL_THREADS", "LOCAL_FALLBACK",
    "LANGUAGE", "HOTKEY", "SUPPRESS", "DOUBLE_TAP", "TAP_GAP", "TAP_MAX_HOLD",
    "SAMPLE_RATE", "BLOCK", "SILENCE_TAIL", "JOIN_WINDOW", "IDLE_OFF",
    "IDLE_WARN", "MAX_PARALLEL", "PASTE_DELAY", "BEEP_VOLUME", "MIN_PHRASE",
    "MAX_PHRASE", "PRE_ROLL_SEC", "MIN_PEAK", "PEAK_SNR", "MIN_VOICED",
    "ABS_FLOOR", "SNR_FACTOR", "TARGET_PEAK", "MAX_GAIN", "DIAG",
    "DIAG_ENVELOPE", "MARK_HOTKEY", "MARK_KEEP", "MARK_DAYS",
    "AUTO_MARK_KEEP", "AUTO_MARK_AUDIO", "MARK_AFTER")


def _diag_cb(indata, status):
    """Викликається з аудіо-callback: ціле кільце + кілька int/float."""
    global _ring_w, _cb_count, _cb_status, _cb_first, _cb_last, _cb_err
    # Лічильники ДО запису в кільце: збій кільця не має виглядати як мертвий
    # мікрофон (cb/s і age cb у heartbeat лишаються правдивими).
    now = time.time()
    _cb_last = now
    if not _cb_first:
        _cb_first = now
    _cb_count += 1
    if status:
        _cb_status += 1
    try:
        x = indata[:, 0]
        n = x.shape[0]
        if n > RING_N:
            x = x[-RING_N:]
            n = RING_N
        if n <= _cb_tmp.shape[0]:
            t = _cb_tmp[:n]
            np.multiply(x, _I16, out=t)
        else:
            t = x * _I16
        np.rint(t, out=t)
        np.clip(t, -32768.0, 32767.0, out=t)    # int16 не переповнюється
        w = _ring_w
        pos = w % RING_N
        end = pos + n
        if end <= RING_N:
            _ring[pos:end] = t
        else:
            k = RING_N - pos
            _ring[pos:] = t[:k]
            _ring[:end - RING_N] = t[k:]
        _ring_w = w + n          # після запису: читач бачить лише готове
    except Exception:
        _cb_err += 1


def audio_callback(indata, frames, time_info, status):
    if DIAG:
        try:
            _diag_cb(indata, status)
        except Exception:
            pass                 # діагностика не може зупинити потік
    if _active:
        _audio_q.put(indata[:, 0].copy())


def _ring_read(start, end):
    """Семпли [start, end) всього потоку, обрізані до того, що ще є в кільці.
    Повертає (копія int16, індекс першого семпла)."""
    end = min(end, _ring_w)
    start = max(start, 0)
    if end <= start:
        return np.zeros(0, dtype=np.int16), max(start, end)
    n = end - start
    if n > RING_N:
        start = end - RING_N
        n = RING_N
    a = start % RING_N
    if a + n <= RING_N:
        out = _ring[a:a + n].copy()
    else:
        out = np.concatenate((_ring[a:], _ring[:n - (RING_N - a)]))
    # callback міг продовжити писати: початок копії міг бути перезаписаний
    over = min(n, _ring_w - RING_N - start)
    if over > 0:
        out = out[over:]
        start += over
    return out, start


def _sig_stats(x16):
    """(DC, RMS без DC, пік, частка нулів) для int16-сегмента."""
    if x16.size == 0:
        return None
    x = x16.astype(np.float32) / _I16
    dc = float(x.mean())
    ac = x - dc
    return (dc, float(np.sqrt(np.mean(ac * ac))), float(np.abs(x).max()),
            float(np.count_nonzero(x16 == 0)) / x16.size)


def _block_ac_rms(x16, size):
    """RMS без DC для кожного блоку по size семплів."""
    m = (x16.size // size) * size
    if m == 0:
        return np.zeros(0, dtype=np.float32)
    b = x16[:m].astype(np.float32).reshape(-1, size) / _I16
    b = b - b.mean(axis=1, keepdims=True)
    return np.sqrt(np.mean(b * b, axis=1))


def _db(v):
    return int(round(20.0 * np.log10(max(float(v), 1e-5))))


def _age(t, now):
    return "-" if not t else "%.1f" % (now - t)


def _oldest_age(values, now):
    vals = list(values)
    return (now - min(vals)) if vals else 0.0


# --- живлення і тротлінг (лише читання; нічого не змінює в системі) --------
# Гіпотеза: Windows гальмує фоновий pythonw без вікна (32 с розпізнавання
# після 2.5 год простою). Тут тільки фіксуємо контекст: джерело живлення,
# схему живлення, режим тротлінгу і клас пріоритету цього процесу. Жодного
# SetProcessInformation / зміни пріоритету / схеми. Викликається з потоків
# watchdog, ON і розпізнавання - ніколи з аудіо-callback. Кожна проба в
# try/except: збій дає "unavailable(...)", а не виняток.
SLOW_DECODE_FACTOR = 3.0     # "повільне" розпізнавання: > 3 x медіани
SLOW_MIN_SAMPLES = 3         # мінімум фраз для медіани
_took_hist = deque(maxlen=50)    # тривалості розпізнавання між сесіями
_pw_dlls = {}
_pw_name_cache = {}
# Імена GUID "режиму живлення" (повзунок Windows 10/11). Взято з пам'яті,
# НЕ перевірено на цьому ПК (немає `powercfg /overlaylist`); невідомий GUID
# друкується як є.
_OVERLAY_NAMES = {
    "00000000-0000-0000-0000-000000000000": "balanced",
    "961cc777-2547-4f9d-8174-7d86181b8a7a": "best power efficiency",
    "3af9b8d9-7c97-431d-ad78-34a8bfea439f": "better battery",
    "ded574b5-45a0-4f42-8737-46345c09c238": "best performance",
}
_PRIO_NAMES = {0x20: "normal", 0x40: "idle", 0x80: "high", 0x100: "realtime",
               0x4000: "below_normal", 0x8000: "above_normal"}


class _SystemPowerStatus(ctypes.Structure):
    _fields_ = [("ACLineStatus", ctypes.c_ubyte),
                ("BatteryFlag", ctypes.c_ubyte),
                ("BatteryLifePercent", ctypes.c_ubyte),
                ("SystemStatusFlag", ctypes.c_ubyte),
                ("BatteryLifeTime", ctypes.c_uint32),
                ("BatteryFullLifeTime", ctypes.c_uint32)]


class _ProcessPowerThrottling(ctypes.Structure):
    _fields_ = [("Version", ctypes.c_uint32),
                ("ControlMask", ctypes.c_uint32),
                ("StateMask", ctypes.c_uint32)]


def _pw_dll(name):
    """Приватний дескриптор DLL: прототипи не чіпають спільний ctypes.windll."""
    dll = _pw_dlls.get(name)
    if dll is None:
        dll = ctypes.WinDLL(name, use_last_error=True)
        vp, dw = ctypes.c_void_p, ctypes.c_uint32
        protos = {
            "kernel32": {
                "GetSystemPowerStatus": ([vp], ctypes.c_int),
                "GetCurrentProcess": ([], vp),
                "GetPriorityClass": ([vp], dw),
                "GetProcessInformation": ([vp, ctypes.c_int, vp, dw],
                                          ctypes.c_int),
                "K32GetProcessMemoryInfo": ([vp, vp, dw], ctypes.c_int),
                "LocalFree": ([vp], vp)},
            "powrprof": {
                "PowerGetActiveScheme": ([vp, ctypes.POINTER(vp)], dw),
                "PowerReadFriendlyName": ([vp, vp, vp, vp, vp,
                                           ctypes.POINTER(dw)], dw),
                "PowerGetEffectiveOverlayScheme": ([vp], ctypes.c_int32)},
        }.get(name, {})
        for fname, (argtypes, restype) in protos.items():
            fn = getattr(dll, fname, None)
            if fn is not None:
                fn.argtypes = argtypes
                fn.restype = restype
        _pw_dlls[name] = dll
    return dll


def _pw_status():
    """(джерело, батарея, режим економії) - ключ для виявлення змін окремо
    від відсотка заряду, який змінюється постійно."""
    s = _SystemPowerStatus()
    if not _pw_dll("kernel32").GetSystemPowerStatus(ctypes.byref(s)):
        raise OSError("GetSystemPowerStatus failed (%d)"
                      % ctypes.get_last_error())
    src = {0: "battery", 1: "AC"}.get(s.ACLineStatus, "unknown")
    if s.BatteryFlag == 128:
        batt = "none"
    elif s.BatteryLifePercent == 255:
        batt = "?"
    else:
        batt = "%d%%" % s.BatteryLifePercent
    return src, batt, "on" if s.SystemStatusFlag & 1 else "off"


def _pw_guid_text(raw):
    return str(uuid.UUID(bytes_le=bytes(raw)))


def _pw_friendly(raw16):
    p = _pw_dll("powrprof")
    buf16 = ctypes.create_string_buffer(bytes(raw16), 16)
    size = ctypes.c_uint32(0)
    rc = p.PowerReadFriendlyName(None, ctypes.addressof(buf16), None, None,
                                 None, ctypes.byref(size))
    if rc not in (0, 234) or not size.value:      # 234 = ERROR_MORE_DATA
        raise OSError("PowerReadFriendlyName rc=%d" % rc)
    out = ctypes.create_string_buffer(size.value)
    rc = p.PowerReadFriendlyName(None, ctypes.addressof(buf16), None, None,
                                 ctypes.addressof(out), ctypes.byref(size))
    if rc != 0:
        raise OSError("PowerReadFriendlyName rc=%d" % rc)
    return out.raw[:size.value].decode("utf-16-le").rstrip("\x00")


def _pw_scheme():
    """(GUID активної схеми живлення, її ім'я). Ім'я кешується за GUID."""
    p = _pw_dll("powrprof")
    pg = ctypes.c_void_p()
    rc = p.PowerGetActiveScheme(None, ctypes.byref(pg))
    if rc != 0 or not pg.value:
        raise OSError("PowerGetActiveScheme rc=%d" % rc)
    try:
        raw = ctypes.string_at(pg.value, 16)
    finally:
        _pw_dll("kernel32").LocalFree(pg)
    guid = _pw_guid_text(raw)
    name = _pw_name_cache.get(guid)
    if name is None:
        try:
            name = _pw_friendly(raw)
        except Exception:
            name = "?"
        _pw_name_cache[guid] = name
    return guid, name


def _pw_overlay():
    """Ефективний "режим живлення" Windows 10/11 (повзунок), GUID."""
    fn = getattr(_pw_dll("powrprof"), "PowerGetEffectiveOverlayScheme", None)
    if fn is None:
        raise OSError("PowerGetEffectiveOverlayScheme not exported")
    buf = ctypes.create_string_buffer(16)
    rc = fn(ctypes.addressof(buf))
    if rc != 0:
        raise OSError("PowerGetEffectiveOverlayScheme hr=0x%x" % (rc & 0xffffffff))
    return _pw_guid_text(buf.raw)


def _pw_prio():
    k = _pw_dll("kernel32")
    pc = k.GetPriorityClass(k.GetCurrentProcess())
    if not pc:
        raise OSError("GetPriorityClass failed (%d)" % ctypes.get_last_error())
    return _PRIO_NAMES.get(pc, "0x%x" % pc)


def _pw_throttle():
    """Стан PROCESS_POWER_THROTTLING цього процесу. ControlMask=0 означає
    "керує система": ОС може тротлити процес автоматично, і цей виклик
    цього не покаже (див. proc_cpu у рядку slow decode)."""
    k = _pw_dll("kernel32")
    st = _ProcessPowerThrottling()
    st.Version = 1
    if not k.GetProcessInformation(k.GetCurrentProcess(), 4,
                                   ctypes.addressof(st), ctypes.sizeof(st)):
        raise OSError("GetProcessInformation(PowerThrottling) failed (%d)"
                      % ctypes.get_last_error())

    def one(bit, label):
        if not st.ControlMask & bit:
            return "%s=system" % label
        return "%s=%s" % (label, "on" if st.StateMask & bit else "off")
    return "%s,%s(ctl=0x%x st=0x%x)" % (one(1, "exec_speed"),
                                        one(4, "timer_res"),
                                        st.ControlMask, st.StateMask)


def _pw_mempri():
    k = _pw_dll("kernel32")
    mp = ctypes.c_uint32(0)
    if not k.GetProcessInformation(k.GetCurrentProcess(), 0,
                                   ctypes.addressof(mp), ctypes.sizeof(mp)):
        raise OSError("GetProcessInformation(MemoryPriority) failed (%d)"
                      % ctypes.get_last_error())
    return str(mp.value)


def _pw_try(fn):
    try:
        return fn()
    except Exception as exc:
        return "unavailable(%s)" % ((str(exc) or type(exc).__name__)[:60])


class _ProcessMemoryCounters(ctypes.Structure):
    """PROCESS_MEMORY_COUNTERS (psapi); читаємо лише WorkingSetSize і
    PageFaultCount. psutil у venv немає - тому ctypes."""
    _fields_ = [("cb", ctypes.c_uint32),
                ("PageFaultCount", ctypes.c_uint32),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t)]


def _mem_snap():
    """(working set в байтах, лічильник page fault) цього процесу або None.
    Лише читання; ніколи не кидає виняток. Page fault = і "м'які", і
    справжні сторінки з диска: різниця за розпізнавання відділяє підкачку
    моделі (десятки тисяч) від тротлінгу CPU (мало)."""
    try:
        k = _pw_dll("kernel32")
        c = _ProcessMemoryCounters()
        c.cb = ctypes.sizeof(c)
        if not k.K32GetProcessMemoryInfo(k.GetCurrentProcess(),
                                         ctypes.addressof(c), c.cb):
            return None
        return int(c.WorkingSetSize), int(c.PageFaultCount)
    except Exception:
        return None


def _mem_txt(snap=None, prev_pf=None):
    s = snap if snap is not None else _mem_snap()
    if s is None:
        return "mem ws=unavailable pf=unavailable"
    txt = "mem ws=%dMB pf=%d" % (s[0] // 1048576, s[1])
    if prev_pf is not None:
        txt += "(+%d)" % (s[1] - prev_pf)
    return txt


def _power_fields():
    """Усі проби. Повертає (dict рядків, ключ-кортеж для виявлення змін;
    відсоток заряду в ключ не входить)."""
    st = _pw_try(_pw_status)
    sc = _pw_try(_pw_scheme)
    ov = _pw_try(_pw_overlay)
    pr = _pw_try(_pw_prio)
    th = _pw_try(_pw_throttle)
    mp = _pw_try(_pw_mempri)
    f = {}
    if isinstance(st, tuple):
        f["src"], f["batt"], f["saver"] = st
        key_st = (st[0], st[2])
    else:
        f["src"] = f["batt"] = f["saver"] = st
        key_st = st
    if isinstance(sc, tuple):
        f["scheme"] = "%s(%s)" % sc
        key_sc = sc[0]
    else:
        f["scheme"] = key_sc = sc
    f["overlay"] = ov + "(%s)" % _OVERLAY_NAMES[ov.lower()] \
        if isinstance(ov, str) and ov.lower() in _OVERLAY_NAMES else ov
    f["prio"], f["throttle"], f["mempri"] = pr, th, mp
    return f, (key_st, key_sc, ov, pr, th)


def _power_ctx(fields=None):
    f = fields if fields is not None else _power_fields()[0]
    return ("pwr src=%s batt=%s saver=%s scheme=%s overlay=%s | proc prio=%s "
            "throttle=%s mempri=%s"
            % (f["src"], f["batt"], f["saver"], f["scheme"], f["overlay"],
               f["prio"], f["throttle"], f["mempri"]))


def _power_ctx_safe():
    try:
        return _power_ctx()
    except Exception as exc:
        return "pwr unavailable(%s)" % (str(exc) or type(exc).__name__)[:60]


def _power_short():
    """Короткий контекст живлення для рядків startup/ON (завжди, не лише при
    DIAG=1): джерело, батарея, економія, ПЛАН (ім'я+GUID), РЕЖИМ (ім'я).
    Не кидає винятків."""
    try:
        st = _pw_try(_pw_status)
        sc = _pw_try(_pw_scheme)
        ov = _pw_try(_pw_overlay)
        src, batt, saver = st if isinstance(st, tuple) else (st, st, st)
        plan = ("%s{%s}" % (sc[1], sc[0])) if isinstance(sc, tuple) else sc
        mode = _OVERLAY_NAMES.get(ov.lower(), ov) if isinstance(ov, str) else ov
        return ("pwr src=%s batt=%s saver=%s plan=%s mode=%s"
                % (src, batt, saver, plan, mode))
    except Exception as exc:
        return "pwr unavailable(%s)" % (str(exc) or type(exc).__name__)[:60]


def _cpu_name():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION"
                            r"\System\CentralProcessor\0") as k:
            return " ".join(str(winreg.QueryValueEx(
                k, "ProcessorNameString")[0]).split())
    except Exception as exc:
        return "unavailable(%s)" % (str(exc) or type(exc).__name__)[:40]


_app_sha_cache = []


def _app_sha():
    """Хеш файлу, який був на диску при першому виклику (старт процесу),
    а не при кожному heartbeat: інакше після правки без перезапуску
    показував би код, який не виконується."""
    if _app_sha_cache:
        return _app_sha_cache[0]
    try:
        val = hashlib.sha256(
            Path(__file__).resolve().read_bytes()).hexdigest()[:8]
    except Exception as exc:
        return "unavailable(%s)" % (str(exc) or type(exc).__name__)[:30]
    _app_sha_cache.append(val)
    return val


def _startup_ident():
    """Хвіст рядка "Dictation starting": версія коду, CPU, живлення. Завжди
    (не лише при DIAG=1). Префікс рядка не змінюється."""
    try:
        return (' | app_sha=%s cpu="%s" logical=%s | %s'
                % (_app_sha(), _cpu_name(), os.cpu_count(), _power_short()))
    except Exception:
        return ""


_session_n = [0]


def _session_model():
    """Ідентифікатор моделі для рядків ON/session: id@rev7 для локальної,
    ім'я хмарної моделі інакше."""
    if ENGINE == "local":
        loc = _model_info.get("loc")
        if loc and loc.get("rev"):
            return "%s@%s" % (LOCAL_MODEL, loc["rev"][:7])
        return LOCAL_MODEL + ("@loading" if _local["model"] is None
                              and not _local["error"] else "")
    return {"chat": CHAT_MODEL}.get(ENGINE, STT_MODEL)


def _on_ident():
    """Хвіст рядка "dictation ON": номер сесії, модель, живлення."""
    try:
        return (" | session=%d model=%s | %s"
                % (_session_n[0], _session_model(), _power_short()))
    except Exception:
        return ""


HB_POWER_FULL_EVERY = 12     # повний блок живлення в heartbeat: кожен 12-й (1 хв)


def _hb_power_txt():
    """Блок живлення для heartbeat: повний - при зміні ключа (джерело,
    економія, схема, overlay, пріоритет, тротлінг), у перший heartbeat
    процесу і кожен HB_POWER_FULL_EVERY-й; інакше коротка форма. Рядки
    startup/ON завжди повні (_power_ctx_safe)."""
    try:
        fields, key = _power_fields()
        full = (_dstate["hb_count"] % HB_POWER_FULL_EVERY == 0
                or key != _dstate["hb_pw_key"] or _debug_on())
        _dstate["hb_pw_key"] = key
        if full:
            return _power_ctx(fields)
        return ("pwr src=%s batt=%s saver=%s [short]"
                % (fields["src"], fields["batt"], fields["saver"]))
    except Exception as exc:
        return "pwr unavailable(%s)" % (str(exc) or type(exc).__name__)[:60]


def _diag_power_poll(now):
    """Раз на 5 с (і при вимкненому диктуванні): змінилося живлення, схема,
    режим тротлінгу чи пріоритет - один рядок. Замінює WM_POWERBROADCAST
    (потребував би цикл повідомлень/хук - не додаємо)."""
    if now < _dstate["pw_next"]:
        return
    _dstate["pw_next"] = now + 5.0
    fields, key = _power_fields()
    prev = _dstate["pw_key"]
    _dstate["pw_key"] = key
    if prev is not None and key != prev:
        log("power change: %s -> %s" % (prev, key))
        log("power now: %s" % _power_ctx(fields))


def _diag_decode_done(seq, dur, t0, took, cut_at, cpu0, prev_end, mem0=None):
    """Після розпізнавання фрази: запис етапів для рядка "stages" і, якщо
    розпізнавання > 3 x медіани сесії, рядок "slow decode" з контекстом
    живлення. Не кидає винятків (викликається з потоку розпізнавання)."""
    try:
        sess = list(_stats["took"])      # ця фраза туди ще не додана
        basis, pool = "session", sess
        if len(pool) < SLOW_MIN_SAMPLES:
            basis, pool = "history", list(_took_hist)
        base = (sorted(pool)[len(pool) // 2]
                if len(pool) >= SLOW_MIN_SAMPLES else None)
        slow = base is not None and took > SLOW_DECODE_FACTOR * base
        vs = ("n/a" if base is None else "%.2fs(x%.1f,%s n=%d)"
              % (base, took / max(base, 1e-9), basis, len(pool)))
        cpu = time.process_time() - cpu0
        mem1 = _mem_snap() if mem0 is not None else None
        if mem0 is not None and mem1 is not None:
            pf = "+%d" % (mem1[1] - mem0[1])
            memrange = "ws=%d->%dMB pf=%s" % (mem0[0] // 1048576,
                                              mem1[0] // 1048576, pf)
        else:
            pf = "n/a"
            memrange = "ws=n/a pf=n/a"
        if len(_stage) > 100:
            _stage.clear()
        _stage[seq] = (t0 - cut_at, took, _tl.lock_wait, _tl.run, cut_at,
                       slow, vs, cpu, pf)
        _took_hist.append(took)
        if slow:
            idle = ("n/a(first)" if not prev_end
                    else "%.0fs" % max(0.0, t0 - prev_end))
            log("slow decode: seq=%d decode=%.2fs > %gx median %.2fs (%s "
                "n=%d) phrase=%.1fs idle_before=%s proc_cpu=%.2fs %s "
                "engine=%s | %s"
                % (seq, took, SLOW_DECODE_FACTOR, base, basis, len(pool),
                   dur, idle, cpu, memrange, _last_engine[0],
                   _power_ctx_safe()))
    except Exception:
        pass


def _diag_on_begin():
    """Під _state_lock, ДО відкриття потоку: скинути дані ON, спитати
    пристрій за замовчуванням (ім'я, частота)."""
    global _on, _cb_first
    on = {"base": _ring_w, "cb0": _cb_count, "status0": _cb_status,
          "hb_w": _ring_w, "hb_cb": _cb_count, "hb_status": _cb_status,
          "cb_logged": False, "fs_logged": False, "nocb_warned": False,
          "ev": None, "device": None, "default_sr": None, "dev_index": None,
          "open_dur": None}
    try:
        dev = sd.query_devices(kind="input")
        on["device"] = dev.get("name")
        on["default_sr"] = dev.get("default_samplerate")
        on["dev_index"] = dev.get("index")
        try:
            on["hostapi"] = sd.query_hostapis(dev["hostapi"])["name"]
        except Exception as exc:
            on["hostapi"] = "unavailable(%s)" % (str(exc) or "?")[:40]
    except Exception as exc:
        on["device_err"] = str(exc)
    now = time.time()
    on["t_open0"] = on["hb_t"] = on["ev_t"] = now
    on["hb_next"] = now + HB_EVERY
    _cb_first = 0.0
    _on = on


def _diag_on_log():
    """Після "dictation ON": пристрій, частота, час відкриття потоку."""
    on = _on
    if on.get("device_err"):
        log("ON: input device query failed: %s" % on["device_err"])
    else:
        log("ON: device=%r index=%s hostapi=%s default_sr=%s stream_sr=%d "
            "open=%.3fs"
            % (on["device"], on["dev_index"], on.get("hostapi"),
               on["default_sr"], SAMPLE_RATE, on["open_dur"] or 0.0))
    log("ON: %s" % _power_ctx_safe())
    log("ON: %s" % _mem_txt())


def _diag_stage_line(seq, chars, join_wait, paste_dur, t_end):
    """Додатковий рядок до "phrase ...": етапи і chars=N. Не кидає винятків
    (його викликає paster_worker, де виняток дав би звук помилки)."""
    try:
        ve = _voice_end.pop(seq, None)
        st = _stage.pop(seq, None)
        if st is None:
            return
        qwait, took, lock_wait, run, cut_at, slow, vs, cpu, pf = st
        extra = ""
        if lock_wait is not None and run is not None:
            extra = " (lock_wait=%.2fs run=%.2fs)" % (lock_wait, run)
        log("stages seq=%d chars=%d queue_wait=%.2fs decode=%.2fs%s "
            "join_wait=%.2fs paste=%.2fs end_to_end=%.2fs slow=%d "
            "vs_median=%s cpu=%.2fs pf=%s voice_to_paste=%s"
            % (seq, chars, qwait, took, extra, join_wait, paste_dur,
               t_end - cut_at, int(slow), vs, cpu, pf,
               "-" if ve is None else "%.2fs" % (t_end - ve)))
    except Exception:
        pass


def _mark_request(reason):
    """Безпечно з будь-якого потоку (в т.ч. з потоку клавіатури): без IO."""
    _mark_reasons.append((reason, time.time()))
    _mark_ev.set()


def _mark_hotkey():
    _mark_request("hotkey")


def _auto_mark(kind, detail, now):
    """Авто-мітка з обмеженням ОКРЕМО для кожного виду (не частіше за раз
    на AUTO_MARK_GAP). Придушення не мовчазне: один рядок на вид за вікно."""
    last = _dstate["last_auto"].get(kind, 0.0)
    if now - last < AUTO_MARK_GAP:
        if now - _dstate["sup_log"].get(kind, 0.0) >= AUTO_MARK_GAP:
            _dstate["sup_log"][kind] = now
            log("auto-mark suppressed: %s (limit, last auto-mark %.0f s ago)"
                % (kind, now - last))
        return
    _dstate["last_auto"][kind] = now
    _dstate["sup_log"].pop(kind, None)
    log("anomaly: %s" % detail)
    _mark_request("auto:" + kind)


def _diag_heartbeat(now, on):
    w = _ring_w
    seg, _first = _ring_read(on["hb_w"], w)
    dt = max(1e-6, now - on["hb_t"])
    cps = (_cb_count - on["hb_cb"]) / dt
    status = _cb_status - on["hb_status"]
    on["hb_w"], on["hb_t"] = w, now
    on["hb_cb"], on["hb_status"] = _cb_count, _cb_status
    thr = _gate["thr"]
    floor = _gate["floor"]
    sig = _sig_stats(seg)
    if sig is None:
        sigtxt = "no-audio"
    else:
        dc, rms, peak, zero = sig
        br = _block_ac_rms(seg, BLOCK)
        sp = br[br > (thr if thr else ABS_FLOOR)]
        sp_rms = float(np.sqrt(np.mean(sp * sp))) if sp.size else 0.0
        sigtxt = ("rms_ac=%.4f speech_rms=%.4f(%dblk) peak=%.3f dc=%+.4f "
                  "zero=%.2f" % (rms, sp_rms, sp.size, peak, dc, zero))
        if DIAG_ENVELOPE or _debug_on():
            _envelope_write(now, seg)
    pend = _oldest_age(_pending.values(), now)
    dec = _oldest_age(_decoding.values(), now)
    paste_t0 = _prog["paste_t0"]
    ms = _mem_snap()
    memtxt = _mem_txt(ms, _dstate["hb_pf"])
    if ms is not None:
        _dstate["hb_pf"] = ms[1]
    line = ("hb: cb/s=%.1f status=%d | %s | floor=%s thr=%s gate=%s | "
            "q audio=%d tx=%d out=%d pending=%d oldest_pending=%.1fs "
            "decoding=%.1fs paste=%s | age cb=%s seg=%s disp=%s dec_end=%s "
            "paste_end=%s | logfail=%d diagerr=%d/%d | %s | %s"
            % (cps, status, sigtxt,
               "-" if floor is None else "%.5f" % floor,
               "-" if thr is None else "%.5f" % thr,
               "speaking" if _gate["speaking"] else "closed",
               _audio_q.qsize(), _tx_q.qsize(), _out_q.qsize(),
               len(_pending), pend, dec,
               "-" if not paste_t0 else "%.1fs" % (now - paste_t0),
               _age(_cb_last, now), _age(_gate["t"], now),
               _age(_prog["disp"], now), _age(_prog["dec_end"], now),
               _age(_prog["paste_end"], now), _log_fail[0], _cb_err,
               _dstate["tick_err"], memtxt, _hb_power_txt()))
    _dstate["last_hb"] = line
    _dstate["hb_count"] += 1
    log(line)


def _envelope_write(now, seg):
    """Одне значення (дБ, RMS без DC) на 100 мс, рядок на heartbeat."""
    try:
        br = _block_ac_rms(seg, SAMPLE_RATE // 10)
        if br.size == 0:
            return
        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.fromtimestamp(now)
        name = "envelope-%s.log" % stamp.strftime("%Y-%m-%d")
        with open(LOGS_DIR / name, "a", encoding="utf-8") as fh:
            fh.write("%s n=%d db: %s\n" % (
                stamp.strftime("%H:%M:%S"), br.size,
                " ".join(str(_db(v)) for v in br)))
    except Exception:
        _log_fail[0] += 1


def _diag_anomalies(now, on):
    w = _ring_w
    sr = SAMPLE_RATE
    have = w - on["base"]
    # Кільце "свіже", лише якщо callback ще йдуть: інакше вікно заморожене
    # на останніх секундах, і детектори 1-2 дали б хибну мітку (для цього
    # випадку є детектор 0 "callbacks stopped").
    fresh = bool(_cb_last) and now - _cb_last <= 1.0
    # 1. гучний звук вище порога 2+ с, а фрази немає
    thr = _gate["thr"]
    events = _seq[0] + _stats["drop"]       # прийняті + відкинуті сегментом
    if events != on["ev"]:
        on["ev"], on["ev_t"] = events, now
    if fresh and thr and have >= 2 * sr:
        seg, _f = _ring_read(w - 2 * sr, w)
        br = _block_ac_rms(seg, sr // 10)
        loud = br.size >= 20 and float(np.mean(br > thr)) >= 0.8
        gate_closed = (not _gate["speaking"]) or (now - _gate["t"] > 2.0)
        if loud and gate_closed and now - on["ev_t"] >= 2.0:
            _auto_mark("loud-no-phrase",
                       "loud audio above the gate for >2 s, no phrase "
                       "(thr=%.5f)" % thr, now)
    # 2. більше 80% нульових семплів протягом 3 с
    if fresh and have >= 3 * sr:
        seg, _f = _ring_read(w - 3 * sr, w)
        if seg.size and np.count_nonzero(seg == 0) / seg.size > 0.8:
            _auto_mark("zeros", ">80% zero samples for 3 s", now)
    # 3. розпізнавання триває довше 8 с
    dec = _oldest_age(_decoding.values(), now)
    if dec > 8.0:
        _auto_mark("slow-decode", "a decode has been running %.1f s" % dec,
                   now)


def _diag_trigger():
    """trigger-файл state/mark.trigger: чекаємо і коли диктування вимкнене."""
    try:
        st = os.stat(TRIGGER_FILE)
    except FileNotFoundError:
        _dstate["trig"] = None
        return
    key = (st.st_mtime_ns, st.st_size)
    if key != _dstate["trig"]:
        _dstate["trig"] = key
        _mark_request("trigger-file")
    try:
        os.remove(TRIGGER_FILE)
    except OSError:
        pass                # зайнятий - key вже врахований, повтору не буде


def _diag_lock_watch(now):
    """Спостереження зі сторони: _state_lock тримають довго (відкриття
    PortAudio-потоку зависло?) і "stream open pending N s". Роздільна
    здатність - один тік (0.5 с)."""
    if not _state_lock.locked():
        _dstate["lock_seen"] = None
        _dstate["lock_next"] = _dstate["open_next"] = 0.0
        return
    if _dstate["lock_seen"] is None:
        _dstate["lock_seen"] = now
    age = now - _dstate["lock_seen"]
    if age > 5.0 and now >= _dstate["lock_next"]:
        _dstate["lock_next"] = now + 30.0
        log("WARNING _state_lock held for %.1fs+ (a toggle may be stuck in "
            "stream open/close; mark to capture stacks)" % age)
    on = _on
    if (on and not _active and on.get("open_dur") is None
            and "t_open0" in on and now - on["t_open0"] > 3.0
            and now >= _dstate["open_next"]):
        _dstate["open_next"] = now + 5.0
        log("WARNING ON: stream open pending %.1fs (state lock held)"
            % (now - on["t_open0"]))


def _diag_on_checks(now, on):
    if not on["cb_logged"]:
        if _cb_first:
            on["cb_logged"] = True
            log("ON: first audio callback %.3fs after open started"
                % (_cb_first - on["t_open0"]))
        elif now - on["t_open0"] > 3.0 and not on["nocb_warned"]:
            on["nocb_warned"] = True
            log("WARNING ON: no audio callback %.1fs after the stream "
                "was opened" % (now - on["t_open0"]))
            _auto_mark("no-callbacks", "no audio callback %.1f s after the "
                       "stream was opened" % (now - on["t_open0"]), now)
    if not on["fs_logged"] and _ring_w - on["base"] >= SAMPLE_RATE:
        on["fs_logged"] = True
        seg, _f = _ring_read(on["base"], on["base"] + SAMPLE_RATE)
        sig = _sig_stats(seg)
        if sig:
            log("ON: first 1.0s zero=%.2f dc=%+.4f ac_rms=%.4f peak=%.3f"
                % (sig[3], sig[0], sig[1], sig[2]))


def _diag_cb_watch(now, on):
    """Детектор 0: callback не приходять >2 с, поки диктування ON - ознака
    "живий, але глухий" (потік помер або пристрій змінився). Рядок у лог
    без обмеження частоти: на початок епізоду, раз на 30 с поки триває, і
    коли callback повернулися; авто-мітка - з лімітом виду."""
    if not _cb_first:
        return
    age = now - _cb_last
    if age > 2.0:
        if _dstate["cb_stalled"] is None:
            _dstate["cb_stalled"] = now - age
            _dstate["cb_next_log"] = now + 30.0
            log("WARNING callbacks stopped: no audio callback for %.1fs "
                "while dictation is ON" % age)
            _auto_mark("callbacks-stopped",
                       "no audio callback for %.1f s while ON" % age, now)
        elif now >= _dstate["cb_next_log"]:
            _dstate["cb_next_log"] = now + 30.0
            log("WARNING callbacks still stopped: %.0fs without audio "
                "callbacks" % age)
    elif _dstate["cb_stalled"] is not None:
        log("callbacks resumed after %.1fs" % (now - _dstate["cb_stalled"]))
        _dstate["cb_stalled"] = None


def _diag_guard(fn, *args):
    """Кожна частина тіку незалежна: збій одного не вимикає решту."""
    try:
        fn(*args)
    except Exception as exc:
        _diag_tick_error(exc)


def _diag_tick():
    """Раз на ~0.5 с з власного потоку diag-tick. Не з callback, не з
    сегментера і не з idle_watchdog: повільний запис у лог не затримує
    автовимкнення."""
    now = time.time()
    # Тік зазвичай раз на 0.5 с. Довга пауза = сон/відновлення системи або
    # завислий процес (повідомлень WM_POWERBROADCAST не ловимо).
    last = _dstate["last_tick"]
    _dstate["last_tick"] = now
    if last and now - last > 5.0:
        log("gap: diag tick did not run for %.1fs (system sleep/resume "
            "or a stalled process) | %s" % (now - last, _power_ctx_safe()))
    _diag_guard(_diag_power_poll, now)
    _diag_guard(_diag_trigger)
    _diag_guard(_diag_lock_watch, now)
    if not _active or not _on:
        _dstate["cb_stalled"] = None
        return
    on = _on
    _diag_guard(_diag_on_checks, now, on)
    _diag_guard(_diag_cb_watch, now, on)
    if now >= on["hb_next"]:
        on["hb_next"] = now + HB_EVERY
        _diag_guard(_diag_heartbeat, now, on)
    _diag_guard(_diag_anomalies, now, on)


def _diag_loop():
    while True:
        time.sleep(0.5)
        try:
            _diag_tick()
        except Exception as exc:
            _diag_tick_error(exc)


def _diag_tick_error(exc):
    _dstate["tick_err"] += 1
    if _dstate["tick_err"] <= 3:
        log("WARNING diagnostics tick failed: %s" % exc)
        log(traceback.format_exc().rstrip())


def _all_stacks():
    names = {t.ident: t.name for t in threading.enumerate()}
    out = []
    for ident, frame in sys._current_frames().items():
        out.append("--- thread %s (id %s) ---\n%s"
                   % (names.get(ident, "?"), ident,
                      "".join(traceback.format_stack(frame))))
    return "\n".join(out)


def _diag_state_dict(reasons, now):
    on = dict(_on)
    stage_ages = {k: (round(now - v, 2) if v else None)
                  for k, v in (("callback", _cb_last),
                               ("segmenter", _gate["t"]),
                               ("dispatch", _prog["disp"]),
                               ("decode_start", _prog["dec_start"]),
                               ("decode_end", _prog["dec_end"]),
                               ("paste_start", _prog["paste_t0"]),
                               ("paste_end", _prog["paste_end"]))}
    return {
        "reasons": [r for r, _t in reasons],
        "time": datetime.fromtimestamp(now).isoformat(timespec="seconds"),
        "pid": os.getpid(), "active": _active,
        "callbacks": _cb_count, "callback_status_flags": _cb_status,
        "callback_diag_errors": _cb_err,
        "ring_total_samples": _ring_w, "ring_sample_rate": SAMPLE_RATE,
        "since_last_callback_s": (round(now - _cb_last, 2)
                                  if _cb_last else None),
        "queues": {"audio": _audio_q.qsize(), "tx": _tx_q.qsize(),
                   "out": _out_q.qsize(), "pending_futures": len(_pending)},
        "oldest_pending_age_s": round(_oldest_age(_pending.values(), now), 2),
        "decode_in_progress_age_s": round(
            _oldest_age(_decoding.values(), now), 2),
        "paste_in_progress": (_pasting.is_set()),
        "paste_age_s": (round(now - _prog["paste_t0"], 2)
                        if _prog["paste_t0"] else None),
        "stage_ages_s": stage_ages,
        "gate": dict(_gate), "on": on, "last_heartbeat": _dstate["last_hb"],
        "power": _power_ctx_safe(), "memory": _mem_txt(),
        "phrase_seq": _seq[0], "session_stats_ok_drop": [
            _stats["ok"], _stats["drop"]],
        "log_write_failures": _log_fail[0],
        "marks_written": _marks_written[0],
        "settings": {k: globals().get(k) for k in _SETTINGS_SHOWN},
        "threads": [{"name": t.name, "alive": t.is_alive(),
                     "daemon": t.daemon} for t in threading.enumerate()],
    }


def _mark_after(d, w0):
    """Окремий потік: чекає, поки в кільці з'являться MARK_AFTER с звуку
    після мітки (w0 = кінець знімка), і пише їх у <мітка>/audio_after.wav.
    Якщо диктування вимкнули раніше, пише те, що встигло."""
    need = int(MARK_AFTER * SAMPLE_RATE)
    deadline = time.time() + MARK_AFTER + 3.0
    try:
        while _ring_w - w0 < need and _active and time.time() < deadline:
            time.sleep(0.2)
        seg, _first = _ring_read(w0, min(_ring_w, w0 + need))
        if seg.size < SAMPLE_RATE:
            log("mark: after-audio skipped (only %.1fs captured)"
                % (seg.size / float(SAMPLE_RATE)))
            return
        with wave.open(str(d / "audio_after.wav"), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SAMPLE_RATE)
            wf.writeframes(seg.tobytes())
        log("mark: after-audio %.1fs -> logs/marks/%s/audio_after.wav"
            % (seg.size / float(SAMPLE_RATE), d.name))
    except Exception as exc:
        log("WARNING mark after-audio failed: %s" % exc)


def _write_mark(reasons):
    """Потік-писар. Спочатку знімок кільця (щоб він був ближче до моменту),
    потім усе інше. Каталог: logs/marks/<ГГГГ-ММ-ДД_ГГ-ХХ-СС>[_auto]/.
    Звук (audio.wav) пишеться лише коли диктування ON (інакше в кільці
    лишився б старий хвіст попереднього ON) і, для авто-міток, лише при
    AUTO_MARK_AUDIO=1. Помилка запису прибирає недописаний каталог."""
    manual = any(not r.startswith("auto:") for r, _t in reasons)
    if not _active:
        audio_note = "dictation OFF"
    elif not manual and not AUTO_MARK_AUDIO:
        audio_note = "auto-mark, AUTO_MARK_AUDIO=0"
    else:
        audio_note = ""
    snap = None
    if not audio_note:
        # на один блок від найстарішого краю: там запис callback міг бути
        # в польоті під час копіювання
        w_end = _ring_w
        snap, _first = _ring_read(
            max(w_end - RING_N + BLOCK, _on.get("base", 0)), w_end)
    now = time.time()
    state = _diag_state_dict(reasons, now)
    state["kind"] = "manual" if manual else "auto"
    state["audio"] = ("written" if snap is not None
                      else "not written (%s)" % audio_note)
    state["audio_age_s"] = (round(now - _cb_last, 2) if _cb_last else None)
    stacks = _all_stacks()
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(reasons[0][1]))
    d = MARKS_DIR / (stamp if manual else stamp + "_auto")
    root, n = d, 1
    while d.exists():
        n += 1
        d = Path("%s_%d" % (root, n))
    try:
        d.mkdir(parents=True)
        if snap is not None:
            with wave.open(str(d / "audio.wav"), "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(SAMPLE_RATE)
                wf.writeframes(snap.tobytes())
        state["audio_seconds"] = (round(snap.size / float(SAMPLE_RATE), 2)
                                  if snap is not None else 0.0)
        (d / "state.json").write_text(
            json.dumps(state, indent=1, ensure_ascii=False, default=str),
            encoding="utf-8")
        (d / "stacks.txt").write_text(stacks, encoding="utf-8")
    except Exception:
        shutil.rmtree(d, ignore_errors=True)    # без недописаних каталогів
        raise
    _marks_written[0] += 1
    if snap is not None and manual and MARK_AFTER > 0:
        threading.Thread(target=_mark_after, args=(d, w_end),
                         name="mark-after", daemon=True).start()
    try:
        _dstate["last_mark"] = (d.name, state["kind"], now)
    except Exception:
        pass
    log("mark: %s -> logs/marks/%s (%s)"
        % (",".join(r for r, _t in reasons), d.name,
           ("audio %.1fs" % (snap.size / float(SAMPLE_RATE)))
           if snap is not None
           else "no audio: %s, state and stacks only" % audio_note))
    try:
        _prune_marks()
    except Exception as exc:
        log("WARNING mark prune failed: %s" % exc)


def _prune_marks():
    """Ротація: ручні мітки - MARK_KEEP найновіших, авто-мітки (_auto) -
    AUTO_MARK_KEEP найновіших, окремо; старші за MARK_DAYS прибираються.
    Чіпає лише каталоги з іменем-міткою часу в logs/marks/."""
    if MARKS_DIR.is_dir():
        dirs = sorted(p for p in MARKS_DIR.iterdir()
                      if p.is_dir() and _MARK_RX.match(p.name))
        cutoff = time.time() - MARK_DAYS * 86400.0
        keep = {"manual": [], "auto": []}
        for p in dirs:
            try:
                old = MARK_DAYS > 0 and p.stat().st_mtime < cutoff
            except OSError:
                continue
            if old:
                shutil.rmtree(p, ignore_errors=True)
            else:
                keep["auto" if "_auto" in p.name else "manual"].append(p)
        for kind, budget in (("manual", MARK_KEEP), ("auto", AUTO_MARK_KEEP)):
            for p in keep[kind][:max(0, len(keep[kind]) - budget)]:
                shutil.rmtree(p, ignore_errors=True)
    if LOGS_DIR.is_dir() and MARK_DAYS > 0:
        cutoff = time.time() - MARK_DAYS * 86400.0
        for p in LOGS_DIR.glob("envelope-*.log"):
            try:
                if p.stat().st_mtime < cutoff:
                    p.unlink()
            except OSError:
                pass


def _mark_worker():
    try:
        _prune_marks()
    except Exception as exc:
        log("WARNING mark prune failed: %s" % exc)
    while True:
        _mark_ev.wait()
        _mark_ev.clear()
        reasons = []
        while True:
            try:
                reasons.append(_mark_reasons.popleft())
            except IndexError:
                break
        if not reasons:
            continue
        cls = ("manual" if any(not r.startswith("auto:") for r, _t in reasons)
               else "auto")
        if time.time() - _mark_last[cls] < 3.0:
            # повтор клавіші / дубль джерел: один дамп. Авто-мітка не
            # з'їдає вікно ручної і навпаки.
            log("mark: repeated %s request within 3 s ignored" % cls)
            continue
        try:
            _write_mark(reasons)
        except Exception as exc:
            log("ERROR mark failed (partial directory removed): %s" % exc)
            log(traceback.format_exc().rstrip())
        finally:
            _mark_last[cls] = time.time()    # і при збої: без шторму повторів


def _excepthook(tp, val, tb):
    if issubclass(tp, KeyboardInterrupt):
        try:
            sys.__excepthook__(tp, val, tb)     # під pythonw stderr = None
        except Exception:
            pass
        return
    log("ERROR uncaught exception: %s"
        % "".join(traceback.format_exception(tp, val, tb)).rstrip())


def _thread_excepthook(args):
    if args.exc_type is SystemExit:
        return
    name = args.thread.name if args.thread else "?"
    log("ERROR uncaught exception in thread %s: %s" % (
        name, "".join(traceback.format_exception(
            args.exc_type, args.exc_value, args.exc_traceback)).rstrip()))


def _diag_startup():
    """Після перевірки єдиного екземпляра: каталоги, faulthandler у справжній
    файл (відкритий назавжди), excepthook'и, банер, потік-писар міток."""
    global _fh_file
    if not DIAG:
        return
    for d in (MARKS_DIR, STATE_DIR):
        try:
            d.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            log("WARNING diagnostics dir %s: %s" % (d, exc))
    try:
        _fh_file = open(LOGS_DIR / "faulthandler.log", "a", encoding="utf-8")
        _fh_file.write("--- %s pid=%d start ---\n"
                       % (datetime.now().isoformat(timespec="seconds"),
                          os.getpid()))
        _fh_file.flush()
        faulthandler.enable(file=_fh_file, all_threads=True)
    except Exception as exc:
        log("WARNING faulthandler: %s" % exc)
    sys.excepthook = _excepthook
    threading.excepthook = _thread_excepthook
    log("startup: date=%s pid=%d ppid=%d exe=%s python=%s"
        % (datetime.now().isoformat(timespec="seconds"), os.getpid(),
           os.getppid(), sys.executable, sys.version.split()[0]))
    log("diagnostics: heartbeat=%.0fs ring=%ds envelope=%d mark_hotkey=%r "
        "mark_keep=%d auto_mark_keep=%d auto_mark_audio=%d mark_days=%g "
        "logs=%s"
        % (HB_EVERY, RING_N // SAMPLE_RATE, int(DIAG_ENVELOPE),
           MARK_HOTKEY, MARK_KEEP, AUTO_MARK_KEEP, int(AUTO_MARK_AUDIO),
           MARK_DAYS, LOGS_DIR))
    log("startup: %s" % _power_ctx_safe())
    threading.Thread(target=_mark_worker, name="mark-writer",
                     daemon=True).start()
    # власний потік: повільний запис у лог / збій діагностики не торкається
    # idle_watchdog (автовимкнення мікрофона)
    threading.Thread(target=_diag_loop, name="diag-tick",
                     daemon=True).start()


# --- tray status file: writer thread "ctl" (Phase A of the tray) -----------
# Writes state/heartbeat.json every STATUS_PERIOD s and at once when active /
# phase / engine state / marks / error changes. Own daemon thread: it must not
# run inside idle_watchdog (microphone auto-off) or diag-tick (DIAG only, IO and
# power probes). Reads globals lock-free (GIL); never takes _state_lock.
_hb_seq = [0]
_hb_fail = [0]
_ctime_cache = []


def _note_err(kind):
    try:
        _last_err["kind"] = kind
        _last_err["t"] = time.time()
    except Exception:
        pass


def _proc_ctime():
    """Creation time of this process (FILETIME, 100 ns since 1601) or None.
    Private WinDLL with prototypes: the shared windll objects stay untouched."""
    try:
        from ctypes import wintypes

        class _FT(ctypes.Structure):
            _fields_ = [("lo", wintypes.DWORD), ("hi", wintypes.DWORD)]

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.GetProcessTimes.restype = wintypes.BOOL
        k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + \
            [ctypes.POINTER(_FT)] * 4
        c, e, k, u = _FT(), _FT(), _FT(), _FT()
        if not k32.GetProcessTimes(k32.GetCurrentProcess(), ctypes.byref(c),
                                   ctypes.byref(e), ctypes.byref(k),
                                   ctypes.byref(u)):
            return None
        return (int(c.hi) << 32) | int(c.lo)
    except Exception:
        return None


def _hb_part(fn):
    try:
        return fn()
    except Exception:
        return None


def _hb_age(t, now):
    return round(now - t, 2) if t else None


def _hb_engine():
    err = _local["error"]
    if ENGINE == "local":
        if _local["model"] is not None:
            st = "ready"
        elif isinstance(err, _ModelMissing):
            st = "missing"
        elif err:
            st = "failed"
        else:
            st = "loading"
        mid = LOCAL_MODEL
    else:
        st = "cloud"
        mid = {"chat": CHAT_MODEL}.get(ENGINE, STT_MODEL)
    loc = _model_info.get("loc") or {}
    return {"kind": ENGINE, "id": mid, "quant": LOCAL_QUANT,
            "rev": (loc.get("rev") or "")[:7] or None, "state": st,
            "error": (str(err)[:200] if err and ENGINE == "local" else None),
            "source": _model_source(), "fallback": bool(LOCAL_FALLBACK)}


def _hb_audio(now):
    cb_age = (round(now - _cb_last, 2)
              if (_active and DIAG and _cb_first) else None)
    return {"cb_age_s": cb_age,
            "cb_stalled_s": cb_age if (cb_age is not None and cb_age > 2.0)
            else None,
            "no_cb_after_open": bool(
                _active and DIAG and not _cb_first
                and now - _on.get("t_open0", now) > 3.0)}


def _hb_stages(now, cb_age):
    return {"segmenter": _hb_age(_gate["t"], now),
            "dispatch": _hb_age(_prog["disp"], now),
            "decode_start": _hb_age(_prog["dec_start"], now),
            "decode_end": _hb_age(_prog["dec_end"], now),
            "paste_start": _hb_age(_prog["paste_t0"], now),
            "paste_end": _hb_age(_prog["paste_end"], now),
            "watchdog": _hb_age(_wd_tick[0], now),
            "diag_tick": _hb_age(_dstate.get("last_tick"), now),
            "callback": cb_age}


def _hb_threads():
    names = [t.name for t in threading.enumerate()]

    def has(target):
        return any(n.endswith("(%s)" % target) for n in names)

    return {"segmenter": has("segmenter_worker"),
            "dispatcher": has("dispatcher_worker"),
            "paster": has("paster_worker"),
            "watchdog": has("idle_watchdog"),
            "diag_tick": ("diag-tick" in names) if DIAG else None,
            "mark_writer": ("mark-writer" in names) if DIAG else None,
            "ctl": "ctl" in names}


def _hb_marks(now):
    lm = _dstate.get("last_mark")
    return {"written": _marks_written[0],
            "last": lm[0] if lm else None,
            "last_kind": lm[1] if lm else None,
            "last_age_s": round(now - lm[2], 1) if lm else None}


def _hb_dict(now):
    """The status object (pure: reads globals, returns a dict, no IO).
    Each sub-block is isolated: a failing probe gives null for that key."""
    if not _ctime_cache:
        _ctime_cache.append(_proc_ctime())
    audio = _hb_part(lambda: _hb_audio(now))
    cb_age = audio["cb_age_s"] if audio else None
    err = _last_err
    return {
        "v": 1, "caps": ["cmd1"], "acks": list(_cmd_acks),
        "seq": _hb_seq[0], "ts": round(now, 3),
        "period_s": STATUS_PERIOD,
        "pid": os.getpid(), "ppid": os.getppid(), "ctime": _ctime_cache[0],
        "exe": sys.executable, "app_sha": _hb_part(_app_sha),
        "launcher": _launcher, "phase": _phase[0],
        "active": bool(_active), "stream": _stream is not None,
        "state_lock_held": _hb_part(_state_lock.locked),
        "engine": _hb_part(_hb_engine),
        "diag": {"on": bool(DIAG), "envelope": bool(DIAG_ENVELOPE)},
        "debug": _debug_status(now),
        "audio": audio,
        "stages": _hb_part(lambda: _hb_stages(now, cb_age)),
        "threads": _hb_part(_hb_threads),
        "pipeline": _hb_part(lambda: {
            "pending": len(_pending),
            "decoding_s": round(_oldest_age(_decoding.values(), now), 2),
            "pasting": _pasting.is_set(),
            "idle_left_s": (round(IDLE_OFF - (now - _last_voice[0]), 1)
                            if (_active and IDLE_OFF > 0) else None),
            "session": _session_n[0], "phrases": _seq[0]}),
        "hook_age_s": _hb_age(_hook_last[0], now),
        "hotkeys": _hb_part(lambda: {k: (list(v) if isinstance(v, list) else v)
                                     for k, v in _hotkeys.items()}),
        "forced_lang": _forced_lang[0] or "",
        "error": {"kind": err["kind"],
                  "age_s": (round(now - err["t"], 1)
                            if err["kind"] else None)},
        "marks": _hb_part(lambda: _hb_marks(now)),
        "log_fail": _log_fail[0], "hb_fail": _hb_fail[0],
    }


def _hb_path():
    # follows STATE_DIR (tests redirect it); HEARTBEAT_FILE is the real name
    return (HEARTBEAT_FILE if HEARTBEAT_FILE.parent == STATE_DIR
            else STATE_DIR / HEARTBEAT_FILE.name)


def _hb_write(d):
    """tmp + os.replace; two retries after 50 ms; raises OSError after that
    (the caller counts it). ensure_ascii=True: a lone surrogate in a path or
    error text can never break the write."""
    data = json.dumps(d, ensure_ascii=True, separators=(",", ":"))
    last = None
    for attempt in range(3):
        try:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            f = _hb_path()
            tmp = f.with_name(f.name + ".tmp")
            tmp.write_text(data, encoding="utf-8")
            os.replace(tmp, f)
            return
        except OSError as exc:
            last = exc
            if attempt < 2:
                time.sleep(0.05)
    raise last


def _hb_fail_note(exc):
    _hb_fail[0] += 1
    n = _hb_fail[0]
    if n == 1 or n % 100 == 0:
        try:
            log("WARNING heartbeat write failed (n=%d): %s" % (n, exc))
        except Exception:
            pass


def _ctl_loop():
    if _STATUS_PERIOD_BAD is not None:
        log("WARNING STATUS_PERIOD=%r invalid (0.5..30) - using 2" % (
            _STATUS_PERIOD_BAD,))
    log("status file: %s every %.1f s (thread ctl)" % (_hb_path(),
                                                      STATUS_PERIOD))
    last_w, last_key = 0.0, None
    while True:
        time.sleep(0.5)
        try:
            now = time.time()
            eng = _hb_part(_hb_engine)
            key = (_active, _phase[0], eng and eng["state"],
                   _marks_written[0], _last_err["kind"], len(_cmd_acks))
            if now - last_w < STATUS_PERIOD and key == last_key:
                continue
            last_w, last_key = now, key
            _hb_seq[0] += 1
            _hb_write(_hb_dict(now))
        except Exception as exc:
            _hb_fail_note(exc)


# ------------------------------------------------------- command channel ---
# Debug (spec 2.4, B6): the core owns the 15-minute expiry. _debug_until:
# None = off, float('inf') = until off, else a time.time() deadline.
_debug_until = [None]
_debug_source = [None]


def _debug_on(now=None):
    """True when the tray debug level is on (needs DIAG; the envelope and
    power code only run under DIAG). Reads the deadline, so expiry is exact."""
    until = _debug_until[0]
    if until is None or not DIAG:
        return False
    return (now or time.time()) < until


def _debug_expire(now):
    until = _debug_until[0]
    if commands.debug_expired(until, now):
        _debug_until[0] = None
        _debug_source[0] = None
        log("debug level: off (expired after 15 min)")


def _debug_status(now):
    until = _debug_until[0]
    if until is None or not DIAG:
        return {"on": False, "source": None, "hold": False, "left_s": None}
    hold = until == float("inf")
    return {"on": True, "source": _debug_source[0], "hold": hold,
            "left_s": None if hold else max(0, int(until - now))}

# Трей фаза B (commands.py): команди з state/cmd/*.json, підтвердження
# (acks) у state/heartbeat.json. Окремий потік ctl-cmd; ctl його не чекає.
_cmd_acks = []
CMD_DIR = STATE_DIR / "cmd"


def _cmd_quit():
    """Кооперативний вихід: зупинити диктування, дочекатися черги до 4 с,
    потім вийти. Жорсткий таймер 8 с ставиться першим (spec B9)."""
    t = threading.Timer(8.0, os._exit, (0,))
    t.daemon = True
    t.start()
    _phase[0] = "exiting"
    log("exit: tray quit (pending=%d)" % len(_pending))
    try:
        stop_dictation()
    except Exception as exc:
        log("ctl-quit: stop failed: %s" % exc)
    deadline = time.time() + 4.0
    while (_pending or _pasting.is_set()) and time.time() < deadline:
        time.sleep(0.1)
    if _pending:
        log("exit: tray quit dropped pending=%d" % len(_pending))
    os._exit(0)


def _cmd_execute(cmd):
    """(result, reason) for a valid command. Runs on the ctl-cmd thread; the
    dictation start/stop run on their own threads (they take _state_lock)."""
    action = cmd["action"]
    if action == "dictation":
        want = cmd["value"] == "on"
        if want == bool(_active):
            return "noop", None
        target = start_dictation if want else stop_dictation
        threading.Thread(target=target, name="ctl-run", daemon=True).start()
        return "ok", None
    if action == "mark":
        if not DIAG:
            return "rejected", "no_diag"
        _mark_request("tray")
        return "ok", None
    if action == "debug":
        if not DIAG:
            return "rejected", "no_diag"
        now = time.time()
        if cmd["value"] == "off":
            _debug_until[0] = None
            _debug_source[0] = None
            log("debug level: off (by tray)")
            return "ok", None
        minutes = cmd.get("minutes", 15)
        if minutes == 0:
            _debug_until[0] = float("inf")
            when = "until off"
        else:
            _debug_until[0] = now + minutes * 60
            when = "%d min" % minutes
        _debug_source[0] = "tray"
        log("debug level: on (%s, by tray)" % when)
        return "ok", None
    if action == "quit":
        _hb_write(_hb_dict(time.time()))      # ack reaches the tray before exit
        threading.Thread(target=_cmd_quit, name="ctl-quit", daemon=True).start()
        return "ok", None
    return "rejected", "unknown"


def _cmd_loop():
    """Читає state/cmd раз на 0.5 с. Перший прохід: видалити залишки старих
    команд (spec B1). Кожна команда: перевірка, виконання, підтвердження,
    видалення файлу. Помилка однієї команди не зупиняє цикл."""
    try:
        CMD_DIR.mkdir(parents=True, exist_ok=True)
        n = commands.purge(str(CMD_DIR))
        if n:
            log("ctl: purged %d stale command file(s)" % n)
    except Exception as exc:
        log("WARNING ctl-cmd start: %s" % exc)
    done = []
    my_ctime = _proc_ctime()
    while True:
        time.sleep(0.5)
        try:
            _debug_expire(time.time())
            for path in commands.pending(str(CMD_DIR)):
                now = time.time()
                data, cid = commands.read_command(path)
                if cid in done:
                    os.remove(path)               # executed earlier, delete failed
                    continue
                action = data.get("action") if isinstance(data, dict) else None
                if data is None:
                    result, reason = "rejected", "bad"
                else:
                    result, reason = commands.check(data, os.getpid(), my_ctime, now)
                if result is None:
                    result, reason = _cmd_execute(data)
                _cmd_acks[:] = commands.ack(_cmd_acks, cid, action, result, reason, now)
                done.append(cid)
                del done[:-64]
                if result != "ok" or action == "quit":
                    log("ctl: cmd %s %s -> %s%s" % (cid, action, result,
                                                    " (%s)" % reason if reason else ""))
                os.remove(path)
        except Exception as exc:
            log("WARNING ctl-cmd: %s" % exc)


def join_previous(text):
    """Прибираємо крапку в кінці і робимо наступне слово малою літерою -
    бо це продовження думки, а не нове речення. Крапка з комою, знаки
    питання й оклику лишаються: вони змістовні."""
    text = text.rstrip()
    if text.endswith((".", "…")) and not text.endswith(("...", "!.", "?.")):
        text = text[:-1].rstrip()
    return text


def lower_first(text):
    """'Ми можемо' -> 'ми можемо', але 'Victron' і 'MPPT' не чіпаємо."""
    m = re.match(r"^(\w+)", text, re.UNICODE)
    if not m:
        return text
    word = m.group(1)
    if not word[0].isupper() or not word[1:].islower():
        return text
    if not re.match(r"^[А-Яа-яІіЇїЄєҐґЁё]", word):
        return text
    return word[0].lower() + text[1:]


def _do_transcribe(item):
    audio, dur, peak, voiced_sec, seq, cut_at = item
    gain = min(TARGET_PEAK / peak, MAX_GAIN) if peak > 0 else 1.0
    loud = np.clip(audio * gain, -1.0, 1.0)
    data = wav_bytes(loud)
    t0 = time.time()
    _tl.lock_wait = _tl.run = None
    _decoding[seq] = t0
    prev_end = _prog["dec_end"]     # діагностика: коли закінчилось попереднє
    cpu0 = time.process_time()      # діагностика: CPU процесу до розпізнавання
    mem0 = _mem_snap() if DIAG else None    # діагностика: working set / faults
    _prog["dec_start"] = t0
    try:
        text = transcribe(data)
    finally:
        _decoding.pop(seq, None)
        _prog["dec_end"] = time.time()
    took = time.time() - t0
    log("phrase %.1fs peak=%.4f gain=x%.1f %s=%.2fs lang=%s -> %s"
        % (dur, peak, gain, _last_engine[0], took, _last_lang[0],
           text or "(empty)"))
    if DIAG:
        _diag_decode_done(seq, dur, t0, took, cut_at, cpu0, prev_end, mem0)
    _stats["ok"] += 1
    _stats["took"].append(took)
    _stats["peak"].append(peak)
    _peak_ref[0] = 0.9 * _peak_ref[0] + 0.1 * peak
    # Мікрофон став тихим - попередити вголос, а не мовчки гризти слова.
    # Один раз за сесію: 13.09 з порогом 0.05 попередження сипалося щохвилини,
    # хоча розпізнавання йшло нормально. Нормальний пік цього мікрофона на
    # 100% рівня входу - 0.03-0.08; справжня біда починається нижче 0.03.
    if peak < 0.03:
        _quiet_run[0] += 1
        if _quiet_run[0] == 3:
            log("WARNING: mic level is low (peak %.4f) - check Windows "
                "input volume for the microphone" % peak)
            ui("show", _T("core.quiet_mic"), True)
    elif _quiet_run[0] < 3:
        _quiet_run[0] = 0
    if text and is_filler(text, dur, peak):
        log("drop: filler hallucination %r (%.1fs peak=%.4f)"
            % (text, dur, peak))
        return None, None, seq, cut_at
    if text:
        fixed = fix_terms(text)
        if fixed != text:
            log("terms: %r -> %r" % (text, fixed))
            text = fixed
    return text, data, seq, cut_at


def dispatcher_worker():
    """Sends phrases to the API in parallel - network waits overlap."""
    pool = ThreadPoolExecutor(max_workers=MAX_PARALLEL,
                              thread_name_prefix="stt")
    while True:
        item = _tx_q.get()
        if item is None:
            _out_q.put(None)
            continue
        ui("work", _T("core.working"))
        fut = pool.submit(_do_transcribe, item)
        _pending[fut] = _prog["disp"] = time.time()
        _out_q.put(fut)


def paster_worker():
    """Pastes results strictly in the order the phrases were spoken."""
    first = True
    joining = [False]   # попередню фразу лишили без крапки
    while True:
        fut = _out_q.get()
        if fut is None:
            first = True
            joining[0] = False
            continue
        try:
            text, data, seq, cut_at = fut.result()
            # Чекаємо, поки стане ясно: пауза на подумати чи кінець речення.
            # Розпізнавання вже відбулося, тож зазвичай чекати нема чого.
            t_join0 = time.time()
            wait = cut_at + JOIN_WINDOW - time.time()
            if wait > 0:
                time.sleep(min(wait, JOIN_WINDOW))
            join_wait = time.time() - t_join0
            with _cont_lock:
                continues = _cont.pop(seq, False)
            if text:
                if joining[0]:
                    text = lower_first(text)
                if continues:
                    text = join_previous(text)
                archive(data, text)
                _prog["paste_t0"] = t_paste0 = time.time()
                try:
                    try:
                        paste(text if first else " " + text)
                    finally:
                        t_paste1 = _prog["paste_end"] = time.time()
                        _prog["paste_t0"] = 0.0
                except Exception as exc:
                    # Текст уже розпізнано - не губити його мовчки.
                    log("ERROR paste failed (%s), text was: %s" % (exc, text))
                    _note_err("paste")
                    ui("error", _T("core.insert_fail"))
                    beep("error")
                    time.sleep(0.5)
                    continue
                first = False
                _last_err["kind"] = None
                joining[0] = continues
                if DIAG:
                    _diag_stage_line(seq, len(text), join_wait,
                                     t_paste1 - t_paste0, t_paste1)
            elif DIAG:
                _diag_stage_line(seq, 0, join_wait, 0.0, time.time())
        except Exception as exc:
            log("ERROR transcribe: %s" % exc)
            _note_err("asr")
            ui("error", _T("core.recog_error"))
            beep("error")
            time.sleep(1.0)
        finally:
            _pending.pop(fut, None)
            if _active and _out_q.empty():
                ui("idle", _T("core.idle"))


_voice_end = {}     # seq -> time of the last voiced block (U2)


def segmenter_worker():
    """Cuts the incoming stream into phrases at natural pauses."""
    floor = [None]
    last = [None]   # (seq, коли фразу відрізали) - для склейки після паузи
    preroll = deque(maxlen=max(1, int(PRE_ROLL_SEC / BLOCK_SEC)))
    phrase = []
    voiced = 0
    voiced_sec = 0.0
    silence = 0.0
    speaking = False
    last_voiced_t = 0.0

    def flush():
        nonlocal phrase, speaking, silence, voiced, voiced_sec
        if phrase:
            audio = np.concatenate(phrase)
            dur = len(audio) / float(SAMPLE_RATE)
            peak = float(np.abs(audio).max()) if audio.size else 0.0
            # Поріг відносний до шуму, а не фіксований: інакше падіння
            # рівня мікрофона мовчки з'їдає слова (див. коментар до PEAK_SNR).
            noise = floor[0] if floor[0] else 0.0
            gate = max(MIN_PEAK, noise * PEAK_SNR)
            if dur < MIN_PHRASE:
                _stats["drop"] += 1
                log("drop: too short %.2fs peak=%.4f" % (dur, peak))
            elif peak < gate:
                _stats["drop"] += 1
                log("drop: too quiet %.2fs peak=%.4f gate=%.4f noise=%.4f"
                    % (dur, peak, gate, noise))
            elif voiced_sec < MIN_VOICED:
                _stats["drop"] += 1
                log("drop: only %.2fs voiced in %.2fs peak=%.4f"
                    % (voiced_sec, dur, peak))
            else:
                _seq[0] += 1
                if len(_voice_end) > 200:
                    _voice_end.clear()
                _voice_end[_seq[0]] = last_voiced_t
                _last_voice[0] = time.time()
                last[0] = (_seq[0], time.time())
                _tx_q.put((audio, dur, peak, voiced_sec, _seq[0],
                           time.time()))
        phrase = []
        speaking = False
        silence = 0.0
        voiced = 0
        voiced_sec = 0.0

    while True:
        block = _audio_q.get()
        if block is None:
            flush()
            floor[0] = None
            preroll.clear()
            _gate["speaking"] = False       # діагностика
            _gate["thr"] = _gate["floor"] = None
            continue
        _gate["t"] = time.time()            # діагностика: сегментер живий
        _gate["speaking"] = speaking
        rms = float(np.sqrt(np.mean(block ** 2)))
        # Рівень шуму має падати швидко і зростати майже ніколи. Інакше
        # довга гучна мова сама задирає поріг, і короткі слова після неї
        # відкидаються як тиша - у логах це були втрачені сегменти
        # з піком 0.12 і навіть 0.30.
        if floor[0] is None:
            floor[0] = rms
        elif rms < floor[0]:
            floor[0] = 0.85 * floor[0] + 0.15 * rms
        else:
            floor[0] = 0.9995 * floor[0] + 0.0005 * rms
        thr = max(ABS_FLOOR, floor[0] * SNR_FACTOR)
        _gate["floor"] = floor[0]           # діагностика
        _gate["thr"] = thr
        if not speaking:
            preroll.append(block)
            if rms > thr:
                voiced += 1
                if voiced >= 2:
                    speaking = True
                    last_voiced_t = time.time()
                    # Мова поновилася швидко після попередньої фрази -
                    # значить то була пауза на подумати, а не крапка.
                    if last[0] and time.time() - last[0][1] < JOIN_WINDOW:
                        with _cont_lock:
                            _cont[last[0][0]] = True
                    last[0] = None
                    phrase = list(preroll)
                    preroll.clear()
                    silence = 0.0
                    ui("speech", _T("core.speak"))
            else:
                voiced = 0
        else:
            phrase.append(block)
            if rms > thr:
                silence = 0.0
                voiced_sec += BLOCK_SEC
                last_voiced_t = time.time()
            else:
                silence += BLOCK_SEC
            dur = len(phrase) * BLOCK_SEC
            if silence >= SILENCE_TAIL or dur >= MAX_PHRASE:
                flush()
                if _active:
                    ui("work", _T("core.working"))


def idle_watchdog():
    """Вимикає диктування після тиші. Увімкнений мікрофон - це ризик:
    чужа розмова поруч може потрапити у відкритий чат."""
    warned = [False]
    while True:
        time.sleep(0.5)
        _wd_tick[0] = time.time()
        if not _active or IDLE_OFF <= 0:
            warned[0] = False
            continue
        idle = time.time() - _last_voice[0]
        left = IDLE_OFF - idle
        if left <= 0:
            log("auto-off: %.0f s of silence" % IDLE_OFF)
            warned[0] = False
            stop_dictation()
        elif left <= IDLE_WARN:
            warned[0] = True
            # Плавно гасне: від 0.92 до 0.2 за останні секунди.
            k = max(0.0, min(1.0, left / IDLE_WARN))
            ui("fade", _T("core.fade", s=int(left + 0.9)),
               True, 0.2 + 0.72 * k)
        elif warned[0]:
            warned[0] = False
            ui("idle", _T("core.idle"))


def start_dictation():
    global _active, _stream
    with _state_lock:
        if _active:
            return
        if DIAG:
            try:
                _diag_on_begin()
            except Exception as exc:
                log("WARNING diagnostics ON: %s" % exc)
        try:
            _stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=CHANNELS,
                                     blocksize=BLOCK, callback=audio_callback)
            _stream.start()
            t_started = time.time()
        except Exception as exc:
            log("ERROR microphone: %s" % exc)
            _note_err("mic")
            ui("error", _T("core.no_mic"))
            beep("error")
            _stream = None
            return
        if DIAG and _on:
            _on["open_dur"] = t_started - _on["t_open0"]
        _active = True
        _last_err["kind"] = None
    _last_voice[0] = time.time()
    _quiet_run[0] = 0
    _session_n[0] += 1
    log("dictation ON" + _on_ident())
    if DIAG and _on:
        try:
            _diag_on_log()
        except Exception:
            pass
    beep("on")
    ui("idle", _T("core.on"))


def _log_session_summary():
    """Один рядок на сесію: сьогоднішню проблему з тихим мікрофоном було
    видно лише мені і лише після ручного розбору лога. Тепер - одразу."""
    s = _stats
    try:
        if s["ok"] or s["drop"]:
            took = sorted(s["took"]) or [0.0]
            peak = sorted(s["peak"]) or [0.0]
            drop_pct = 100.0 * s["drop"] / max(1, s["ok"] + s["drop"])
            log("session: %d phrases, %d dropped (%.0f%%), %s median %.2fs "
                "p95 %.2fs max %.2fs, voice peak median %.3f model=%s"
                % (s["ok"], s["drop"], drop_pct, _last_engine[0],
                   took[len(took) // 2], took[int(len(took) * 0.95)],
                   took[-1], peak[len(peak) // 2],
                   _session_model() if _last_engine[0] == "local"
                   else STT_MODEL))
            if peak[len(peak) // 2] < 0.03:
                log("session: voice is quiet - check the Windows input level")
    except Exception:
        pass
    s["ok"] = 0
    s["drop"] = 0
    s["took"] = []
    s["peak"] = []


def stop_dictation():
    global _active, _stream
    with _state_lock:
        if not _active:
            return
        _active = False
        try:
            _stream.stop()
            _stream.close()
        except Exception:
            pass
        _stream = None
    _audio_q.put(None)
    _tx_q.put(None)
    log("dictation OFF")
    _log_session_summary()
    beep("off")
    ui("off", _T("core.off"))
    threading.Timer(1.6, lambda: _ui and _ui.hide()).start()


# Num Lock / Scroll Lock also flip a Windows state we do not want to change.
# Blocking them with suppress=True breaks the whole keyboard listener, so
# instead we let the flip happen and immediately flip it back.
LOCK_KEYS = {"num lock": 0x90, "scroll lock": 0x91, "caps lock": 0x14}
_lock_guard = [0.0]


def _flip_lock(vk):
    try:
        user32 = ctypes.windll.user32
        user32.keybd_event(vk, 0, 0, 0)
        user32.keybd_event(vk, 0, 2, 0)
    except Exception as exc:
        log("WARNING restore lock state: %s" % exc)


def make_toggle(combo):
    vk = LOCK_KEYS.get(combo.strip().lower())
    if vk is None:
        return lambda: toggle("hotkey:" + combo)

    def cb():
        now = time.time()
        if now < _lock_guard[0]:
            return
        _lock_guard[0] = now + 0.8
        threading.Timer(0.05, _flip_lock, args=(vk,)).start()
        toggle("hotkey:" + combo)

    return cb


def cycle_language():
    """Force one language for a while - useful for German, which is hard to
    auto-detect inside short Ukrainian/Russian sentences."""
    try:
        cur = _forced_lang[0]
        idx = LANG_CYCLE.index(cur) if cur in LANG_CYCLE else 0
        nxt = LANG_CYCLE[(idx + 1) % len(LANG_CYCLE)]
        _forced_lang[0] = nxt
        label = nxt.upper() if nxt else "АВТО"
        log("forced language -> %s" % (nxt or "auto"))
        ui("work", _T("core.lang", label=label))
        threading.Timer(
            1.8, lambda: ui("idle", _T("core.idle")) if _active
            else (_ui and _ui.hide())).start()
        beep("ok")
    except Exception as exc:
        log("WARNING cycle_language: %s" % exc)


_tap = {"last": 0.0, "down": 0.0, "clean": False}


def install_double_tap(key):
    """Toggle on a double tap of a modifier (default Ctrl).

    A tap counts only when the key went down and up alone: if any other key
    was pressed while it was held, it was a shortcut (Ctrl+C, Ctrl+V) and is
    ignored. Our own synthetic Ctrl+V during pasting is ignored too."""
    names = {"ctrl": ("ctrl", "left ctrl", "right ctrl"),
             "shift": ("shift", "left shift", "right shift"),
             "alt": ("alt", "left alt", "right alt", "alt gr")}
    watched = names.get(key, (key,))

    def handler(event):
        _hook_last[0] = time.time()
        try:
            _handle(event)
        except Exception as exc:
            log("WARNING double-tap handler: %s" % exc)

    def _handle(event):
        if _pasting.is_set():
            return
        name = (event.name or "").lower()
        hit = name in watched
        if event.event_type == "down":
            if hit:
                if _tap["down"] == 0.0:
                    _tap["down"] = time.time()
                    _tap["clean"] = True
            else:
                _tap["clean"] = False
                _tap["last"] = 0.0
        elif event.event_type == "up" and hit:
            held = time.time() - _tap["down"] if _tap["down"] else 99.0
            clean = _tap["clean"]
            _tap["down"] = 0.0
            _tap["clean"] = False
            if not clean or held > TAP_MAX_HOLD:
                _tap["last"] = 0.0
                return
            now = time.time()
            if 0.0 < now - _tap["last"] < TAP_GAP:
                _tap["last"] = 0.0
                toggle("double-tap:" + key)
            else:
                _tap["last"] = now

    keyboard.hook(handler)


_toggle_last = [0.0, ""]


def toggle(source="?"):
    now = time.time()
    if now - _toggle_last[0] < 0.3:
        log("toggle ignored: %s within 0.3 s of %s" % (source, _toggle_last[1]))
        return
    _toggle_last[0], _toggle_last[1] = now, source
    log("toggle: %s -> %s" % (source, "off" if _active else "on"))
    if _active:
        threading.Thread(target=stop_dictation, daemon=True).start()
    else:
        threading.Thread(target=start_dictation, daemon=True).start()


_mutex = []


def _single_instance():
    """Два екземпляри = кожна фраза вставляється двічі. Іменований м'ютекс
    Windows живе, поки живий процес, тож після краху нічого чистити не треба."""
    try:
        k32 = ctypes.windll.kernel32
        handle = k32.CreateMutexW(None, False, "Local\\UkrainianVoiceTyping")
        if k32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            return False
        _mutex.append(handle)
    except Exception as exc:
        log("WARNING single-instance check failed: %s" % exc)
    return True


def _scan_codes(combo):
    """Set of scan-code tuples the keyboard library will match for this combo
    (None when it cannot be parsed). parse_hotkey_combinations yields steps;
    each step is a tuple of ALTERNATIVE scan-code tuples (pause = (69,) or
    (57629,)), so the alternatives are flattened: two names sharing one tuple
    would both fire on one physical press (the 2026-12-08 double toggle)."""
    try:
        return {alt for step in keyboard.parse_hotkey_combinations(combo)
                for alt in step}
    except Exception:
        return None


def _codes_txt(codes):
    return sorted({c for tup in (codes or ()) for c in tup})


def _clash(codes, taken):
    """First (combo, shared codes) in taken that overlaps codes, else None."""
    if not codes:
        return None
    for other, ocodes in taken.items():
        both = codes & ocodes
        if both:
            return other, sorted(both)
    return None


def main():
    global _ui
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    # Перевірка єдиного екземпляра - ДО банера: другий екземпляр, що програв,
    # пише один короткий рядок і не чіпає logs/ (ім'я м'ютекса не змінене).
    if not _single_instance():
        _log_day[0] = datetime.now().strftime("%Y-%m-%d")   # без рядка-дати
        log("another instance is already running - exiting")
        sys.exit(0)
    log("=" * 50)
    _diag_startup()
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        log("WARNING state dir %s: %s" % (STATE_DIR, exc))
    threading.Thread(target=_ctl_loop, name="ctl", daemon=True).start()
    threading.Thread(target=_cmd_loop, name="ctl-cmd", daemon=True).start()
    model_name = {"local": LOCAL_MODEL, "chat": CHAT_MODEL}.get(ENGINE, STT_MODEL)
    log("Dictation starting, engine=%s model=%s lang=%s"
        % (ENGINE, model_name, LANGUAGE or "auto") + _startup_ident())
    _log_terms()
    if ENGINE == "local":
        log("cloud reserve: %s (used while the model loads, on failure, "
            "and for a forced language via %s)" % (STT_MODEL, LANG_HOTKEY))
        threading.Thread(target=_load_local_model, daemon=True).start()
    if not get_api_key():
        if ENGINE == "local":
            log("WARNING: no API key in %s - no cloud reserve" % KEY_FILE)
        else:
            log("ERROR: no API key in %s" % KEY_FILE)
            beep("error")
            sys.exit(1)
    try:
        log("input device: %s" % sd.query_devices(kind="input")["name"])
    except Exception as exc:
        log("WARNING input device: %s" % exc)

    threading.Thread(target=segmenter_worker, daemon=True).start()
    threading.Thread(target=dispatcher_worker, daemon=True).start()
    threading.Thread(target=paster_worker, daemon=True).start()
    threading.Thread(target=idle_watchdog, daemon=True).start()

    suppressed = {k.strip().lower() for k in SUPPRESS.split(",") if k.strip()}
    registered = []
    taken = {}      # combo -> scan-code tuples already owned by a toggle hotkey
    for combo in [c.strip() for c in HOTKEY.split(",") if c.strip()]:
        try:
            codes = _scan_codes(combo)
            hit = _clash(codes, taken)
            if hit:
                log("WARNING hotkey %r shares scan codes %s with %r - not "
                    "registered (one key would toggle twice)"
                    % (combo, hit[1], hit[0]))
                continue
            keyboard.add_hotkey(combo, make_toggle(combo),
                                suppress=combo.lower() in suppressed)
            registered.append(combo)
            if codes:
                taken[combo] = codes
        except Exception as exc:
            log("WARNING hotkey %r not registered: %s" % (combo, exc))
    _hotkeys["toggle"] = list(registered)
    if not registered:
        log("ERROR: no hotkey could be registered")
        beep("error")
        sys.exit(1)
    log("hotkeys: %s (scan codes: %s)" % (", ".join(registered), ", ".join(
        "%s=%s" % (c, _codes_txt(taken.get(c))) for c in registered)))
    if LANG_HOTKEY:
        try:
            _hit = _clash(_scan_codes(LANG_HOTKEY), taken)
            if _hit:
                log("WARNING LANG_HOTKEY %r shares scan codes %s with toggle %r"
                    % (LANG_HOTKEY, _hit[1], _hit[0]))
            keyboard.add_hotkey(LANG_HOTKEY, cycle_language)
            _hotkeys["lang"] = LANG_HOTKEY
            log("language switch: %s (cycle: %s)"
                % (LANG_HOTKEY, " -> ".join(x or "auto" for x in LANG_CYCLE)))
        except Exception as exc:
            log("WARNING language hotkey: %s" % exc)
    if DIAG and MARK_HOTKEY:
        try:
            _hit = _clash(_scan_codes(MARK_HOTKEY), taken)
            if _hit:
                log("WARNING MARK_HOTKEY %r shares scan codes %s with toggle %r"
                    % (MARK_HOTKEY, _hit[1], _hit[0]))
            keyboard.add_hotkey(MARK_HOTKEY, _mark_hotkey)
            _hotkeys["mark"] = MARK_HOTKEY
            log("mark hotkey: %s (also: file %s)" % (MARK_HOTKEY, TRIGGER_FILE))
        except Exception as exc:
            log("WARNING mark hotkey %r not registered: %s" % (MARK_HOTKEY, exc))
    if DOUBLE_TAP:
        try:
            install_double_tap(DOUBLE_TAP)
            _hotkeys["double_tap"] = DOUBLE_TAP
            log("double tap: %s" % DOUBLE_TAP)
        except Exception as exc:
            log("WARNING double tap %r failed: %s" % (DOUBLE_TAP, exc))

    _ui = Badge()
    log("ready")
    _phase[0] = "ready"
    ui("off", _T("core.mode_state", state=registered[0]))
    threading.Timer(3.0, lambda: _ui and _ui.hide()).start()
    _ui.run()


if __name__ == "__main__":
    main()
