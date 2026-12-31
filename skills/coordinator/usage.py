#!/usr/bin/env python3
"""Print how much of each agent's usage limit is gone, so the coordinator can move work before it runs out."""

import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

LOW, OUT = 80, 95  # percent used: from LOW on the work moves to another agent, from OUT on the coordinator too
FILE = Path(os.environ.get("COORDINATOR_USAGE") or Path.home() / ".local/state/coordinator/claude-usage.json")
LABELS = {"five_hour": "5 hours", "seven_day": "7 days"}


def saved():
    try:
        return json.loads(FILE.read_text())
    except (OSError, ValueError):
        return {}


def save(status):
    """Keep the limits from Claude Code's status line input. Every open session sends its own, often older, figures."""
    known = saved()
    limits = dict(known)
    for name, new in (status.get("rate_limits") or {}).items():
        if not isinstance(new, dict) or new.get("used_percentage") is None or not new.get("resets_at"):
            continue
        old = limits.get(name)
        later = new["resets_at"] - old["resets_at"] if old else 61
        # Within one window usage only grows, so the higher figure is the newer one.
        if later > 60 or (later >= -60 and new["used_percentage"] > old["used_percentage"]):
            limits[name] = {"used_percentage": new["used_percentage"], "resets_at": new["resets_at"]}
    if limits != known:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        draft = FILE.with_suffix(f".{os.getpid()}")
        draft.write_text(json.dumps(limits))
        draft.replace(FILE)


def claude():
    return [(LABELS.get(name, name), limit["used_percentage"], limit["resets_at"]) for name, limit in saved().items()]


def omp():
    try:
        result = subprocess.run(["omp", "usage", "--json", "--redact", "--provider", "openai-codex"], capture_output=True, text=True, timeout=4)
        limits = [limit for report in json.loads(result.stdout)["reports"] for limit in report["limits"]]
        return [(limit["label"], limit["amount"]["usedFraction"] * 100, limit["window"]["resetsAt"] / 1000) for limit in limits]
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        return []


def opencode():
    """Ask the opencode-codex-usage plugin; it sends a tiny request to OpenAI to find out."""
    try:
        result = subprocess.run(["opencode-codex-usage", "--json", "--no-notify"], capture_output=True, text=True, timeout=4)
        report, found = json.loads(result.stdout), []
        for name, used in report["used"].items():
            minutes = report["windowMinutes"][name]
            left = sum(int(count) * {"d": 86400, "h": 3600, "m": 60}[unit] for count, unit in re.findall(r"(\d+)([dhm])", report["reset"][name]))
            found.append((f"{minutes // 1440} days" if minutes >= 1440 else f"{minutes // 60} hours", used, time.time() + left + 60))
        return found
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.TimeoutExpired):
        return []


def lines():
    """Return the level of each side, and one printable line for each."""
    levels, text = [], []
    with ThreadPoolExecutor() as pool:  # together, since OMP gives the reminder 5 seconds
        asked = [(side, pool.submit(ask)) for side, ask in (("claude", claude), ("omp", omp), ("opencode", opencode))]
    for side, answer in asked:
        limits = answer.result()
        limits = [(label, used if resets > time.time() else 0, resets) for label, used, resets in limits]
        top = max((used for _, used, _ in limits), default=None)
        level = "unknown" if top is None else "out" if top >= OUT else "low" if top >= LOW else "ok"
        shown = [f"{label} {used:.0f}%" + (time.strftime(", resets %a %d %b %H:%M", time.localtime(resets)) if used else "") for label, used, resets in limits]
        levels.append(level)
        text.append(f"{side}: {level}" + (f" ({'; '.join(shown)})" if shown else ""))
    return levels, text


if __name__ == "__main__":
    if sys.argv[1:] == ["save"]:
        save(json.load(sys.stdin))
    else:
        print("\n".join(lines()[1]))
