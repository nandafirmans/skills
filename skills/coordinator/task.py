#!/usr/bin/env python3
"""The coordinator's task list: one Markdown table shared by every coordinator on this machine."""

import argparse
import fcntl
import os
from datetime import datetime, timedelta
from pathlib import Path

FILE = Path(os.environ.get("COORDINATOR_TASKS") or Path.home() / ".local/state/coordinator/tasks.md")
FIELDS = ["id", "status", "task", "note", "worker", "coordinator", "updated"]
STATUSES = ["needs-you", "doing", "todo", "done"]
TIME = "%Y-%m-%d %H:%M"


def cells(line):
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def load():
    if not FILE.exists():
        return []
    rows = [cells(line) for line in FILE.read_text().splitlines() if line.startswith("|")]
    return [dict(zip(FIELDS, row)) for row in rows if len(row) == len(FIELDS) and row[0].isdigit()]


def save(tasks):
    lines = ["# Coordinator tasks", "", f"| {' | '.join(FIELDS)} |", f"|{'---|' * len(FIELDS)}"]
    lines += [f"| {' | '.join(task[field] for field in FIELDS)} |" for task in tasks]
    draft = FILE.with_suffix(".tmp")
    draft.write_text("\n".join(lines) + "\n")
    draft.replace(FILE)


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
        command.add_argument("--note", help="what is happening now, or what is needed from the user")
        command.add_argument("--worker", help="herdr agent name of the worker on it")
    show = commands.add_parser("list", help="print open tasks and those done in the last 7 days")
    show.add_argument("--all", action="store_true", help="include older done tasks")
    args = parser.parse_args()

    if args.command == "list":
        week = (datetime.now() - timedelta(days=7)).strftime(TIME)
        for task in sorted(load(), key=lambda task: STATUSES.index(task["status"])):
            if args.all or task["status"] != "done" or task["updated"] >= week:
                print(" | ".join(task[field] for field in FIELDS))
        return

    FILE.parent.mkdir(parents=True, exist_ok=True)
    with open(FILE.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)  # several coordinators may write at once
        tasks = load()
        if args.command == "add":
            task = dict.fromkeys(FIELDS, "") | {"id": str(max((int(t["id"]) for t in tasks), default=0) + 1), "status": "todo"}
            tasks.append(task)
        else:
            task = next((t for t in tasks if t["id"] == args.id), None)
            if not task:
                parser.error(f"no task {args.id}")
        for field in ("task", "status", "note", "worker"):
            value = getattr(args, field)
            if value is not None:
                task[field] = " ".join(value.replace("|", "/").split())
        task["coordinator"] = os.environ.get("HERDR_PANE_ID", "")
        task["updated"] = datetime.now().strftime(TIME)
        save(tasks)
    print(" | ".join(task[field] for field in FIELDS))


if __name__ == "__main__":
    main()
