"""Tests for segmenter.py with a scripted fake VAD (deterministic, no models).
    venv\\Scripts\\python.exe -I -m unittest discover -s tests -v
"""
import os
import sys
import unittest

import numpy as np

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, APP)
from segmenter import PhraseSegmenter  # noqa: E402

CH = 512
SR = 16000


class ScriptedVAD:
    """Returns the next probability from a list, then the last one repeated."""

    def __init__(self, probs):
        self.probs = list(probs)
        self.i = 0

    def reset(self):
        self.i = 0

    def prob(self, chunk):
        p = self.probs[min(self.i, len(self.probs) - 1)]
        self.i += 1
        return p


def speech(seconds, amp=0.2, seed=0):
    """Non-stationary test signal: a steady tone never clears the peak/floor
    gate (correct behaviour), so speech here is a noise burst."""
    rng = np.random.default_rng(seed)
    return (rng.standard_normal(int(seconds * SR)) * amp).astype(np.float32)


def silence(seconds):
    return np.zeros(int(seconds * SR), dtype=np.float32)


def probs_for(lead, burst, tail, p_speech=0.9, p_quiet=0.05):
    """Per-chunk VAD scores matching silence(lead) + speech(burst) + silence(tail)."""
    n = lambda s: int(round(s * SR / CH))  # noqa: E731
    return [p_quiet] * n(lead) + [p_speech] * n(burst) + [p_quiet] * n(tail)


def chunks_of(x):
    n = len(x) // CH
    return [x[i * CH:(i + 1) * CH] for i in range(n)]


def run(seg, x, block=1600):
    ev = []
    for i in range(0, len(x), block):
        ev += seg.feed(x[i:i + block])
    return ev + seg.end()


def kinds(ev):
    return [k for k, _ in ev]


class EnergyModeTests(unittest.TestCase):

    def test_silence_gives_no_phrase(self):
        seg = PhraseSegmenter(vad=None)
        self.assertEqual(run(seg, np.zeros(SR * 3, np.float32)), [])

    def test_loud_burst_then_silence_is_one_phrase(self):
        x = np.concatenate([silence(0.5), speech(1.5),
                            silence(1.0)])
        ev = run(PhraseSegmenter(vad=None), x)
        self.assertIn("phrase", kinds(ev))
        phrase = [o for k, o in ev if k == "phrase"][0]
        self.assertGreater(phrase.dur, 1.0)
        self.assertLess(phrase.dur, 2.5)


class VadModeTests(unittest.TestCase):

    def test_no_speech_probability_no_phrase(self):
        x = speech(3.0)
        seg = PhraseSegmenter(vad=ScriptedVAD([0.05]))
        self.assertEqual(run(seg, x), [])

    def test_speech_probability_opens_phrase(self):
        x = np.concatenate([silence(0.5), speech(1.5), silence(1.0)])
        ev = run(PhraseSegmenter(vad=ScriptedVAD(probs_for(0.5, 1.5, 1.0))), x)
        self.assertEqual(kinds(ev), ["start", "phrase"], ev)
        self.assertGreater(ev[1][1].vad_max, 0.85)

    def test_hysteresis_keeps_phrase_open_between_thresholds(self):
        # p=0.4 is between vad_off (0.35) and vad_on (0.5): stays open.
        x = np.concatenate([silence(0.5), speech(1.5), silence(1.0)])
        probs = probs_for(0.5, 0.3, 0.0) + [0.4] * 30 + [0.05] * 60
        ev = run(PhraseSegmenter(vad=ScriptedVAD(probs)), x)
        self.assertEqual(kinds(ev).count("start"), 1, ev)
        self.assertEqual(kinds(ev).count("phrase"), 1, ev)

    def test_phrase_without_speech_peak_is_dropped(self):
        # p opens the phrase but never reaches vad_phrase_min (0.6).
        x = np.concatenate([silence(0.5), speech(1.5), silence(1.0)])
        probs = probs_for(0.5, 0.0, 0.0) + [0.55] * 47 + [0.1] * 60
        ev = run(PhraseSegmenter(vad=ScriptedVAD(probs)), x)
        drops = [o for k, o in ev if k == "drop"]
        self.assertTrue(any("no speech per VAD" in d for d in drops), ev)

    def test_short_phrase_dropped(self):
        x = np.concatenate([speech(0.1), silence(1.0)])
        ev = run(PhraseSegmenter(vad=ScriptedVAD([0.9] * 3 + [0.05])), x)
        self.assertNotIn("phrase", kinds(ev))
        self.assertTrue(any("too short" in o for k, o in ev if k == "drop"))

    def test_end_flushes_open_phrase(self):
        x = np.concatenate([silence(0.3), speech(1.5)])
        ev = run(PhraseSegmenter(vad=ScriptedVAD([0.05] * 9 + [0.9] * 200)), x)
        self.assertIn("phrase", kinds(ev), ev)


class ChunkingTests(unittest.TestCase):

    def test_block_size_does_not_change_result(self):
        x = np.concatenate([silence(0.5), speech(1.2), silence(1.0)])
        probs = probs_for(0.5, 1.2, 1.0)
        a = run(PhraseSegmenter(vad=ScriptedVAD(probs)), x, block=512)
        b = run(PhraseSegmenter(vad=ScriptedVAD(probs)), x, block=1601)
        self.assertEqual(kinds(a), kinds(b))
        pa = [o for k, o in a if k == "phrase"][0]
        pb = [o for k, o in b if k == "phrase"][0]
        self.assertAlmostEqual(pa.dur, pb.dur, places=3)

    def test_chunks_fed_to_vad_are_512_samples(self):
        seen = []

        class Spy:
            def reset(self):
                pass

            def prob(self, c):
                seen.append(len(c))
                return 0.0

        seg = PhraseSegmenter(vad=Spy())
        seg.feed(np.zeros(3000, np.float32))
        self.assertEqual(seen, [CH] * (3000 // CH))


if __name__ == "__main__":
    unittest.main()
