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


if __name__ == "__main__":
    unittest.main()
