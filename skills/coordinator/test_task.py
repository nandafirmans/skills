import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("task.py")


class TaskTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "state/tasks.md"
        self.env = os.environ | {"COORDINATOR_TASKS": str(self.file), "HERDR_PANE_ID": "w1:p1"}

    def run_task(self, *args):
        return subprocess.run([sys.executable, "-B", SCRIPT, *args], env=self.env, capture_output=True, text=True)

    def test_add_change_and_list(self):
        self.assertEqual(self.run_task("list").stdout, "")
        self.run_task("add", "Fix a | b\nnow")
        self.run_task("add", "Second", "--status", "doing", "--worker", "dev-1")
        self.run_task("set", "2", "--status", "needs-you", "--note", "approve the commit")
        lines = self.run_task("list").stdout.splitlines()
        self.assertTrue(lines[0].startswith("2 | needs-you | Second | approve the commit | dev-1 | w1:p1 | "))
        self.assertTrue(lines[1].startswith("1 | todo | Fix a / b now | "))

    def test_old_done_tasks_are_kept_but_hidden(self):
        self.run_task("add", "Old", "--status", "done")
        text = self.file.read_text()
        stamp = text.splitlines()[-1].split("|")[-2].strip()
        self.file.write_text(text.replace(stamp, "2020-01-01 10:00"))
        self.assertEqual(self.run_task("list").stdout, "")
        self.assertIn("Old", self.run_task("list", "--all").stdout)

    def test_unknown_task_fails_and_changes_nothing(self):
        self.run_task("add", "One")
        before = self.file.read_text()
        self.assertNotEqual(self.run_task("set", "9", "--status", "done").returncode, 0)
        self.assertEqual(self.file.read_text(), before)

    def test_writes_at_the_same_time_all_land(self):
        jobs = [subprocess.Popen([sys.executable, "-B", SCRIPT, "add", f"T{n}"], env=self.env, stdout=subprocess.DEVNULL) for n in range(12)]
        self.assertEqual([job.wait() for job in jobs], [0] * 12)
        ids = [line.split(" | ")[0] for line in self.run_task("list").stdout.splitlines()]
        self.assertEqual(sorted(map(int, ids)), list(range(1, 13)))


if __name__ == "__main__":
    unittest.main()
