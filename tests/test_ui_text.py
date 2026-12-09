"""Tests for ui_text.py (tray strings). Run from the app folder:
    venv\\Scripts\\python.exe -I -m unittest discover -s tests -v
"""
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import ui_text  # noqa: E402

PLACEHOLDER = re.compile(r"\{(\w+)\}")


class UiTextTests(unittest.TestCase):

    def test_same_keys_in_every_language(self):
        en = set(ui_text.STRINGS["en"])
        for lang in ui_text.LANGS:
            self.assertEqual(set(ui_text.STRINGS[lang]), en, lang)

    def test_same_placeholders_per_key(self):
        for key, text in ui_text.STRINGS["en"].items():
            want = set(PLACEHOLDER.findall(text))
            for lang in ("ru", "uk"):
                self.assertEqual(set(PLACEHOLDER.findall(ui_text.STRINGS[lang][key])),
                                 want, (lang, key))

    def test_detect_lang(self):
        self.assertEqual(ui_text.detect_lang("ru"), "ru")
        self.assertEqual(ui_text.detect_lang("auto", 0x0419), "ru")
        self.assertEqual(ui_text.detect_lang("auto", 0x0422), "uk")
        self.assertEqual(ui_text.detect_lang("auto", 0x0407), "en")   # German system -> en
        self.assertEqual(ui_text.detect_lang("de"), "en")

    def test_t_fallbacks(self):
        self.assertEqual(ui_text.t("ru", "model.not_installed"), "не установлена")
        self.assertEqual(ui_text.t("xx", "model.not_installed"), "not installed")
        self.assertEqual(ui_text.t("ru", "no.such.key"), "no.such.key")

    def test_broken_format_falls_back_to_english(self):
        # Unbalanced placeholder in a translation must not raise.
        ui_text.STRINGS["ru"]["tmp.bad"] = "{s"
        ui_text.STRINGS["en"]["tmp.bad"] = "ok {s}"
        try:
            self.assertEqual(ui_text.t("ru", "tmp.bad", s=1), "ok 1")
        finally:
            del ui_text.STRINGS["ru"]["tmp.bad"]
            del ui_text.STRINGS["en"]["tmp.bad"]


class CoreKeysTests(unittest.TestCase):

    def test_every_core_key_used_exists_in_all_languages(self):
        import re as _re
        src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "dictate.py"),
                   encoding="utf-8").read()
        keys = set(_re.findall(r'_T\("([a-z_.]+)"', src))
        self.assertTrue(keys, "no _T keys found in dictate.py")
        for lang in ui_text.LANGS:
            for k in keys:
                self.assertIn(k, ui_text.STRINGS[lang], (lang, k))


if __name__ == "__main__":
    unittest.main()
