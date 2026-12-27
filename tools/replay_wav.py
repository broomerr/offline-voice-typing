"""Replay saved audio through the app's pipeline and show what it would type.

Runs the same steps as dictate.py, minus the microphone and the keyboard:
  segmenter.py (Silero VAD or energy gate) -> audio_rules.phrase_gain ->
  Parakeet (onnx_asr, from the local model cache) -> is_filler.
Term replacements (replacements.txt) are not applied here.

Usage (from the app folder):
    venv\\Scripts\\python.exe tools\\replay_wav.py clip.wav
    venv\\Scripts\\python.exe tools\\replay_wav.py clip.wav --ref "expected text"
    venv\\Scripts\\python.exe tools\\replay_wav.py clip.wav --no-vad --no-asr
"""
import argparse
import sys
import time
import wave
from pathlib import Path

import numpy as np

APP = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(APP))

import audio_rules  # noqa: E402
import vad as vad_mod  # noqa: E402
from segmenter import PhraseSegmenter  # noqa: E402

SR = 16000
VAD_MODEL = APP / "models" / "silero" / "silero_vad.onnx"
PARAKEET_ROOT = (APP / "models" / "hub"
                 / "models--istupakov--parakeet-tdt-0.6b-v3-onnx")
TARGET_PEAK = 0.5
MAX_GAIN = 25.0
FILLERS = {
    "дякую", "дякую!", "дякую.", "дякуємо", "спасибо", "спасибо.",
    "спасибо!", "спасибо за просмотр", "спасибо за внимание",
    "дякую за перегляд", "дякую за перегляд!", "дякую за перегляд.",
    "thank you", "thank you.", "thanks", "thanks for watching",
    "so", "so.", "you", "bye", "bye.", "продовження далі", "субтитри",
    "субтитры", "редактор субтитров", "так", "так.", "да", "да.",
    "ага", "угу", "the end", "аминь", "amen",
}


def read_wav(path):
    with wave.open(str(path)) as w:
        if w.getsampwidth() != 2:
            raise SystemExit("%s: only 16-bit PCM is supported" % path)
        sr, ch = w.getframerate(), w.getnchannels()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    x = x.astype(np.float32) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch)[:, 0]
    if sr != SR:
        raise SystemExit("%s: %d Hz, the app works at 16000 Hz" % (path, sr))
    return x


def write_wav(path, x, sr=SR):
    """Float samples -> 16-bit mono WAV."""
    pcm = (np.clip(np.asarray(x, dtype=np.float32), -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(pcm.tobytes())


def load_asr():
    """Parakeet from the local cache (never downloads), as the app does."""
    import onnx_asr
    snaps = PARAKEET_ROOT / "snapshots"
    ref = PARAKEET_ROOT / "refs" / "main"
    rev = ref.read_text(encoding="utf-8").strip() if ref.exists() else None
    snap = snaps / rev if rev else next(iter(sorted(snaps.iterdir())))
    return onnx_asr.load_model("nemo-parakeet-tdt-0.6b-v3", path=str(snap),
                               quantization="int8")


def replay(x, vad=None, asr=None, ref_peak=0.12, seg_overrides=None,
           gain_mode="phrase", interjections=True):
    """Return list of dicts: one per phrase or drop, with text if asr given.

    gain_mode: "phrase" (app default) or "speech" - see audio_rules.gain_for_phrase.
    interjections: whether the interjection-run rule is active.
    """
    seg = PhraseSegmenter(vad=vad, **(seg_overrides or {}))
    events = []
    for i in range(0, len(x), 1600):
        events += seg.feed(x[i:i + 1600])
    events += seg.end()
    out = []
    for kind, obj in events:
        if kind == "drop":
            out.append({"kind": "drop", "why": obj})
            continue
        if kind != "phrase":
            continue
        gain = audio_rules.gain_for_phrase(obj.peak, ref_peak, gain_mode,
                                           TARGET_PEAK, MAX_GAIN)
        item = {"kind": "phrase", "audio": obj.audio, "start_s": None, "dur": obj.dur,
                "peak": obj.peak, "vad_max": obj.vad_max, "gain": gain,
                "text": None, "filler": False}
        if asr is not None:
            loud = np.clip(obj.audio * gain, -1.0, 1.0).astype(np.float32)
            t0 = time.time()
            text = asr.recognize(loud, sample_rate=SR)
            item["text"] = (text or "").strip()
            item["asr_s"] = time.time() - t0
            item["filler"] = bool(item["text"]) and audio_rules.is_filler(
                item["text"], obj.dur, obj.peak, ref_peak, FILLERS,
                interjections=interjections)
        out.append(item)
    return out


def wer(ref, hyp):
    """Word error rate on lowercased words with punctuation stripped."""
    import re
    norm = lambda s: re.findall(r"[^\W_]+", s.lower())  # noqa: E731
    r, h = norm(ref), norm(hyp)
    if not r:
        return 0.0 if not h else 1.0
    d = list(range(len(h) + 1))
    for i in range(1, len(r) + 1):
        prev, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            cur = min(d[j] + 1, d[j - 1] + 1, prev + (r[i - 1] != h[j - 1]))
            prev, d[j] = d[j], cur
    return d[len(h)] / float(len(r))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wav")
    ap.add_argument("--ref", default=None, help="expected text, for WER")
    ap.add_argument("--no-vad", action="store_true")
    ap.add_argument("--no-asr", action="store_true")
    a = ap.parse_args()
    x = read_wav(a.wav)
    vad = None if a.no_vad else vad_mod.SileroVAD(VAD_MODEL)
    asr = None if a.no_asr else load_asr()
    items = replay(x, vad=vad, asr=asr)
    for it in items:
        if it["kind"] == "drop":
            print("DROP  %s" % it["why"])
        else:
            tag = "FILLER" if it["filler"] else "TEXT  "
            print("%s dur=%.2fs peak=%.3f vad=%.2f gain=x%.1f  %s"
                  % (tag, it["dur"], it["peak"], it["vad_max"], it["gain"],
                     it["text"] if it["text"] is not None else "(no asr)"))
    texts = [it["text"] for it in items
             if it["kind"] == "phrase" and it["text"] and not it["filler"]]
    hyp = " ".join(texts)
    print("OUTPUT: %s" % (hyp or "(nothing)"))
    if a.ref is not None:
        print("WER: %.3f" % wer(a.ref, hyp))


if __name__ == "__main__":
    main()
