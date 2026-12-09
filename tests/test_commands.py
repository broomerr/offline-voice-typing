"""Tests for commands.py (command channel rules). Run from the app folder:
    venv\\Scripts\\python.exe -I -m unittest discover -s tests -v
"""
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import commands  # noqa: E402

PID, CT, NOW = 4242, 133000000000000000, 1000.0


def cmd(**kw):
    base = {"v": 1, "id": "abc", "ts": NOW, "target_pid": PID, "target_ctime": CT,
            "action": "dictation", "value": "on"}
    base.update(kw)
    return base


class CommandTests(unittest.TestCase):

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d)

    def test_purge_removes_all_and_counts(self):
        for n in ("a.json", "b.json"):
            open(os.path.join(self.d, n), "w").close()
        self.assertEqual(commands.purge(self.d), 2)
        self.assertEqual(os.listdir(self.d), [])

    def test_pending_is_time_ordered_and_skips_dotfiles(self):
        for n in ("0002-x.json", ".tmp-0001.json", "0001-y.json", "readme.txt"):
            open(os.path.join(self.d, n), "w").close()
        names = [os.path.basename(p) for p in commands.pending(self.d)]
        self.assertEqual(names, ["0001-y.json", "0002-x.json"])

    def test_valid_dictation_on(self):
        self.assertEqual(commands.check(cmd(), PID, CT, NOW), (None, None))

    def test_mark_and_quit_need_no_value(self):
        self.assertEqual(commands.check(cmd(action="mark", value=None), PID, CT, NOW), (None, None))
        self.assertEqual(commands.check(cmd(action="quit", value=None), PID, CT, NOW), (None, None))

    def test_wrong_target_pid_or_ctime(self):
        self.assertEqual(commands.check(cmd(), PID + 1, CT, NOW), ("rejected", "target"))
        self.assertEqual(commands.check(cmd(), PID, CT + 1, NOW), ("rejected", "target"))

    def test_stale_old_and_future(self):
        self.assertEqual(commands.check(cmd(ts=NOW - 11), PID, CT, NOW), ("rejected", "stale"))
        self.assertEqual(commands.check(cmd(ts=NOW + 3), PID, CT, NOW), ("rejected", "stale"))
        self.assertEqual(commands.check(cmd(ts=NOW - 9), PID, CT, NOW), (None, None))

    def test_unknown_action_and_bad_value(self):
        self.assertEqual(commands.check(cmd(action="format"), PID, CT, NOW), ("rejected", "unknown"))
        self.assertEqual(commands.check(cmd(value="maybe"), PID, CT, NOW), ("rejected", "bad"))

    def test_bad_structure(self):
        self.assertEqual(commands.check(None, PID, CT, NOW), ("rejected", "bad"))
        self.assertEqual(commands.check({"v": 2}, PID, CT, NOW), ("rejected", "bad"))
        self.assertEqual(commands.check({"v": 1, "action": "mark"}, PID, CT, NOW),
                         ("rejected", "bad"))

    def test_broken_json_reads_as_none(self):
        p = os.path.join(self.d, "0001-z.json")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write("{oops")
        data, cid = commands.read_command(p)
        self.assertIsNone(data)
        self.assertEqual(cid, "0001-z.json")

    def test_ack_keeps_newest_eight(self):
        acks = []
        for i in range(10):
            acks = commands.ack(acks, "id%d" % i, "mark", "ok", None, float(i))
        self.assertEqual(len(acks), commands.ACK_KEEP)
        self.assertEqual(acks[-1]["id"], "id9")


class DebugExpiryTests(unittest.TestCase):

    def test_fifteen_minutes_then_expired(self):
        until = 1000.0 + 15 * 60
        self.assertFalse(commands.debug_expired(until, until - 1))
        self.assertTrue(commands.debug_expired(until, until))

    def test_until_off_never_expires(self):
        self.assertFalse(commands.debug_expired(float("inf"), 10 ** 12))

    def test_off_is_not_expired(self):
        self.assertFalse(commands.debug_expired(None, 10 ** 12))

    def test_minutes_validated(self):
        ok = dict(cmd(action="debug", value="on", minutes=15))
        self.assertEqual(commands.check(ok, PID, CT, NOW), (None, None))
        bad = dict(cmd(action="debug", value="on", minutes=7))
        self.assertEqual(commands.check(bad, PID, CT, NOW), ("rejected", "bad"))


if __name__ == "__main__":
    unittest.main()
