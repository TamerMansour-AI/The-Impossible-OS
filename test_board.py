"""Regression tests for the example and refusal paths."""
import subprocess
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

from board import load, replay

ROOT = Path(__file__).resolve().parent


class BoardTests(unittest.TestCase):
    def setUp(self):
        self.plan = load(ROOT / "plan.json")
        self.events = load(ROOT / "journal.json")

    def stage(self, count):
        return replay(self.plan, self.events[:count])

    def test_demo(self):
        first = self.stage(8).report()
        self.assertEqual(first["handoffs"][0]["inputs"]["audit"]["id"], "p1")
        self.assertEqual(first["metrics"]["deliveries"]["value"], 0)
        self.assertIsNone(first["metrics"]["minutes"])
        done = replay(self.plan, self.events + load(ROOT / "finish.json")).report()
        self.assertEqual((done["accepted"], done["budget"]["spent"]), (2, 4))
        self.assertEqual(done["handoffs"], [])

    def test_cycle_and_missing_dependency(self):
        for name in ["brief", "missing"]:
            self.plan["tasks"]["audit"]["depends"] = [name]
            with self.assertRaises(ValueError):
                self.stage(0)

    def test_no_execution_before_review(self):
        for stage in [0, 1, 6]:
            b = self.stage(stage)
            self.assertEqual(b.options("brief")["reason"], "dependency")
            with self.assertRaises(ValueError):
                b.record(load(ROOT / "finish.json")[0])

    def test_reserve(self):
        self.plan["reserve"] = 8
        self.assertEqual(self.stage(1).free, 0)
        self.assertEqual(self.stage(2).options("audit")["reason"], "budget")
        with self.assertRaises(ValueError):
            self.stage(4)

    def test_stale_wrong_and_empty_receipts(self):
        b = self.stage(5)
        before = b.report()
        for patch in [dict(assignment="a1"), dict(worker="w1"), dict(engine="local"),
                      dict(cost=True), dict(cost=-1), dict(cost=5), dict(cost=None),
                      dict(evidence={"sum":"5"}), dict(evidence={"sum":"5","scope":" "})]:
            with self.assertRaises(ValueError):
                b.record(dict(self.events[5], **patch))
            self.assertEqual(b.report(), before)
        b.record(self.events[5])
        self.assertEqual((b.held, b.spent), (0, 3))

    def test_advisory_reply_and_independence(self):
        self.plan["workers"]["w1"]["roles"].append("review")
        self.events[2]["available"] = True
        for patch in [dict(answers={}), dict(reviewer="w1"), dict(reviewer="w2"),
                      dict(receipt="x1"), dict(note=" ")]:
            with self.assertRaises(ValueError):
                self.stage(6).record(dict(self.events[6], **patch))

    def test_revision_preserves_cost(self):
        b = self.stage(6)
        b.record(dict(self.events[6], op="revise"))
        self.assertEqual((b.options("audit")["reason"], b.spent), ("ready", 3))
        self.assertEqual(b.options("brief")["reason"], "dependency")

    def test_pausing_does_not_cancel_reservation(self):
        b = self.stage(1)
        b.record(self.events[2])
        self.assertEqual(b.held, 4)
        b.record(self.events[1])
        self.assertEqual(b.report()["handoffs"][0]["worker"], "w2")

    def test_parallel_suggestions(self):
        tasks = self.plan["tasks"]
        tasks["brief"]["depends"] = []
        tasks["extra"] = deepcopy(tasks["brief"])
        b = self.stage(0)
        self.assertEqual([x["worker"] for x in b.report()["handoffs"]], ["w1", "w2"])
        b.record(load(ROOT / "finish.json")[0])
        self.assertEqual(b.options("extra")["reason"], "staff")

    def test_wrong_engine(self):
        with self.assertRaises(ValueError):
            self.stage(0).record(dict(self.events[0], engine="manual"))

    def test_repeat_id(self):
        with self.assertRaises(ValueError):
            self.stage(2).record(self.events[0])

    def test_export_and_duplicate_keys(self):
        with tempfile.TemporaryDirectory(dir=ROOT) as d:
            out = Path(d) / "snapshot.json"
            args = [sys.executable, "-B", "board.py", "plan.json", "journal.json", "--out", str(out)]
            subprocess.run(args, cwd=ROOT, check=True)
            self.assertEqual(load(out), self.stage(8).report())
            self.assertNotEqual(subprocess.run(args, cwd=ROOT, capture_output=True).returncode, 0)
            self.assertEqual(load(out), self.stage(8).report())
            out.write_text('{"id":1,"id":2}', encoding="utf-8")
            with self.assertRaises(ValueError):
                load(out)


if __name__ == "__main__":
    unittest.main()
