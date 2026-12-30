import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).parent
SOON = int(time.time()) + 3600


def claude(five, seven, resets=SOON):
    return {"rate_limits": {"five_hour": {"used_percentage": five, "resets_at": resets}, "seven_day": {"used_percentage": seven, "resets_at": SOON + 90000}}}


class UsageTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.env = os.environ | {"COORDINATOR_USAGE": str(self.folder / "state/usage.json"), "COORDINATOR_TASKS": str(self.folder / "state/tasks.md"), "HERDR_PANE_ID": "w1:p1", "HOME": str(self.folder), "PATH": f"{self.folder}:/usr/bin:/bin"}
        self.omp(10)

    def omp(self, used):
        report = {"reports": [{"limits": [{"label": "5 hours", "window": {"resetsAt": SOON * 1000}, "amount": {"usedFraction": used / 100}}]}]}
        stub = self.folder / "omp"
        stub.write_text(f"#!/bin/sh\necho '{json.dumps(report)}'\n")
        stub.chmod(0o755)

    def run_script(self, *args, script="usage.py", data=None):
        result = subprocess.run([sys.executable, "-B", HERE / script, *args], env=self.env, input=json.dumps(data), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def levels(self):
        return [line.split()[1] for line in self.run_script().splitlines()]

    def test_levels_follow_the_fullest_window(self):
        self.assertEqual(self.levels(), ["unknown", "ok", "unknown"])
        for five, seven, level in ((79, 10, "ok"), (80, 10, "low"), (94, 10, "low"), (94, 95, "out")):
            self.run_script("save", data=claude(five, seven))
            self.assertEqual(self.levels()[0], level)
        self.omp(95)
        self.assertEqual(self.levels()[1], "out")

    def test_older_figures_do_not_replace_newer_ones(self):
        self.run_script("save", data=claude(96, 10))
        self.run_script("save", data=claude(50, 10))
        self.run_script("save", data=claude(99, 10, SOON - 18000))
        self.run_script("save", data={"rate_limits": None})
        self.assertIn("5 hours 96%", self.run_script())
        self.run_script("save", data=claude(3, 10, SOON + 18000))
        self.assertIn("5 hours 3%", self.run_script())

    def test_a_window_that_has_reset_counts_as_empty(self):
        self.run_script("save", data=claude(99, 10, int(time.time()) - 5))
        self.assertEqual(self.levels()[0], "ok")

    def test_a_failing_omp_is_unknown(self):
        (self.folder / "omp").write_text("#!/bin/sh\necho broken\nexit 1\n")
        self.assertEqual(self.levels()[1], "unknown")

    def test_codex_limits_come_from_its_newest_reply(self):
        folder = self.folder / ".codex/sessions/2026/12/30"
        folder.mkdir(parents=True)

        def reply(used):
            return json.dumps({"payload": {"type": "token_count", "rate_limits": {"primary": {"used_percent": used, "window_minutes": 300, "resets_at": SOON}, "secondary": None}}}) + "\n"

        (folder / "a.jsonl").write_text(reply(10) + reply(85) + '{"payload": {"text": "rate_limits"}}\n')
        os.utime(folder / "a.jsonl", (SOON - 9000, SOON - 9000))
        (folder / "b.jsonl").write_text('{"type": "session_meta", "payload": {}}\n')
        self.assertIn("codex: low (5 hours 85%", self.run_script())
        self.omp(95)
        self.run_script("save", data=claude(97, 10))
        self.assertNotIn("Move the coordinator", self.run_script("remind", "omp", script="task.py"))  # it never moves to Codex

    def test_the_reminder_shows_usage_only_from_low_on(self):
        self.assertNotIn("[usage]", self.run_script("remind", script="task.py"))
        self.omp(80)
        self.assertIn("omp: low", self.run_script("remind", script="task.py"))

    def test_the_reminder_moves_only_the_coordinator_whose_own_side_is_out(self):
        self.omp(95)
        self.assertIn("Move the coordinator", self.run_script("remind", "omp", script="task.py"))
        self.assertNotIn("Move the coordinator", self.run_script("remind", "claude", script="task.py"))
        self.assertNotIn("Move the coordinator", self.run_script("remind", script="task.py"))
        self.run_script("save", data={"rate_limits": {"five_hour": {"used_percentage": 97, "resets_at": time.time() + 3600}}})
        self.assertNotIn("Move the coordinator", self.run_script("remind", "omp", script="task.py"))

    def test_a_full_claude_conversation_moves_to_its_own_kind(self):
        def reminded(*entries):
            log = self.folder / "talk.jsonl"
            log.write_text("cut line\n" + "".join(json.dumps(entry) + "\n" for entry in entries))
            return "[context]" in self.run_script("remind", "claude", script="task.py", data={"transcript_path": str(log)})

        def reply(tokens, **more):
            return {"type": "assistant", "message": {"usage": {"input_tokens": 2, "cache_read_input_tokens": tokens}}} | more

        self.assertTrue(reminded(reply(155_000), {"type": "user", "message": {"content": 'about "usage" and "compact_boundary"'}}))
        self.assertFalse(reminded(reply(140_000), reply(155_000, isSidechain=True)))
        self.assertFalse(reminded(reply(155_000), {"type": "system", "subtype": "compact_boundary"}))
        self.assertFalse(reminded())
        self.assertNotIn("[context]", self.run_script("remind", "omp", "--context", "155000", script="task.py"))  # OMP compacts itself
        self.run_script("save", data={"rate_limits": {"five_hour": {"used_percentage": 97, "resets_at": time.time() + 3600}}})
        self.assertFalse(reminded(reply(155_000)))  # out of usage: it moves to the other kind instead


if __name__ == "__main__":
    unittest.main()
