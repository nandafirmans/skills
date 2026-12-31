#!/usr/bin/env python3
"""The coordinator's task list: one Markdown table shared by every coordinator on this machine."""

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

sys.dont_write_bytecode = True  # no __pycache__ in the skill folder
import usage

FILE = Path(os.environ.get("COORDINATOR_TASKS") or Path.home() / ".local/state/coordinator/tasks.md")
FIELDS = ["id", "status", "task", "note", "worker", "coordinator", "updated", "details", "options", "log", "group"]
SHOWN = [*FIELDS[:7], "group"]  # what one line of the list holds
SKILL = Path(__file__).resolve().with_name("SKILL.md")
REMINDER = (
    "[coordinator] Delegate: hand work to a worker, do not do it yourself. Answer questions and report directly. "
    "First put every request of this message in the task list: a new task, or --you on the task it follows up. "
    "Start each part of your reply with the task or the question it answers."
)
FULL = int(os.environ.get("COORDINATOR_FULL") or 150_000)  # tokens from which a Claude Code coordinator moves to a fresh session, and a closed worker is not reopened
MOVED = "moved to "  # starts the loaded file of a coordinator that was replaced
BREAK = "<br>"  # a line break inside a table cell
PIPE = "&#124;"  # a | inside a table cell, which would otherwise end it
STATUSES = ["needs-you", "doing", "queued", "todo", "done"]
DELETED = "deleted"  # hidden everywhere; the row stays, so that its id is never used again
CLOSED = ("done", DELETED)
TIME = "%Y-%m-%d %H:%M"
DETAIL_LABELS = ("For", "Done", "Checked", "Next")
DECISION_LABELS = ("For", "Done", "Needed from you", "After that")


def cells(line):
    return [cell.strip().replace(PIPE, "|") for cell in line.strip().strip("|").split("|")]


def load():
    if not FILE.exists():
        return []
    rows = [cells(line) for line in FILE.read_text().splitlines() if line.startswith("|")]
    # Rows written before details, options, the log and the group existed are shorter.
    return [dict.fromkeys(FIELDS, "") | dict(zip(FIELDS, row)) for row in rows if 7 <= len(row) <= len(FIELDS) and row[0].isdigit()]


def clean(text):
    lines = (" ".join(line.split()) for line in text.replace(BREAK, " ").strip().splitlines())
    return BREAK.join(lines)


def format_details(text, status):
    labels = DECISION_LABELS if status == "needs-you" else DETAIL_LABELS
    lines = clean(text).split(BREAK)
    if len(lines) == len(labels) and all(
        line.startswith(f"{label}: ") for label, line in zip(labels, lines)
    ):
        return BREAK.join(lines)
    template = "\n".join(f"{label}: <text>" for label in labels)
    raise ValueError(f"expected four non-empty --details lines in this order:\n{template}")


def save(tasks):
    lines = ["# Coordinator tasks", "", f"| {' | '.join(FIELDS)} |", f"|{'---|' * len(FIELDS)}"]
    lines += [f"| {' | '.join(task[field].replace('|', PIPE) for field in FIELDS)} |" for task in tasks]
    draft = FILE.with_suffix(".tmp")
    draft.write_text("\n".join(lines) + "\n")
    draft.replace(FILE)


def loaded(pane=None):
    """Return the file noting which version of the skill a pane's coordinator has read, or which pane took over from it."""
    return FILE.parent / "loaded" / (pane or os.environ.get("HERDR_PANE_ID", "none")).replace("/", "_")


def version():
    return hashlib.sha256(SKILL.read_bytes()).hexdigest()


