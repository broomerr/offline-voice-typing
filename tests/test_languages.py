"""Tests for languages.py (language selection). Run from the app folder:
    venv\\Scripts\\python.exe -I -m unittest discover -s tests -v
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import languages  # noqa: E402


class LanguageTests(unittest.TestCase):

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.p = os.path.join(self.d, "languages.json")

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_parse_list_order_and_unknown(self):
        self.assertEqual(languages.parse_list("en, uk,xx,ru,uk"), ["en", "uk", "ru"])

    def test_parse_list_empty_gives_default(self):
        self.assertEqual(languages.parse_list(""), ["uk", "ru", "en"])

    def test_missing_file_uses_default(self):
        self.assertEqual(languages.read(self.p, ["uk", "ru", "en"]),
                         (["uk", "ru", "en"], "default"))

    def test_roundtrip(self):
        languages.write(self.p, ["en", "uk"])
        self.assertEqual(languages.read(self.p, ["uk"]), (["en", "uk"], "file"))

    def test_empty_selection_refused(self):
        with self.assertRaises(ValueError):
            languages.write(self.p, ["xx"])
        self.assertFalse(os.path.exists(self.p))

    def test_invalid_file_falls_back(self):
        with open(self.p, "w", encoding="utf-8") as fh:
            fh.write("{broken")
        self.assertEqual(languages.read(self.p, ["uk", "ru", "en"]),
                         (["uk", "ru", "en"], "invalid"))

    def test_wrong_version_falls_back(self):
        with open(self.p, "w", encoding="utf-8") as fh:
            json.dump({"v": 2, "langs": ["en"]}, fh)
        self.assertEqual(languages.read(self.p, ["uk"]), (["uk"], "invalid"))

    def test_cloud_hint_rule(self):
        self.assertEqual(languages.cloud_hint(["ru"]), ("ru", True))
        self.assertEqual(languages.cloud_hint(["uk", "ru", "en"]), (None, True))

    def test_selection_rereads_on_change(self):
        languages.write(self.p, ["en"])
        sel = languages.Selection(self.p, ["uk"])
        self.assertEqual(sel.current(), ["en"])
        languages.write(self.p, ["ru", "uk"])
        # force a new mtime so the change is seen on coarse file systems
        st = os.stat(self.p)
        os.utime(self.p, (st.st_atime, st.st_mtime + 5))
        self.assertEqual(sel.current(), ["ru", "uk"])

    def test_selection_missing_file_is_default(self):
        sel = languages.Selection(self.p, ["uk", "ru", "en"])
        self.assertEqual(sel.current(), ["uk", "ru", "en"])
        self.assertEqual(sel.source, "default")




class ToggleTests(unittest.TestCase):

    def test_add_and_remove_keep_order(self):
        self.assertEqual(languages.toggle(["uk", "en"], "ru"), (["uk", "ru", "en"], None))
        self.assertEqual(languages.toggle(["uk", "ru", "en"], "ru"), (["uk", "en"], None))

    def test_last_language_cannot_be_removed(self):
        new, err = languages.toggle(["en"], "en")
        self.assertEqual(new, ["en"])
        self.assertIsNotNone(err)

    def test_unknown_code(self):
        new, err = languages.toggle(["en"], "de")
        self.assertIsNotNone(err)


if __name__ == "__main__":
    unittest.main()
