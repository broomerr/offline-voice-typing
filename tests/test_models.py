"""Model-dependent tests: Silero VAD and the Parakeet replay on saved clips.

They SKIP (not fail) when a model file or a reference clip is missing, so
the fast tests stay green on any machine. Run from the app folder:
    venv\\Scripts\\python.exe -I -m unittest discover -s tests -v

Reference clips are read from REF_CLIPS (default: the eval folder next to
this repo). Expected texts come from ref_round1.tsv / results.tsv there.
"""
import csv
import glob
import os
import sys
import unittest

import numpy as np

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "tools"))

VAD_MODEL = os.path.join(APP, "models", "silero", "silero_vad.onnx")
REF_CLIPS = os.environ.get(
    "REF_CLIPS", os.path.join(APP, "..", "mobile_flash2_recover",
                              "artifacts", "dictation-eval"))
ROUND1 = os.path.join(REF_CLIPS, "compare-round1-vol94")
PARAKEET = os.path.join(APP, "models", "hub",
                        "models--istupakov--parakeet-tdt-0.6b-v3-onnx")


def _have_vad():
    return os.path.isfile(VAD_MODEL)


def _have_asr():
    return os.path.isdir(os.path.join(PARAKEET, "snapshots"))


def _round1():
    """[(clip path, expected text)] from the round-1 results table."""
    tsv = os.path.join(ROUND1, "results.tsv")
    if not os.path.isfile(tsv):
        return []
    out = []
    with open(tsv, encoding="utf-8") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            if row["engine"] != "parakeet":
                continue
            hits = glob.glob(os.path.join(ROUND1, "audio",
                                          "*" + row["item"] + ".wav"))
            if hits:
                out.append((hits[0], row["ref_text"]))
    return out


@unittest.skipUnless(_have_vad(), "models/silero/silero_vad.onnx missing")
class SileroVadTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        import vad
        cls.vad = vad.SileroVAD(VAD_MODEL)

    def setUp(self):
        self.vad.reset()

    def test_silence_is_not_speech(self):
        ps = [self.vad.prob(np.zeros(512, np.float32)) for _ in range(30)]
        self.assertLess(max(ps), 0.1)

    def test_white_noise_is_not_speech(self):
        rng = np.random.default_rng(1)
        x = (rng.standard_normal(512 * 60) * 0.013).astype(np.float32)
        ps = [self.vad.prob(x[i:i + 512]) for i in range(0, len(x), 512)]
        self.assertLess(max(ps), 0.5)

    def test_probability_in_range(self):
        p = self.vad.prob(np.random.default_rng(2).standard_normal(512)
                          .astype(np.float32) * 0.3)
        self.assertGreaterEqual(p, 0.0)
        self.assertLessEqual(p, 1.0)

    def test_reset_makes_results_repeatable(self):
        rng = np.random.default_rng(3)
        x = (rng.standard_normal(512 * 10) * 0.3).astype(np.float32)
        a = [self.vad.prob(x[i:i + 512]) for i in range(0, len(x), 512)]
        self.vad.reset()
        b = [self.vad.prob(x[i:i + 512]) for i in range(0, len(x), 512)]
        np.testing.assert_allclose(a, b, rtol=1e-5, atol=1e-6)


@unittest.skipUnless(_have_vad() and _have_asr() and _round1(),
                     "VAD model, Parakeet cache or reference clips missing")
class ReplayClipTests(unittest.TestCase):
    """Real voice must be recognised; the quality bar is set so that the
    VAD mode does not lose words compared with the baseline."""

    @classmethod
    def setUpClass(cls):
        import replay_wav as rw
        import vad
        cls.rw = rw
        cls.asr = rw.load_asr()
        cls.vad = vad.SileroVAD(VAD_MODEL)

    def test_round1_clips_recognised_with_vad(self):
        """Mean WER over the reference clips. Per-clip values are reported in
        the failure message; one clip (English, model inserts 'Uh'/'Hmm') is
        known to be poor in both modes, so the bar is on the mean."""
        scores = []
        for path, expected in _round1():
            x = self.rw.read_wav(path)
            self.vad.reset()
            items = self.rw.replay(x, vad=self.vad, asr=self.asr)
            hyp = " ".join(i["text"] for i in items
                           if i["kind"] == "phrase" and i["text"]
                           and not i["filler"])
            scores.append((self.rw.wer(expected, hyp), os.path.basename(path),
                           hyp))
        mean = sum(s[0] for s in scores) / float(len(scores))
        self.assertLess(mean, 0.30, "\n".join(
            "%.3f %s: %r" % s for s in scores))

    def test_pure_noise_gives_no_text(self):
        rng = np.random.default_rng(4)
        x = (rng.standard_normal(16000 * 8) * 0.013).astype(np.float32)
        self.vad.reset()
        items = self.rw.replay(x, vad=self.vad, asr=self.asr)
        texts = [i["text"] for i in items if i["kind"] == "phrase"
                 and i["text"]]
        self.assertEqual(texts, [], "phantom text from noise: %r" % texts)


if __name__ == "__main__":
    unittest.main()
