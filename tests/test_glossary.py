"""Tests for glossary.py (hand forms, never, state/scope). Run from the app folder:
    python -I -m unittest discover -s tests -v
Pure functions only; touches no app file, no audio, no model.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import glossary  # noqa: E402

HEADER = "\t".join(glossary.COLUMNS)


def rows(*lines):
    return "\n".join([HEADER] + list(lines)) + "\n"


class GlossaryTests(unittest.TestCase):

    def test_hand_form_replaced_with_canonical(self):
        e, w = glossary.parse(rows(
            "victron\tVictron\tbrand\tvictoron|vectron\t\tyes\tstrip\tdictation\tyes\tapproved\t\t"))
        self.assertEqual(w, [])
        self.assertEqual(glossary.apply("the victoron box", e), "the Victron box")
        self.assertEqual(glossary.apply("Vectron is here", e), "Victron is here")

    def test_word_boundary_only(self):
        e, _ = glossary.parse(rows(
            "victron\tVictron\tbrand\tvictoron\t\tyes\tstrip\tdictation\tyes\tapproved\t\t"))
        self.assertEqual(glossary.apply("victoronic", e), "victoronic")

    def test_longest_form_wins(self):
        e, _ = glossary.parse(rows(
            "victron\tVictron\tbrand\tvictoron\t\tyes\tstrip\tdictation\tyes\tapproved\t\t",
            "victron-energy\tVictron Energy\tbrand\tvictoron energy\t\tyes\tstrip\tdictation\tyes\tapproved\t\t"))
        self.assertEqual(glossary.apply("victoron energy", e), "Victron Energy")

    def test_lone_name_not_matched_by_phrase_form(self):
        # R2.3: 'victor energy' must not make a lone name a brand hit.
        e, _ = glossary.parse(rows(
            "victron-energy\tVictron Energy\tbrand\tvictor energy\t\tyes\tstrip\tdictation\tyes\tapproved\t\t"))
        self.assertEqual(glossary.apply("Виктор пришёл", e), "Виктор пришёл")
        self.assertEqual(glossary.apply("victor energy", e), "Victron Energy")

    def test_never_blocks_only_that_form(self):
        e, _ = glossary.parse(rows(
            "pylontech\tPylontech\tbrand\tpylon|pilan tech\tpylon\tyes\tstrip\tdictation\tyes\tapproved\t\t"))
        self.assertEqual(glossary.apply("pylon", e), "pylon")
        self.assertEqual(glossary.apply("pilan tech", e), "Pylontech")

    def test_candidate_and_rejected_rows_inactive(self):
        e, _ = glossary.parse(rows(
            "a\tAlpha\tbrand\talfa\t\tyes\tstrip\tdictation\tyes\tcandidate\t\t",
            "b\tBeta\tbrand\tbeeta\t\tyes\tstrip\tdictation\tyes\trejected\t\t"))
        self.assertEqual(e, [])

    def test_meetings_scope_not_active_for_dictation(self):
        e, _ = glossary.parse(rows(
            "m\tSLB\tabbr\tsilbee\t\tno\tnone\tmeetings\tyes\tapproved\t\t"))
        self.assertEqual(e, [])

    def test_bad_header_rejected(self):
        e, w = glossary.parse("id\tcanonical\n1\tX\n")
        self.assertEqual(e, [])
        self.assertTrue(w and "header mismatch" in w[0])

    def test_short_form_warned_and_dropped(self):
        e, w = glossary.parse(rows(
            "x\tXy\tbrand\tab\t\tyes\tnone\tdictation\tno\tapproved\t\t"))
        self.assertTrue(any("shorter than 3" in x for x in w))
        self.assertEqual(e[0].heard, [])

    def test_load_missing_file_is_empty(self):
        e, w = glossary.load(os.path.join(os.path.dirname(__file__), "no-such.tsv"))
        self.assertEqual((e, w), ([], []))

    def test_cyrillic_hand_form(self):
        e, _ = glossary.parse(rows(
            "gh\tгестхаус\tterm\tкестхаус\t\tno\tkeep\tdictation\tno\tapproved\t\t"))
        self.assertEqual(glossary.apply("в кестхаус", e), "в гестхаус")




# ---------------------------------------------------------- generated layer
import tempfile  # noqa: E402

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "glossary_data")
CMU_PATH = os.path.join(DATA, "cmudict.dict")


def _cmu():
    import glossary_gen as gg
    if not os.path.exists(CMU_PATH):
        return None
    with open(CMU_PATH, encoding="utf-8") as fh:
        return gg.Cmudict().load_text(fh.read())


class GeneratedTests(unittest.TestCase):

    def _index(self, row, lexicon=(), hand=()):
        e, _ = glossary.parse(rows(row))
        return glossary.build_index(e, _cmu(), list(lexicon), hand), e

    def test_victron_energy_forms_generated(self):
        import glossary_gen as gg
        if _cmu() is None:
            self.skipTest("CMUdict not present")
        keys = gg.gen_keys("Victron Energy", ["victoron energy", "victor energy"], _cmu())
        for w in ["виктрон энерджи", "викторон энерджи", "викторон енерджі",
                  "виктор енерджи", "віктор енерджі", "віктрон енерджі"]:
            self.assertIn(gg.fold(w), keys, w)

    def test_log_only_does_not_change_text(self):
        idx, _ = self._index(
            "victron-energy\tVictron Energy\tbrand\tvictoron energy\t\tyes\tstrip\tdictation\tyes\tapproved\t\t")
        if len(idx) == 0:
            self.skipTest("no generated keys (CMUdict missing?)")
        text = "викторон энерджи"
        out, ev = glossary.apply_generated(text, idx)
        self.assertEqual(out, text)
        self.assertTrue(ev and ev[0].startswith("term-gen:") and "(log-only)" in ev[0])

    def test_promoted_replaces_text(self):
        idx, _ = self._index(
            "victron-energy\tVictron Energy\tbrand\tvictoron energy\t\tyes\tstrip\tdictation\tyes\tapproved\t2026-12-10\t")
        if len(idx) == 0:
            self.skipTest("no generated keys (CMUdict missing?)")
        out, ev = glossary.apply_generated("викторон энерджи", idx)
        self.assertEqual(out, "Victron Energy")
        self.assertTrue(ev[0].startswith("term:"))

    def test_lone_name_not_generated_from_phrase(self):
        idx, _ = self._index(
            "victron-energy\tVictron Energy\tbrand\tvictor energy\t\tyes\tstrip\tdictation\tyes\tapproved\t2026-12-10\t")
        out, _ = glossary.apply_generated("Виктор пришёл", idx)
        self.assertEqual(out, "Виктор пришёл")

    def test_never_blocks_generated_key(self):
        idx, _ = self._index(
            "pylontech\tPylontech\tbrand\tpylon tech\tпайлонтек\tyes\tstrip\tdictation\tyes\tapproved\t2026-12-10\t")
        if len(idx) == 0:
            self.skipTest("no generated keys (CMUdict missing?)")
        out, _ = glossary.apply_generated("пайлонтек", idx)
        self.assertEqual(out, "пайлонтек")

    def test_lexicon_gate_drops_ordinary_word(self):
        import glossary_gen as gg
        if _cmu() is None:
            self.skipTest("CMUdict not present")
        fd, lex = tempfile.mkstemp(suffix=".txt")
        os.close(fd)
        try:
            key_word = sorted(gg.gen_keys("Cerbo", [], _cmu()))[0]
            with open(lex, "w", encoding="utf-8") as fh:
                fh.write("%s 100\n" % key_word)
            idx, _ = self._index(
                "cerbo\tCerbo\tbrand\t\t\tyes\tstrip\tdictation\tno\tapproved\t\t", lexicon=[lex])
            self.assertNotIn(key_word, idx.keys)
            self.assertTrue(any(r[4] == "lexicon" for r in idx.dump_rows))
        finally:
            os.remove(lex)

    def test_short_generated_key_dropped(self):
        idx, _ = self._index(
            "xy\tXy\tbrand\t\t\tyes\tnone\tdictation\tno\tapproved\t\t")
        self.assertFalse(any(len(k) < glossary.MIN_GEN_LEN for k in idx.keys))

    def test_generate_no_creates_no_keys(self):
        idx, _ = self._index(
            "victron\tVictron\tbrand\tvictoron\t\tno\tstrip\tdictation\tyes\tapproved\t\t")
        self.assertEqual(len(idx), 0)


if __name__ == "__main__":
    unittest.main()
