import contextlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).with_name("task.py")
DETAILS = "For: Fix the issue\nDone: Not started\nChecked: Not run\nNext: Investigate"
DECISION = "For: Ship the fix\nDone: Merged a | b; checks passed\nNeeded from you: Approve push\nAfter that: Push the branch"


class TaskTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "state/tasks.md"
        self.env = os.environ | {"COORDINATOR_TASKS": str(self.file), "HERDR_PANE_ID": "w1:p1", "COORDINATOR_USAGE": str(self.file.with_name("usage.json")), "PATH": folder.name}

    def run_task(self, *args):
        return subprocess.run([sys.executable, "-B", SCRIPT, *args], env=self.env, stdin=subprocess.DEVNULL, capture_output=True, text=True)

    def test_add_change_and_list(self):
        self.assertEqual(self.run_task("list").stdout, "")
        self.run_task("add", "Fix a | b\nnow", "--group", "lib", "--details", DETAILS, "--you", "do it")
        self.run_task("add", "Second", "--group", "lib", "--status", "doing", "--worker", "dev-1", "--details", DETAILS, "--you", "do it")
        self.run_task("set", "2", "--status", "needs-you", "--note", "approve the commit", "--details", DECISION)
        lines = self.run_task("list").stdout.splitlines()
        self.assertTrue(lines[0].startswith("2 | needs-you | Second | approve the commit | dev-1 | w1:p1 | "))
        self.assertTrue(lines[1].startswith("1 | todo | Fix a | b now | "))

    def test_old_done_tasks_are_kept_but_hidden(self):
        self.run_task("add", "Old", "--group", "lib", "--status", "done", "--details", DETAILS, "--you", "do it")
        text = self.file.read_text()
        stamp = text.splitlines()[-1].split("|")[7].strip()
        self.file.write_text(text.replace(stamp, "2020-01-01 10:00"))
        self.assertEqual(self.run_task("list").stdout, "")
        self.assertIn("Old", self.run_task("list", "--all").stdout)

    def test_needs_you_takes_details_and_options_until_the_next_question(self):
        self.run_task("add", "One", "--group", "lib", "--details", DETAILS, "--you", "do it")
        self.assertNotEqual(self.run_task("set", "1", "--status", "needs-you", "--note", "push?").returncode, 0)
        self.assertEqual(self.run_task("set", "1", "--status", "needs-you", "--note", "push?", "--details", DECISION, "--option", "Push a | b", "--option", "Wait").returncode, 0)
        shown = self.run_task("show", "1").stdout
        saved_details = shown.split("details: ", 1)[1].split("\noptions: ", 1)[0]
        self.assertEqual([line.strip() for line in saved_details.splitlines()], DECISION.splitlines())
        self.assertIn("options: Push a | b\n  Wait\n", shown)
        self.assertNotIn("Push a | b", self.run_task("list").stdout)
        self.run_task("set", "1", "--status", "doing")
        self.assertNotIn("Push a | b", self.run_task("show", "1").stdout)

    def test_queued_tasks_are_listed_between_running_and_later_ones(self):
        for status in ("todo", "queued", "doing"):
            self.run_task("add", status, "--group", "lib", "--status", status, "--details", DETAILS, "--you", "do it")
        self.assertEqual([line.split(" | ")[1] for line in self.run_task("list").stdout.splitlines()], ["doing", "queued", "todo"])

    def test_rows_from_before_details_still_load(self):
        self.file.parent.mkdir()
        self.file.write_text("| 4 | todo | Old row | n | dev-1 | w1:p1 | 2026-12-28 17:10 |\n")
        self.run_task("set", "4", "--details", DETAILS)
        self.assertIn("details: For: Fix the issue", self.run_task("show", "4").stdout)

    def test_report_prints_the_last_report_only(self):
        screen = "Summary: from the brief\n" + "work\n" * 9 + f"\n● Summary: fixed{' ' * 90}\n  Next: none\n{'─' * 200}\n"
        stub = self.file.parent.parent / "herdr"
        stub.write_text(f"#!/bin/sh\n[ $3 = gone ] && echo no agent >&2 && exit 1\nprintf '%s' '{screen}'\n")
        stub.chmod(0o755)
        self.assertEqual(self.run_task("report", "dev-1").stdout, "[dev-1]\n● Summary: fixed\n  Next: none\n")
        stub.write_text("#!/bin/sh\nprintf 'line %s\\n' " + " ".join(map(str, range(70))) + "\n")
        self.assertEqual(self.run_task("report", "dev-1").stdout.splitlines()[1:], [f"line {n}" for n in range(40, 70)])
        for length, cut in ((79, 0), (120, 41)):  # a long review keeps its first findings, and says what is missing
            stub.write_text("#!/bin/sh\necho Summary: found\nprintf 'finding %s\\n' " + " ".join(map(str, range(length))) + "\n")
            shown = self.run_task("report", "rev-1").stdout.splitlines()[1:]
            self.assertEqual((shown[:2], shown[-1]), (["Summary: found", "finding 0"], f"finding {length - 1}"))
            self.assertEqual([line for line in shown if "cut" in line], [f"[... {cut} lines cut; herdr agent read rev-1 shows them]"] if cut else [])
            self.assertEqual(len(shown), 81 if cut else 80)
        stub.write_text("#!/bin/sh\n[ $5 = visible ] && echo Allow this command? && exit\necho '{\"error\":{\"code\":\"agent_not_idle\"}}'\nexit 1\n")
        self.assertEqual(self.run_task("report", "dev-1").stdout, "[dev-1] not idle, only what is on its screen:\nAllow this command?\n")
        stub.write_text("#!/bin/sh\necho no agent >&2\nexit 1\n")
        self.assertIn("could not read gone: no agent", self.run_task("report", "gone").stderr)

    def test_a_task_keeps_its_workers_conversations(self):
        folder = self.file.parent.parent
        log = folder / "omp.jsonl"
        log.write_text('{"type":"message","message":{"role":"assistant","usage":{"input":4000,"cacheRead":50000,"cacheWrite":0}}}\n')
        agent = '{"result":{"agent":{"agent":"omp","agent_session":{"value":"%s"},"cwd":"%s"}}}' % (log, folder)
        stub = folder / "herdr"
        stub.write_text(f"#!/bin/sh\n[ $2 = get ] && echo '{agent}' || echo Summary: fixed\n")
        stub.chmod(0o755)
        for name in ("Label", "Price"):  # one brief can hold several related tasks
            self.run_task("add", name, "--group", "lib", "--worker", "dev-1, rev-1", "--details", DETAILS, "--you", "do it")
        self.run_task("add", "Closed", "--group", "lib", "--status", "done", "--worker", "dev-1", "--details", DETAILS, "--you", "do it")
        self.run_task("report", "dev-1")
        self.run_task("report", "dev-1")
        for number in ("1", "2"):
            self.assertTrue(self.run_task("show", number).stdout.endswith(f"conversations:\n  dev-1: omp --resume={log} in {folder} (54k tokens)\n"))
        self.assertNotIn("conversations:", self.run_task("show", "3").stdout)
        self.env["COORDINATOR_FULL"] = "50000"
        self.assertIn("too long (54k tokens)", self.run_task("show", "2").stdout)
        log.unlink()
        self.assertIn("dev-1: gone", self.run_task("show", "2").stdout)

    def test_an_opencode_conversation_can_be_reopened(self):
        folder = self.file.parent.parent
        database = folder / ".local/share/opencode/opencode.db"
        database.parent.mkdir(parents=True)
        with contextlib.closing(sqlite3.connect(database)) as db, db:
            db.execute("create table session_message (session_id text, type text, seq integer, data text)")
            for seq, tokens in ((1, 9000), (2, 4000)):
                db.execute("insert into session_message values ('ses_1', 'assistant', ?, ?)", (seq, json.dumps({"tokens": {"input": tokens, "cache": {"read": 50000, "write": 0}}})))
        stub = folder / "herdr"
        stub.write_text(f'#!/bin/sh\n[ $2 = get ] && echo \'{{"result":{{"agent":{{"agent":"opencode","agent_session":{{"value":"ses_1"}},"cwd":"{folder}"}}}}}}\' || echo Summary: fixed\n')
        stub.chmod(0o755)
        self.env["HOME"] = str(folder)
        self.run_task("add", "Label", "--group", "lib", "--worker", "dev-1", "--details", DETAILS, "--you", "do it")
        self.run_task("report", "dev-1")
        self.assertIn(f"dev-1: opencode --session=ses_1 in {folder} (54k tokens)", self.run_task("show", "1").stdout)
        database.unlink()
        self.assertIn("dev-1: gone", self.run_task("show", "1").stdout)

    def test_every_new_task_names_its_group(self):
        self.assertNotEqual(self.run_task("add", "One", "--details", DETAILS, "--you", "do it").returncode, 0)
        self.run_task("add", "One", "--group", "lib", "--details", DETAILS, "--you", "do it")
        self.run_task("set", "1", "--note", "found more")
        self.assertTrue(self.run_task("list").stdout.endswith(" | lib\n"))
        self.run_task("set", "1", "--group", "several repos")
        self.assertTrue(self.run_task("list").stdout.endswith(" | several repos\n"))

    def test_every_task_needs_details(self):
        self.assertNotEqual(self.run_task("add", "Bare", "--group", "lib").returncode, 0)
        self.assertEqual(self.run_task("list").stdout, "")

    def test_each_task_keeps_its_conversation(self):
        self.assertNotEqual(self.run_task("add", "One", "--group", "lib", "--details", DETAILS).returncode, 0)
        self.run_task("add", "One", "--group", "lib", "--details", DETAILS, "--you", "fix a | b", "--note", "dev-1 is on it")
        self.run_task("set", "1", "--you", "also\non mobile", "--reply", "Added, same branch")
        self.run_task("set", "1", "--details", DETAILS.replace("Not started", "Implemented"), "--note", "dev-1 is on it")
        self.run_task("set", "1", "--status", "doing", "--note", "in review")
        log = self.run_task("show", "1").stdout.split("log: ")[1].splitlines()
        self.assertEqual(
            [line.strip()[17:] for line in log],
            ["You: fix a | b", "Coordinator: dev-1 is on it", "You: also on mobile", "Coordinator: Added, same branch", "Coordinator: in review"],
        )

    def test_reminder_says_when_the_skill_changed_since_it_was_read(self):
        copy = self.file.parent.parent / "skill"
        copy.mkdir()
        for name in ("task.py", "usage.py"):
            (copy / name).write_text(SCRIPT.with_name(name).read_text())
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

    def test_a_new_coordinator_takes_over_the_open_tasks(self):
        self.run_task("add", "Open", "--group", "lib", "--status", "doing", "--worker", "dev-1", "--details", DETAILS, "--you", "do it")
        self.run_task("add", "Finished", "--group", "lib", "--status", "done", "--details", DETAILS, "--you", "do it")
        self.env["HERDR_PANE_ID"] = "w2:p2"
        self.run_task("add", "Other", "--group", "lib", "--details", DETAILS, "--you", "do it")
        self.env["HERDR_PANE_ID"] = "w3:p3"
        self.assertIn("Open", self.run_task("start", "--from", "w1:p1").stdout)
        owners = [line.split(" | ")[5] for line in sorted(self.run_task("list", "--all").stdout.splitlines())]
        self.assertEqual(owners, ["w3:p3", "w1:p1", "w2:p2"])
        self.env["HERDR_PANE_ID"] = "w1:p1"
        self.assertIn("pane w3:p3 took over", self.run_task("remind").stdout)
        self.run_task("start")
        self.assertIn("Delegate", self.run_task("remind").stdout)

    def test_a_deleted_task_is_hidden_and_its_id_is_not_used_again(self):
        for name in ("Keep", "Drop"):
            self.run_task("add", name, "--group", "lib", "--details", DETAILS, "--you", "do it")
        self.assertEqual(self.run_task("delete", "2").returncode, 0)
        self.assertNotIn("Drop", self.run_task("list", "--all").stdout)
        before = self.file.read_text()
        result = self.run_task("set", "2", "--status", "doing")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("the user deleted task 2", result.stderr)
        self.assertNotEqual(self.run_task("delete", "9").returncode, 0)
        self.assertEqual(self.file.read_text(), before)
        self.assertIn("do not add again: 2 Drop\n", self.run_task("start").stdout)
        self.assertTrue(self.run_task("add", "New", "--group", "lib", "--details", DETAILS, "--you", "do it").stdout.startswith("3 "))

    def test_unknown_task_fails_and_changes_nothing(self):
        self.run_task("add", "One", "--group", "lib", "--details", DETAILS, "--you", "do it")
        before = self.file.read_text()
        self.assertNotEqual(self.run_task("set", "9", "--status", "done").returncode, 0)
        self.assertEqual(self.file.read_text(), before)

    def test_writes_at_the_same_time_all_land(self):
        jobs = [subprocess.Popen([sys.executable, "-B", SCRIPT, "add", f"T{n}", "--group", "lib", "--details", DETAILS, "--you", "do it"], env=self.env, stdout=subprocess.DEVNULL) for n in range(12)]
        self.assertEqual([job.wait() for job in jobs], [0] * 12)
        ids = [line.split(" | ")[0] for line in self.run_task("list").stdout.splitlines()]
        self.assertEqual(sorted(map(int, ids)), list(range(1, 13)))


    def test_rejects_unstructured_or_incomplete_details_without_saving(self):
        invalid = self.run_task("add", "One", "--group", "lib", "--details", "Free text", "--you", "do it")
        self.assertNotEqual(invalid.returncode, 0)
        self.assertIn("For: <text>", invalid.stderr)
        self.assertEqual(self.run_task("list").stdout, "")
        self.run_task("add", "One", "--group", "lib", "--details", DETAILS, "--you", "do it")
        before = self.file.read_text()
        incomplete = DETAILS.replace("Checked: Not run", "Checked:")
        result = self.run_task("set", "1", "--details", incomplete, "--note", "new note")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.file.read_text(), before)
        result = self.run_task("set", "1", "--status", "needs-you", "--details", DETAILS)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Needed from you: <text>", result.stderr)
        self.assertEqual(self.file.read_text(), before)

    def test_note_update_preserves_legacy_free_text_details(self):
        self.file.parent.mkdir()
        self.file.write_text("| 4 | todo | Old row | n | dev-1 | w1:p1 | 2026-12-28 17:10 | Old free text |\n")
        self.assertEqual(self.run_task("set", "4", "--note", "new note").returncode, 0)
        self.assertIn("details: Old free text\n", self.run_task("show", "4").stdout)


if __name__ == "__main__":
    unittest.main()
