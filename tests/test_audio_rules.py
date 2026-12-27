"""Tests for audio_rules.py (gain and hallucination rules). Pure, no models.
    venv\\Scripts\\python.exe -I -m unittest discover -s tests -v
"""
import os
import sys
import unittest

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, APP)
import audio_rules as ar  # noqa: E402

FILLERS = {"дякую", "thank you", "так", "да", "ага", "угу"}


class GainTests(unittest.TestCase):

    def test_gain_depends_on_mic_level_not_phrase_peak(self):
        # Same microphone level -> same gain, whatever the phrase's own peak.
        # (Noise is still lifted by this gain; keeping noise out of phrases is
        # the VAD's job, see segmenter.py.)
        self.assertAlmostEqual(ar.phrase_gain(0.05, ref_peak=0.12),
                               ar.phrase_gain(0.10, ref_peak=0.12))

    def test_same_gain_for_same_mic_level(self):
        # Two phrases of the same speaker get the same gain, whatever their peak.
        g1 = ar.phrase_gain(0.30, ref_peak=0.30)
        g2 = ar.phrase_gain(0.25, ref_peak=0.30)
        self.assertAlmostEqual(g1, g2)

    def test_no_clipping(self):
        g = ar.phrase_gain(0.9, ref_peak=0.05)
        self.assertLessEqual(0.9 * g, 0.98 + 1e-9)

    def test_gain_capped(self):
        self.assertLessEqual(ar.phrase_gain(0.001, ref_peak=0.0001), 25.0)

    def test_silent_input_no_crash(self):
        self.assertGreater(ar.phrase_gain(0.0, ref_peak=0.12), 0.0)


class GainModeTests(unittest.TestCase):

    def test_phrase_mode_scales_each_phrase_to_target(self):
        g = ar.gain_for_phrase(0.25, 0.12, "phrase", 0.5, 25.0)
        self.assertAlmostEqual(0.25 * g, 0.5)

    def test_speech_mode_uses_reference_level(self):
        self.assertAlmostEqual(
            ar.gain_for_phrase(0.05, 0.12, "speech", 0.5, 25.0),
            ar.phrase_gain(0.05, 0.12, 0.5, 25.0))

    def test_silent_phrase_no_division_by_zero(self):
        self.assertEqual(ar.gain_for_phrase(0.0, 0.12, "phrase"), 1.0)


class InterjectionTests(unittest.TestCase):

    def test_run_of_interjections(self):
        self.assertEqual(ar.is_interjection_run("i mm-hmm well yeah yeah"),
                         (True, 5))

    def test_real_sentence_is_not_a_run(self):
        self.assertFalse(ar.is_interjection_run("да действительно это")[0])

    def test_empty(self):
        self.assertFalse(ar.is_interjection_run("")[0])


class FillerTests(unittest.TestCase):

    def test_phantom_run_dropped_even_when_loud(self):
        # Three or more interjections in a row are never dictation.
        self.assertTrue(ar.is_filler("I Mm-hmm Well Yeah Yeah", 2.5, 0.40,
                                     0.12, FILLERS))

    def test_one_word_dropped_only_when_quiet_or_short(self):
        self.assertTrue(ar.is_filler("Yeah.", 0.8, 0.15, 0.12, FILLERS))
        self.assertFalse(ar.is_filler("Yeah.", 3.0, 0.50, 0.12, FILLERS))

    def test_real_russian_sentence_kept(self):
        self.assertFalse(ar.is_filler("Да, действительно, это неправильно.",
                                      3.0, 0.5, 0.12, FILLERS))

    def test_known_stock_phrase_on_short_segment(self):
        self.assertTrue(ar.is_filler("Дякую", 1.0, 0.5, 0.12, FILLERS))

    def test_star_remark_dropped(self):
        self.assertTrue(ar.is_filler("*breath*", 1.0, 0.1, 0.12, FILLERS))

    def test_stock_phrase_loud_long_kept(self):
        self.assertFalse(ar.is_filler("Так", 3.0, 0.5, 0.12, FILLERS))


if __name__ == "__main__":
    unittest.main()