def context(transcript):
    """Return how many tokens a Claude Code or OMP conversation holds, from its last reply; 0 when that is not known."""
    try:
        with open(transcript, "rb") as file:
            file.seek(max(0, os.path.getsize(transcript) - 4_000_000))  # the end is enough, and these files grow large
            lines = file.read().splitlines()
    except (OSError, TypeError):
        return 0
    for line in reversed(lines):
        if not any(key in line for key in (b'"usage"', b'"compact_boundary"')):
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue  # the first line may be cut
        if entry.get("subtype") == "compact_boundary":
            return 0  # the last reply is from before the summary
        message = entry.get("message") or {}
        used = message.get("usage") if "assistant" in (entry.get("type"), message.get("role")) and not entry.get("isSidechain") else None
        if used:
            return sum(used.get(name) or 0 for name in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "input", "cacheRead", "cacheWrite"))
    return 0


def opencode_context(session):
    """The same for an OpenCode conversation, which is in a database instead of a file."""
    try:
        with contextlib.closing(sqlite3.connect(f"file:{Path.home()}/.local/share/opencode/opencode.db?mode=ro", uri=True)) as db:
            row = db.execute("select data from session_message where session_id = ? and type = 'assistant' order by seq desc limit 1", (session,)).fetchone()
        used = json.loads(row[0])["tokens"]
        return used["input"] + used["cache"]["read"] + used["cache"]["write"]
    except (sqlite3.Error, ValueError, KeyError, TypeError):
        return 0


def keep(name):
    """Note a worker's conversation under each open task it is on, so that a follow-up can go on in it."""
    tasks = [task for task in load() if task["status"] not in CLOSED and name in re.split(r"[\s,]+", task["worker"])]
    result = subprocess.run(["herdr", "agent", "get", name], capture_output=True, text=True)
    try:
        agent = json.loads(result.stdout)["result"]["agent"]
        line = "\t".join([name, agent["agent"], agent["agent_session"]["value"], agent["cwd"]])
    except (ValueError, KeyError, TypeError):
        return  # an agent without a conversation herdr knows
    for task in tasks:
        file = sessions(task["id"])
        file.parent.mkdir(parents=True, exist_ok=True)
        others = [old for old in file.read_text().splitlines() if old.split("\t")[2] != line.split("\t")[2]] if file.exists() else []
        file.write_text("\n".join([*others, line]) + "\n")


def sessions(task_id):
    """Return the file with the conversations of the workers a task has had."""
    return FILE.parent / "sessions" / task_id


def resumable(task_id):
    """Say for each worker a task has had how to reopen its conversation, or why to start a new one."""
    file = sessions(task_id)
    for line in file.read_text().splitlines() if file.exists() else []:
        name, side, session, cwd = line.split("\t")
        path = session if session.startswith("/") else next((Path.home() / ".claude/projects").glob(f"*/{session}.jsonl"), "")
        tokens = opencode_context(session) if side == "opencode" else context(path)
        if not Path(cwd).is_dir() or not tokens:
            yield f"{name}: gone, start a new worker"
        elif tokens >= FULL:
            yield f"{name}: too long ({tokens // 1000}k tokens), start a new worker"
        else:
            yield f"{name}: {side} {'--session=' if side == 'opencode' else '--resume='}{session} in {cwd} ({tokens // 1000}k tokens)"


def report(name):
    """Print a worker's last report, or the end of its screen when it wrote none, without the padding around it."""
    for source in (["recent-unwrapped", "--lines", "300"], ["visible"]):  # herdr reads back only in an agent that is idle
        result = subprocess.run(["herdr", "agent", "read", name, "--source", *source], capture_output=True, text=True)
        if "agent_not_idle" not in result.stdout + result.stderr:
            break
    if result.returncode:
        sys.exit(f"could not read {name}: {(result.stderr or result.stdout).strip()[:300]}")
    lines = [re.sub(r"[─━]{4,}| {3,}", "  ", line).rstrip() for line in result.stdout.splitlines()]
    lines = [line for line in lines if line.strip()]
    begins = max((n for n, line in enumerate(lines) if "Summary:" in line), default=None)
    lines = lines[-30:] if begins is None else lines[begins:]
    if len(lines) > 80:  # the start holds the report, the end a question asked after it
        lines[60:-20] = [f"[... {len(lines) - 80} lines cut; herdr agent read {name} shows them]"]
    print(f"[{name}]" + (" not idle, only what is on its screen:" if source == ["visible"] else ""), *lines, sep="\n")
    keep(name)


