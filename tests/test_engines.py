"""Tests for engines.py (registry v1, read-only). Run from the app folder:
    venv\\Scripts\\python.exe -I -m unittest discover -s tests -v
"""
import json
import os
import shutil
import sys
import tempfile
import unittest

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, APP)
import engines  # noqa: E402


class RegistryTests(unittest.TestCase):

    def test_real_registry_loads_clean(self):
        reg, warn = engines.load(os.path.join(APP, "engines.json"))
        self.assertEqual(warn, [])
        self.assertEqual(reg["default"], "parakeet-tdt-0.6b-v3-int8")
        self.assertEqual(len(reg["engines"]), 4)

    def test_missing_file(self):
        reg, warn = engines.load(os.path.join(APP, "no-such-engines.json"))
        self.assertIsNone(reg)
        self.assertTrue(warn)

    def test_broken_entry_dropped_others_kept(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "engines.json")
            with open(p, "w", encoding="utf-8") as fh:
                json.dump({"v": 1, "default": "a", "engines": [
                    {"id": "a", "display": "A", "enabled": True,
                     "runtime": {"env": "core"}, "load": {}, "languages": [],
                     "lang_report": "none", "lang_force": False,
                     "streaming": "none", "license": "x"},
                    {"id": "b", "display": "B"}]}, fh)
            reg, warn = engines.load(p)
            self.assertEqual([e["id"] for e in reg["engines"]], ["a"])
            self.assertTrue(any("'b'" in w for w in warn))
        finally:
            shutil.rmtree(d)

    def test_invalid_json(self):
        d = tempfile.mkdtemp()
        try:
            p = os.path.join(d, "engines.json")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("{not json")
            reg, warn = engines.load(p)
            self.assertIsNone(reg)
            self.assertTrue(warn)
        finally:
            shutil.rmtree(d)


class InstalledTests(unittest.TestCase):

    def setUp(self):
        self.reg, _ = engines.load(os.path.join(APP, "engines.json"))
        self.parakeet = self.reg["engines"][0]
        self.hub = tempfile.mkdtemp()
        self.snap = os.path.join(self.hub, "models--istupakov--parakeet-tdt-0.6b-v3-onnx",
                                 "snapshots", self.parakeet["load"]["revision"])
        os.makedirs(self.snap)

    def tearDown(self):
        shutil.rmtree(self.hub)

    def _write(self, name, size):
        with open(os.path.join(self.snap, name), "wb") as fh:
            fh.write(b"\0" * size)

    def test_not_installed_when_files_missing(self):
        self.assertFalse(engines.installed(self.parakeet, self.hub))
        ok, reason = engines.selectable(self.parakeet, self.hub)
        self.assertEqual((ok, reason), (False, "not installed"))

    def test_wrong_size_is_not_installed(self):
        self._write("vocab.txt", 10)  # expected 93939
        self._write("encoder-model.int8.onnx", 1)
        self._write("decoder_joint-model.int8.onnx", 1)
        self._write("config.json", 1)
        self.assertFalse(engines.installed(self.parakeet, self.hub))

    def test_installed_with_expected_sizes(self):
        self._write("encoder-model.int8.onnx", 652183999)
        self._write("decoder_joint-model.int8.onnx", 18202004)
        self._write("vocab.txt", 93939)
        self._write("config.json", 5)  # size null in registry: any size
        self.assertTrue(engines.installed(self.parakeet, self.hub))
        self.assertEqual(engines.selectable(self.parakeet, self.hub), (True, ""))

    def test_separate_runtime_reason_first(self):
        nemotron = [e for e in self.reg["engines"] if e["id"].startswith("nemotron")][0]
        self.assertEqual(engines.selectable(nemotron, self.hub),
                         (False, "needs a separate runtime"))

    def test_core_engine_without_files_reports_not_installed(self):
        gigaam = [e for e in self.reg["engines"] if e["id"].startswith("gigaam")][0]
        self.assertEqual(engines.selectable(gigaam, self.hub),
                         (False, "not installed"))


class LanguageSummaryTests(unittest.TestCase):

    def setUp(self):
        self.reg, _ = engines.load(os.path.join(APP, "engines.json"))

    def test_parakeet_user_languages_first_then_count(self):
        p = self.reg["engines"][0]
        self.assertEqual(engines.language_summary(p, ["uk", "ru", "en"]), "uk ru en +22")

    def test_missing_language_named(self):
        gigaam = [e for e in self.reg["engines"] if e["id"].startswith("gigaam")][0]
        self.assertEqual(engines.language_summary(gigaam, ["uk", "ru", "en"]),
                         "ru en · no uk")


class NoLanguageSummaryTests(unittest.TestCase):

    def test_engine_without_listed_languages(self):
        canary = {"languages": []}
        self.assertEqual(engines.language_summary(canary, ["uk", "ru", "en"]),
                         "no uk ru en")



if __name__ == "__main__":
    unittest.main()
