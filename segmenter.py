"""Cuts the incoming audio stream into phrases.

Pure module: feed() takes audio blocks of any length and returns events;
dictate.py's worker acts on them (UI, queues). Tests and the replay tool use
the same class, so what is tested is what the app runs.

Decision per 512-sample chunk (32 ms at 16 kHz):
  * with a VAD model: speech if Silero's probability >= vad_on (opens a phrase)
    or >= vad_off while inside a phrase (keeps it open). Hysteresis avoids
    chattering on borderline frames.
  * without a VAD model: the old energy gate (rms > noise_floor * snr_factor).

Phrase checks at the end of a phrase, in order: too short, too quiet vs the
noise floor, too little voiced time, and (VAD only) no chunk that reached
vad_phrase_min probability.
"""
from collections import deque

import numpy as np


class Phrase:
    __slots__ = ("audio", "dur", "peak", "voiced_sec", "last_voiced_t",
                 "vad_max", "noise", "gate")

    def __init__(self, audio, dur, peak, voiced_sec, last_voiced_t,
                 vad_max, noise, gate):
        self.audio = audio
        self.dur = dur
        self.peak = peak
        self.voiced_sec = voiced_sec
        self.last_voiced_t = last_voiced_t
        self.vad_max = vad_max
        self.noise = noise
        self.gate = gate


DEFAULTS = dict(
    sample_rate=16000,
    chunk=512,
    pre_roll_sec=0.30,
    silence_tail=0.45,
    max_phrase=25.0,
    min_phrase=0.7,
    min_voiced=0.45,
    abs_floor=0.004,
    snr_factor=3.5,
    min_peak=0.010,
    peak_snr=8.0,
    vad_on=0.5,
    vad_off=0.35,
    vad_phrase_min=0.6,
    open_chunks=2,
)


class PhraseSegmenter:
    def __init__(self, vad=None, now=None, **overrides):
        self.cfg = dict(DEFAULTS)
        self.cfg.update(overrides)
        self.vad = vad
        self._now = now            # callable -> seconds; tests pass a fake clock
        c = self.cfg
        self.chunk_sec = c["chunk"] / float(c["sample_rate"])
        self._pending = np.zeros(0, dtype=np.float32)
        self._preroll = deque(maxlen=max(1, int(c["pre_roll_sec"]
                                                / self.chunk_sec)))
        self.floor = None
        self._voiced_run = 0
        self._reset_phrase()
        self._events = []

    # -- public ----------------------------------------------------------
    def feed(self, block):
        """Add audio (float32 -1..1, any length). Returns list of events:
        ("start", None) | ("phrase", Phrase) | ("drop", reason)."""
        b = np.asarray(block, dtype=np.float32).reshape(-1)
        if self._pending.size:
            b = np.concatenate([self._pending, b])
        n = self.cfg["chunk"]
        full = (b.size // n) * n
        self._pending = b[full:]
        self._events = []
        for i in range(0, full, n):
            self._chunk(b[i:i + n])
        return self._events

    def end(self):
        """End of stream (dictation stopped): flush any open phrase."""
        self._events = []
        self._flush()
        self._preroll.clear()
        self.floor = None
        self._voiced_run = 0
        if self.vad is not None:
            self.vad.reset()
        return self._events

    # -- internals -------------------------------------------------------
    def _reset_phrase(self):
        self.speaking = False
        self._parts = []
        self._voiced_sec = 0.0
        self._silence = 0.0
        self._last_voiced_t = 0.0
        self._vad_max = 0.0

    def _now_s(self):
        import time
        return self._now() if self._now else time.time()

    def _chunk(self, c):
        cfg = self.cfg
        rms = float(np.sqrt(np.mean(c.astype(np.float64) ** 2)))
        # Noise floor: falls fast, rises very slowly (a long loud phrase must
        # not raise it and swallow the short words after it).
        if self.floor is None:
            self.floor = rms
        elif rms < self.floor:
            self.floor = 0.85 * self.floor + 0.15 * rms
        else:
            self.floor = 0.9995 * self.floor + 0.0005 * rms
        thr = max(cfg["abs_floor"], self.floor * cfg["snr_factor"])
        if self.vad is not None:
            p = self.vad.prob(c)
            on = p >= cfg["vad_on"]
            keep = p >= cfg["vad_off"]
        else:
            p = None
            on = keep = rms > thr

        if not self.speaking:
            self._preroll.append(c)
            if on:
                self._voiced_run += 1
                if self._voiced_run >= cfg["open_chunks"]:
                    self.speaking = True
                    self._last_voiced_t = self._now_s()
                    self._parts = list(self._preroll)
                    self._preroll.clear()
                    self._silence = 0.0
                    self._vad_max = p or 0.0
                    self._events.append(("start", None))
            else:
                self._voiced_run = 0
        else:
            self._parts.append(c)
            if p is not None:
                self._vad_max = max(self._vad_max, p)
            if keep:
                self._silence = 0.0
                self._voiced_sec += self.chunk_sec
                self._last_voiced_t = self._now_s()
            else:
                self._silence += self.chunk_sec
            dur = len(self._parts) * self.chunk_sec
            if self._silence >= cfg["silence_tail"] or dur >= cfg["max_phrase"]:
                self._flush()

    def _flush(self):
        if not self.speaking:
            return
        cfg = self.cfg
        audio = np.concatenate(self._parts) if self._parts else \
            np.zeros(0, dtype=np.float32)
        dur = len(audio) / float(cfg["sample_rate"])
        peak = float(np.abs(audio).max()) if audio.size else 0.0
        noise = self.floor if self.floor else 0.0
        gate = max(cfg["min_peak"], noise * cfg["peak_snr"])
        if dur < cfg["min_phrase"]:
            reason = "too short %.2fs peak=%.4f" % (dur, peak)
        elif peak < gate:
            reason = ("too quiet %.2fs peak=%.4f gate=%.4f noise=%.4f"
                      % (dur, peak, gate, noise))
        elif self._voiced_sec < cfg["min_voiced"]:
            reason = ("only %.2fs voiced in %.2fs peak=%.4f"
                      % (self._voiced_sec, dur, peak))
        elif self.vad is not None and self._vad_max < cfg["vad_phrase_min"]:
            reason = ("no speech per VAD (max p=%.2f) %.2fs peak=%.4f"
                      % (self._vad_max, dur, peak))
        else:
            self._events.append(("phrase", Phrase(
                audio, dur, peak, self._voiced_sec, self._last_voiced_t,
                self._vad_max, noise, gate)))
            self._reset_phrase()
            return
        self._events.append(("drop", reason))
        self._reset_phrase()
