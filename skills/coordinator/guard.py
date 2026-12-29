#!/usr/bin/env python3
"""PreToolUse hook: the coordinator hands work to workers, so refuse edits, builds, tests and git writes."""

import json
import os
import re
import sys

HEREDOC = re.compile(r"<<-?[ \t]*(['\"]?)(\w+)\1([^\n]*)\n.*?^[ \t]*\2[ \t]*$", re.S | re.M)
WORD = r"""(?:'[^']*'|"(?:\\.|[^"\\])*"|\\.|[^\s;|&()<>'"\\])+"""
TOKEN = re.compile(rf"(?P<word>{WORD})|(?P<op>[;|&()<>\n]+)|(?P<space>[ \t\r]+)|(?P<bad>.)", re.S)
VARIABLE = re.compile(r"\$\{?(\w+)\}?")
ASSIGN = re.compile(r"(\w+)=(.*)", re.S)
SKIP = {"rtk", "proxy", "sudo", "env", "time", "nohup", "command", "exec", "xargs", "timeout", "do", "then", "else", "if", "while", "!", "{"}
SHELLS = {"bash", "sh", "zsh"}
LOOK = {"--version", "-v", "-V", "version", "--help", "-h", "help", "ls", "list", "view", "info", "outdated", "why", "audit", "config", "env", "metadata", "tree", "search", "ps", "images", "logs"}
RUNNERS = {"npm", "npx", "pnpm", "yarn", "bun", "bunx", "tsc", "eslint", "prettier", "jest", "vitest", "pytest", "webpack", "vite", "make", "cmake", "cargo", "go", "gradle", "gradlew", "mvn", "dotnet", "docker"}
GIT_WRITES = {"add", "commit", "push", "pull", "merge", "rebase", "reset", "checkout", "switch", "restore", "revert", "cherry-pick", "rm", "mv", "apply", "am", "clean"}
REQUEST_WRITES = {"create", "merge", "close", "reopen", "edit", "update", "ready", "rebase"}
CHANGERS = {"rm", "rmdir", "mv", "cp", "touch", "mkdir", "tee", "truncate", "chmod", "chown", "ln", "patch", "install"}

BUILD, GIT, FILES = "run builds, tests or package commands", "write to git", "change files"


def scratch(path, cwd):
    """Whether a path is a temporary file outside any checkout; one we cannot resolve gets the benefit of the doubt."""
    path = os.path.expanduser(path)
    if "$" in path or "`" in path:
        return True
    path = os.path.normpath(os.path.join(cwd, path))
    if path.startswith("/dev/"):
        return True
    folder = path
    while folder != "/":
        if os.path.exists(os.path.join(folder, ".git")):
            return False
        folder = os.path.dirname(folder)
    return path.startswith(("/tmp/", "/var/tmp/"))


def segments(command):
    """Return [(words, files written to)] for each simple command, or [] when the quoting cannot be read."""
    command = HEREDOC.sub(r"<<\2\3", command).replace("\\\n", " ")
    command = re.sub(r"^[ \t]*#[^\n]*$", "", command, flags=re.M)
    found, words, targets, names, redirect = [], [], [], {}, ""
    for token in TOKEN.finditer(command):
        text = token.group()
        if token.lastgroup == "bad":
            return []
        if token.lastgroup == "word":
            text = re.sub(r"\\(.)", r"\1", re.sub(r"(['\"])(.*?)\1", r"\2", text, flags=re.S), flags=re.S)
            text = VARIABLE.sub(lambda m: names.get(m[1], m[0]), text)
            if not words and (pair := ASSIGN.fullmatch(text)):
                names[pair[1]] = pair[2]
            elif redirect:
                targets += [text] if ">" in redirect else []
            else:
                words.append(text)
            redirect = ""
        elif token.lastgroup == "op":
            if set(text) <= {">", "<", "|", "&"} and re.fullmatch(r"&?>>?\|?|<+", text):
                redirect = text
            elif text in (">&", "<&"):
                redirect = "&"  # 2>&1 copies a stream, it names no file
            else:
                found.append((words, targets))
                words, targets, redirect = [], [], ""
    return [*found, (words, targets)]


def work(command, cwd):
    """Return what the coordinator should not do in this command, or ""."""
    if "backlog" in f"{command} {cwd}".lower():
        return ""  # shortcut: exempts the whole command, split it by folder when a coordinator abuses that
    for words, targets in segments(command):
        while words and (words[0] in SKIP or words[0].startswith("-") or ASSIGN.fullmatch(words[0]) or re.fullmatch(r"[\d.]+[smh]?", words[0])):
            words = words[1:]
        if any(not scratch(target, cwd) for target in targets):
            return FILES
        if not words:
            continue
        name, args = os.path.basename(words[0]), words[1:]
        plain = [arg for arg in args if not arg.startswith("-")]
        if name == "cd" and plain:
            cwd = os.path.join(cwd, os.path.expanduser(plain[0]))
        elif name in SHELLS and "-c" in args[:-1]:
            if inner := work(args[args.index("-c") + 1], cwd):
                return inner
        elif name in RUNNERS and not (args and args[0] in LOOK):
            return BUILD
        elif name == "node" and "--test" in args:
            return BUILD
        elif name in ("gh", "glab") and plain[:1] in (["pr"], ["mr"]) and plain[1:2] and plain[1] in REQUEST_WRITES:
            return GIT
        elif re.fullmatch(r"python[\d.]*", name) and args[:1] == ["-m"] and args[1:2] and args[1] in ("pytest", "unittest"):
            return BUILD
        elif name == "git":
            while args and args[0].startswith("-"):
                args = args[2:] if args[0] in ("-C", "-c") else args[1:]
            sub, rest = (args or [""])[0], args[1:]
            if sub in GIT_WRITES:
                return GIT
            if sub == "stash" and rest[:1] not in (["list"], ["show"]):
                return GIT
            if sub == "submodule" and rest[:1] and rest[0] in ("add", "update", "deinit", "sync"):
                return GIT
            if sub == "tag" and rest and not rest[0].startswith("-"):
                return GIT
            if sub in ("branch", "tag") and any(re.fullmatch(r"-[dDmMf]|--delete|--force", arg) for arg in rest):
                return GIT
        elif name in ("sed", "perl") and any(re.fullmatch(r"--in-place(=.*)?|-[nErszpwe0l]*i(\.\w+)?", arg) for arg in args):
            if any(not scratch(path, cwd) for path in plain[-1:]):
                return FILES
        elif name == "find" and ("-delete" in args or CHANGERS & {after for flag, after in zip(args, args[1:]) if flag in ("-exec", "-execdir")}):
            return FILES
        elif name in CHANGERS:
            paths = plain[-1:] if name in ("cp", "ln", "install") else plain[1:] if name in ("chmod", "chown") else plain
            if not paths or any(not scratch(path, cwd) for path in paths):
                return FILES
    return ""


def main():
    event = json.load(sys.stdin)
    given = event["tool_input"]
    if event.get("tool_name") == "Bash":
        what = work(given.get("command", ""), event.get("cwd") or os.getcwd())
    else:
        path = (given.get("file_path") or given.get("notebook_path") or given.get("relative_path") or "").lower()
        what = "" if path.endswith(".md") and "backlog" in path else "edit files"
    if what:
        print(f"The coordinator does not {what}. Hand this to a worker. Do not look for another way to run it here.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