def remind(side=None, tokens=0):
    """Print the reminder for each prompt to a coordinator of kind `side`, and say when usage runs low, the conversation is full or the skill has changed since it was read."""
    known = loaded().read_text() if loaded().exists() else ""
    if known.startswith(MOVED):
        print(f"[coordinator] The coordinator in pane {known.removeprefix(MOVED)} took over from this one. Tell the user to go on there, and do nothing else.")
        return
    print(REMINDER)
    levels, text = usage.lines()
    if side == "claude" and tokens >= FULL and levels[0] != "out":  # OMP compacts its own conversation
        print(
            f"[context] This conversation holds {tokens // 1000}k tokens, and every step pays for all of them again. Record or answer this message first. "
            "Then do nothing else but Move the coordinator, under Usage in the coordinator skill, to a new one of your own kind: it does the work. "
            "Tasks that are `needs-you` move along, so do not wait for their answers."
        )
    if "low" in levels or "out" in levels:
        own = dict(zip(("claude", "omp"), levels))  # OpenCode only works, it never coordinates
        move = own.pop(side, None) == "out" and "out" not in own.values()
        print(f"[usage] {' | '.join(text)}. " + (
            "Your own side is out: once this message is in the task list, do nothing else but Move the coordinator, under Usage in the coordinator skill. The new coordinator hands off the workers."
            if move else "Follow Usage in the coordinator skill."))
    if known and known != version():
        print(f"The coordinator skill was updated after you read it. First read {SKILL} in full, run `python3 {Path(__file__).resolve()} start`, follow the new version from now on, and tell the user in one line that you reloaded it.")


