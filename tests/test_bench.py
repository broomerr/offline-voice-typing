"""Structure tests for tools/bench_pipelines.py (no models, fast).
    venv\\Scripts\\python.exe -I -m unittest discover -s tests -v
"""
import os
import shutil
import sys
import tempfile
import unittest

import numpy as np

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "tools"))
import bench_pipelines as bp  # noqa: E402


class VariantTests(unittest.TestCase):

    def test_every_variant_has_full_config(self):
        keys = {"vad", "gain_mode", "interjections", "phrase_min"}
        for name, cfg in bp.PIPELINES.items():
            self.assertEqual(set(cfg), keys, name)
            self.assertIn(cfg["gain_mode"], ("speech", "phrase"), name)

    def test_baseline_is_energy_and_old_gain(self):
        cfg = bp.PIPELINES["baseline-energy-phrase-gain"]
        self.assertFalse(cfg["vad"])
        self.assertEqual(cfg["gain_mode"], "phrase")
        self.assertFalse(cfg["interjections"])

    def test_current_default_matches_app_defaults(self):
        cfg = bp.PIPELINES["vad-speech-gain"]
        self.assertTrue(cfg["vad"])
        self.assertEqual(cfg["gain_mode"], "speech")
        self.assertEqual(cfg["phrase_min"], 0.6)   # app VAD_PHRASE_MIN default


class CorpusTests(unittest.TestCase):

    def test_silence_corpus_is_deterministic(self):
        a = bp.silence_corpus()
        b = bp.silence_corpus()
        self.assertEqual([n for n, _ in a], [n for n, _ in b])
        for (_, x), (_, y) in zip(a, b):
            np.testing.assert_array_equal(x, y)

    def test_silence_corpus_has_no_speech_levels(self):
        for name, x in bp.silence_corpus():
            self.assertLess(float(np.abs(x).max()), 0.3, name)

    def test_missing_reference_dir_gives_empty_speech(self):
        self.assertEqual(bp.speech_corpus(tempfile.mkdtemp()), [])


class ReportTests(unittest.TestCase):

    def test_report_files_written(self):
        out = tempfile.mkdtemp()
        try:
            rows = [dict(clip="a", kind="speech", group="clean", ref="r",
                         hyp="h", wer=0.5,
                         phrases=1, secs=0.1),
                    dict(clip="s", kind="silence", group="silence", ref="",
                         hyp="", wer=None,
                         phrases=0, secs=0.0)]
            summary = dict(wer_mean=0.5, wer_worst=0.5, wer_clean=0.5,
                           wer_phrase=None, wer_noisy=None, phantoms=0, phrases=1,
                           asr_secs=0.1)
            md, tsv = bp.write_report(os.path.join(out, "run"),
                                      [("vad-speech-gain", rows, summary)])
            with open(md, encoding="utf-8") as fh:
                text = fh.read()
            self.assertIn("vad-speech-gain", text)
            self.assertIn("0.500", text)
            with open(tsv, encoding="utf-8") as fh:
                self.assertEqual(len(fh.read().strip().splitlines()), 3)
        finally:
            shutil.rmtree(out, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
