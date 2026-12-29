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
        self.run_task("add", "Fix a | b\nnow", "--details", "d", "--you", "do it")
        self.run_task("add", "Second", "--status", "doing", "--worker", "dev-1", "--details", "d", "--you", "do it")
        self.run_task("set", "2", "--status", "needs-you", "--note", "approve the commit", "--details", "x")
        lines = self.run_task("list").stdout.splitlines()
        self.assertTrue(lines[0].startswith("2 | needs-you | Second | approve the commit | dev-1 | w1:p1 | "))
        self.assertTrue(lines[1].startswith("1 | todo | Fix a | b now | "))

    def test_old_done_tasks_are_kept_but_hidden(self):
        self.run_task("add", "Old", "--status", "done", "--details", "d", "--you", "do it")
        text = self.file.read_text()
        stamp = text.splitlines()[-1].split("|")[7].strip()
        self.file.write_text(text.replace(stamp, "2020-01-01 10:00"))
        self.assertEqual(self.run_task("list").stdout, "")
        self.assertIn("Old", self.run_task("list", "--all").stdout)

    def test_needs_you_takes_details_and_options_until_the_next_question(self):
        self.run_task("add", "One", "--details", "d", "--you", "do it")
        self.assertNotEqual(self.run_task("set", "1", "--status", "needs-you", "--note", "push?").returncode, 0)
        self.run_task("set", "1", "--status", "needs-you", "--note", "push?", "--details", "Done:  a | b\n\nNeed: a push", "--option", "Push a | b", "--option", "Wait")
        shown = self.run_task("show", "1").stdout
        self.assertIn("details: Done: a | b\n  \n  Need: a push\n", shown)
        self.assertIn("options: Push a | b\n  Wait\n", shown)
        self.assertNotIn("Push a | b", self.run_task("list").stdout)
        self.run_task("set", "1", "--status", "doing")
        self.assertNotIn("Push a | b", self.run_task("show", "1").stdout)

    def test_rows_from_before_details_still_load(self):
        self.file.parent.mkdir()
        self.file.write_text("| 4 | todo | Old row | n | dev-1 | w1:p1 | 2026-12-28 17:10 |\n")
        self.run_task("set", "4", "--details", "more")
        self.assertIn("details: more", self.run_task("show", "4").stdout)

    def test_every_task_needs_details(self):
        self.assertNotEqual(self.run_task("add", "Bare").returncode, 0)
        self.assertEqual(self.run_task("list").stdout, "")

    def test_each_task_keeps_its_conversation(self):
        self.assertNotEqual(self.run_task("add", "One", "--details", "d").returncode, 0)  # the user's words are missing
        self.run_task("add", "One", "--details", "d", "--you", "fix a | b", "--note", "dev-1 is on it")
        self.run_task("set", "1", "--you", "also\non mobile", "--reply", "Added, same branch")
        self.run_task("set", "1", "--details", "new story", "--note", "dev-1 is on it")  # nothing new to tell
        self.run_task("set", "1", "--status", "doing", "--note", "in review")
        log = self.run_task("show", "1").stdout.split("log: ")[1].splitlines()
        self.assertEqual(
            [line.strip()[17:] for line in log],
            ["You: fix a | b", "Coordinator: dev-1 is on it", "You: also on mobile", "Coordinator: Added, same branch", "Coordinator: in review"],
        )

    def test_reminder_says_when_the_skill_changed_since_it_was_read(self):
        copy = self.file.parent.parent / "skill"
        copy.mkdir()
        (copy / "task.py").write_text(SCRIPT.read_text())
        (copy / "SKILL.md").write_text("one")

        def run(command):
            return subprocess.run([sys.executable, "-B", copy / "task.py", command], env=self.env, capture_output=True, text=True).stdout

        self.assertNotIn("updated", run("remind"))  # nothing read yet
        run("start")
        self.assertNotIn("updated", run("remind"))
        (copy / "SKILL.md").write_text("two")
        self.assertIn(f"First read {(copy / 'SKILL.md').resolve()}", run("remind"))
        run("start")
        self.assertNotIn("updated", run("remind"))

    def test_unknown_task_fails_and_changes_nothing(self):
        self.run_task("add", "One", "--details", "d", "--you", "do it")
        before = self.file.read_text()
        self.assertNotEqual(self.run_task("set", "9", "--status", "done").returncode, 0)
        self.assertEqual(self.file.read_text(), before)

    def test_writes_at_the_same_time_all_land(self):
        jobs = [subprocess.Popen([sys.executable, "-B", SCRIPT, "add", f"T{n}", "--details", "d", "--you", "do it"], env=self.env, stdout=subprocess.DEVNULL) for n in range(12)]
        self.assertEqual([job.wait() for job in jobs], [0] * 12)
        ids = [line.split(" | ")[0] for line in self.run_task("list").stdout.splitlines()]
        self.assertEqual(sorted(map(int, ids)), list(range(1, 13)))


if __name__ == "__main__":
    unittest.main()