@contextmanager
def locked():
    FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(FILE.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # several coordinators may write at once
        yield


def take_over(old):
    with locked():
        tasks = load()
        for task in tasks:
            if task["coordinator"] == old and task["status"] not in CLOSED:
                task["coordinator"] = os.environ.get("HERDR_PANE_ID", "")
        save(tasks)
    loaded(old).write_text(MOVED + os.environ.get("HERDR_PANE_ID", ""))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add", help="add a task and print its id")
    add.add_argument("task")
    change = commands.add_parser("set", help="change a task")
    change.add_argument("id")
    change.add_argument("--task")
    for command in (add, change):
        command.add_argument("--status", choices=STATUSES)
        command.add_argument("--note", help="one line: what is happening now, or what is needed from the user")
        command.add_argument("--details", help="For, Done, Checked, Next; for needs-you, use For, Done, Needed from you, After that")
        command.add_argument("--option", action="append", help="one answer the user can pick; repeat it, recommended one first")
        command.add_argument("--you", action="append", required=command is add, help="what the user said about this task, in their words")
        command.add_argument("--reply", help="what you answered them; without it, a new note is logged")
        command.add_argument("--group", required=command is add, help="short name of the repo it is about, or 'several repos'")
        command.add_argument("--worker", help="herdr agent name of the worker on it")
    commands.add_parser("delete", help="hide a task for good; for the user, from the popup").add_argument("id")
    start = commands.add_parser("start", help="note that this pane read the current skill, then print the list")
    start.add_argument("--from", dest="old", metavar="PANE", help="take over the open tasks of the coordinator in that pane")
    reminder = commands.add_parser("remind", help="print the reminder that the hook adds to each prompt; for claude, the hook's input comes on stdin")
    reminder.add_argument("side", nargs="?", choices=("claude", "omp"))
    reminder.add_argument("--context", type=int, default=0, help="tokens in the conversation, for omp")
    commands.add_parser("report", help="print the last report of each worker named").add_argument("workers", nargs="+")
    show = commands.add_parser("list", help="print open tasks and those done in the last 7 days")
    show.add_argument("--all", action="store_true", help="include older done tasks")
    commands.add_parser("show", help="print one task in full").add_argument("id")
    args = parser.parse_args()

    if args.command == "remind":
        tokens = args.context
        if args.side == "claude" and not sys.stdin.isatty():
            try:
                tokens = context(json.load(sys.stdin).get("transcript_path"))
            except (ValueError, AttributeError):
                pass
        return remind(args.side, tokens)
    if args.command == "report":
        for name in args.workers:
            report(name)
        return
    if args.command == "start":
        loaded().parent.mkdir(parents=True, exist_ok=True)
        if args.old and args.old != os.environ.get("HERDR_PANE_ID"):
            take_over(args.old)
        loaded().write_text(version())
        if gone := [f"{task['id']} {task['task']}" for task in load() if task["status"] == DELETED]:
            print(f"Deleted by the user, do not add again: {'; '.join(gone)}")
        args = parser.parse_args(["list"])

    if args.command == "list":
        week = (datetime.now() - timedelta(days=7)).strftime(TIME)
        for task in sorted((task for task in load() if task["status"] != DELETED), key=lambda task: STATUSES.index(task["status"])):
            if args.all or task["status"] != "done" or task["updated"] >= week:
                print(" | ".join(task[field] for field in SHOWN))
        return

    if args.command == "show":
        task = next((t for t in load() if t["id"] == args.id), None) or parser.error(f"no task {args.id}")
        for field in [*SHOWN, *(name for name in FIELDS if name not in SHOWN)]:
            print(f"{field}: {task[field].replace(BREAK, chr(10) + '  ')}")
        if earlier := list(resumable(task["id"])):
            print("conversations:", *earlier, sep="\n  ")
        return

    with locked():
        tasks = load()
        if args.command == "add":
            task = dict.fromkeys(FIELDS, "") | {"id": str(max((int(t["id"]) for t in tasks), default=0) + 1), "status": "todo"}
            tasks.append(task)
        else:
            task = next((t for t in tasks if t["id"] == args.id), None)
            if not task:
                parser.error(f"no task {args.id}")
            if task["status"] == DELETED:
                parser.error(f"the user deleted task {args.id}: stop the work on it and do not add it again")
        if args.command == "delete":
            task["status"], task["updated"] = DELETED, datetime.now().strftime(TIME)
            save(tasks)
            return
        before = task["note"]
        if args.status == "needs-you" and task["status"] != "needs-you" and not args.details:
            parser.error("needs-you requires --details: the user answers from the popup, without this conversation")
        if args.status or args.note:
            task["options"] = ""  # they answered the earlier question
        for field in ("task", "status", "note", "worker", "group"):
            value = getattr(args, field)
            if value is not None:
                task[field] = clean(value).replace(BREAK, " ")
        if args.details is not None:
            try:
                task["details"] = format_details(args.details, task["status"])
            except ValueError as error:
                parser.error(str(error))
        if args.option:
            task["options"] = BREAK.join(clean(option).replace(BREAK, " ") for option in args.option)
        if not task["details"]:
            parser.error("this task has no --details yet; see add --help for the required format")
        said = [("You", words) for words in args.you or []]
        reply = args.reply or (task["note"] if task["note"] != before else "")
        said += [("Coordinator", reply)] if reply else []
        now = datetime.now().strftime(TIME)
        lines = [f"{now} {who}: {clean(words).replace(BREAK, ' ')}" for who, words in said]
        task["log"] = BREAK.join(filter(None, [task["log"], *lines]))
        task["coordinator"] = os.environ.get("HERDR_PANE_ID", "")
        task["updated"] = now
        save(tasks)
    print(" | ".join(task[field] for field in SHOWN))


if __name__ == "__main__":
    main()
