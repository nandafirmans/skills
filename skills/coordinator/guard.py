#!/usr/bin/env python3
"""PreToolUse hook: the coordinator hands work to workers, so refuse edits, builds, tests and git writes."""

import json
import os
import re
import subprocess
import sys

HEREDOC = re.compile(r"(?<!<)<<(?!<)-?[ \t]*(['\"]?)(\w+)\1([^\n]*)\n(.*?)^[ \t]*\2[ \t]*$", re.S | re.M)
WORD = r"""(?:'[^']*'|"(?:\\.|[^"\\])*"|\\.|[^\s;|&()<>'"\\])+"""
TOKEN = re.compile(rf"(?P<word>{WORD})|(?P<op>[;|&()<>\n]+)|(?P<space>[ \t\r]+)|(?P<bad>.)", re.S)
QUOTED = re.compile(r"""'([^']*)'|"((?:\\.|[^"\\])*)"|\\(.)""", re.S)
VARIABLE = re.compile(r"\$\{?(\w+)\}?")
ASSIGN = re.compile(r"(\w+)=(.*)", re.S)
SKIP = {"rtk", "proxy", "sudo", "env", "time", "nohup", "command", "exec", "xargs", "timeout", "do", "then", "else", "if", "while", "!", "{"}
RTK_WRAPPERS = {"run", "bypass", "err", "test", "summary"}  # rtk <one of these> <another command>
RTK_BUILDS = {"lint", "format", "next", "playwright"}  # its own names for tools that RUNNERS lists
SHELLS = {"bash", "sh", "zsh"}
LOOK = {"--version", "-v", "-V", "version", "--help", "-h", "help", "ls", "list", "view", "info", "outdated", "why", "audit", "config", "env", "metadata", "tree", "search", "ps", "images", "logs"}
RUNNERS = {"npm", "npx", "pnpm", "yarn", "bun", "bunx", "tsc", "eslint", "prettier", "jest", "vitest", "pytest", "webpack", "vite", "make", "cmake", "cargo", "go", "gradle", "gradlew", "mvn", "dotnet", "docker"}
GIT_WRITES = {"add", "commit", "push", "pull", "merge", "rebase", "reset", "checkout", "switch", "restore", "revert", "cherry-pick", "rm", "mv", "apply", "am", "clean"}
REQUEST_WRITES = {"create", "merge", "close", "reopen", "edit", "update", "ready", "rebase"}
CHANGERS = {"rm", "rmdir", "mv", "cp", "touch", "mkdir", "tee", "truncate", "chmod", "chown", "ln", "patch", "install"}

BUILD, GIT, FILES = "run builds, tests or package commands", "write to git", "change files"


def resolve(path, cwd):
    return os.path.normpath(os.path.join(cwd, os.path.expanduser(path)))


def in_backlog(path):
    """Whether a folder of this path is a backlog, such as docs/backlog or shop-backlog."""
    return any("backlog" in part.lower() for part in path.split("/"))


def backlog_checkout(folder):
    """Whether the whole checkout is a backlog, by its name or branch; a backlog folder inside a code checkout is not."""
    try:
        shown = [
            subprocess.run(["git", "-C", folder, *ask], capture_output=True, text=True, timeout=5).stdout.strip()
            for ask in (["rev-parse", "--show-toplevel"], ["branch", "--show-current"])
        ]
    except (OSError, subprocess.SubprocessError):
        shown = ["", ""]
    top, branch = shown
    return in_backlog(os.path.basename(top)) or "backlog" in branch.lower() if top else in_backlog(folder)


def free(path, cwd):
    """Whether the coordinator may write here: the backlog, or a temporary file outside any checkout."""
    path = resolve(path, cwd)
    if path.startswith("/dev/") or in_backlog(path):
        return True
    folder = path
    while folder != "/":
        if os.path.exists(os.path.join(folder, ".git")):
            return False
        folder = os.path.dirname(folder)
    return path.startswith(("/tmp/", "/var/tmp/"))


def lift(text, i=0, stop=""):
    """Return (text without comments and with a stand-in for each $(...) and `...`, the commands in those, where it ended)."""
    out, inner, depth, quoted = [], [], 0, False
    while i < len(text):
        char = text[i]
        if char == "\\":
            out.append(text[i:i + 2])
            i += 2
        elif not quoted and (ansi := re.compile(r"\$'((?:\\.|[^'\\])*)'", re.S).match(text, i)):
            out.append("'" + ansi[1].replace("\\'", "") + "'")
            i = ansi.end()
        elif char == "'" and not quoted:
            end = text.find("'", i + 1)
            end = len(text) if end < 0 else end + 1
            out.append(text[i:end])
            i = end
        elif char == stop == "`" or char == stop == ")" and not quoted and not depth:
            return "".join(out), inner, i + 1
        elif char == "`" or text.startswith("$(", i):
            body, more, i = lift(text, i + 1, "`") if char == "`" else lift(text, i + 2, ")")
            inner += [body, *more]
            out.append("/tmp/_" if body.split()[:1] == ["mktemp"] else "$_")
        elif char == "#" and not quoted and (i == 0 or text[i - 1] in " \t\n;&|("):
            end = text.find("\n", i)
            i = len(text) if end < 0 else end
        else:
            quoted ^= char == '"'
            if not quoted and char in "()":
                depth += 1 if char == "(" else -1
            out.append(char)
            i += 1
    return "".join(out), inner, i


def segments(command, cwd, documents):
    """Return [(words, files written to, text fed to it)] for each simple command, as far as the quoting can be read."""
    found, words, targets, fed, redirect = [], [], [], [], ""
    names = {"HOME": os.path.expanduser("~"), "PWD": cwd, "TMPDIR": os.environ.get("TMPDIR", "/tmp")}
    for token in TOKEN.finditer(command):
        text = token.group()
        if token.lastgroup == "bad":
            break
        if token.lastgroup == "word":
            text = QUOTED.sub(lambda m: m[1] if m[1] is not None else m[3] if m[2] is None else re.sub(r'\\(["\\$`])', r"\1", m[2]), text)
            text = VARIABLE.sub(lambda m: names.get(m[1], m[0]), text)
            if not words and (pair := ASSIGN.fullmatch(text)):
                names[pair[1]] = pair[2]
            elif redirect:
                targets += [text] if ">" in redirect else []
                fed += [documents.get(text, "")] if redirect == "<<" else [text] if redirect == "<<<" else []
            else:
                words.append(text)
            redirect = ""
        elif token.lastgroup == "op":
            if re.fullmatch(r"&?>>?\|?|<+", text):
                redirect = text
            elif text in (">&", "<&"):
                redirect = "&"  # 2>&1 copies a stream, it names no file
            else:
                found.append((words, targets, fed))
                words, targets, fed, redirect = [], [], [], ""
    return [*found, (words, targets, fed)]


def work(command, cwd):
    """Return what the coordinator should not do in this command, or ""."""
    documents, inner = {}, []

    def keep(match):
        name = f"HEREDOC_{len(documents)}"
        documents[name] = match[4]
        if not match[1]:  # the shell runs the $(...) in it
            inner.extend(lift(match[4].replace("'", "").replace('"', ""))[1])
        return f"<<{name}{match[3]}"

    text, lifted, _ = lift(HEREDOC.sub(keep, command).replace("\\\n", " "))
    for part in [*inner, *lifted]:
        if what := simple(part, cwd, documents):
            return what
    return simple(text, cwd, documents)


def simple(command, cwd, documents):
    """Return what the coordinator should not do in a command without substitutions, or ""."""
    for words, targets, fed in segments(command, cwd, documents):
        while words and (words[0] in SKIP or words[0].startswith("-") or ASSIGN.fullmatch(words[0]) or re.fullmatch(r"[\d.]+[smh]?", words[0])):
            rtk, words = words[0] == "rtk", words[1:]
            if rtk and words and words[0] in RTK_WRAPPERS:
                words = words[1:]
            elif rtk and words and words[0] in RTK_BUILDS:
                words = ["eslint", *words[1:]]
        if any(not free(target, cwd) for target in targets):
            return FILES
        if not words:
            continue
        if len(words) == 1 and " " in words[0]:  # rtk run "npm test"
            if what := work(words[0], cwd):
                return what
            continue
        name, args = os.path.basename(words[0]), words[1:]
        plain = [arg for arg in args if not arg.startswith("-")]
        if name == "cd" and plain:
            cwd = resolve(plain[0], cwd)
        elif name == "eval" or name in SHELLS:
            flag = next((n for n, arg in enumerate(args) if re.fullmatch(r"-[a-zA-Z]*c[a-zA-Z]*", arg)), None)
            scripts = [" ".join(args)] if name == "eval" else args[flag + 1:][:1] if flag is not None else fed if not plain else []
            for script in scripts:
                if what := work(script, cwd):
                    return what
        elif name in RUNNERS and not (args and args[0] in LOOK):
            files = plain[1:] if name == "npx" and plain[:1] == ["prettier"] else plain if name == "prettier" else []
            if not (files and all(in_backlog(resolve(path, cwd)) for path in files)) and not backlog_checkout(cwd):
                return BUILD
        elif name == "node" and "--test" in args:
            return BUILD
        elif name in ("gh", "glab") and plain[:1] in (["pr"], ["mr"]) and plain[1:2] and plain[1] in REQUEST_WRITES:
            return GIT
        elif re.fullmatch(r"python[\d.]*", name) and args[:1] == ["-m"] and args[1:2] and args[1] in ("pytest", "unittest"):
            return BUILD
        elif name == "git":
            folder = cwd
            while args and args[0].startswith("-"):
                folder = resolve(args[1], folder) if args[0] == "-C" and args[1:] else folder
                args = args[2:] if args[0] in ("-C", "-c") else args[1:]
            sub, rest = (args or [""])[0], args[1:]
            paths = [arg for arg in rest if not arg.startswith("-")]
            if sub in ("add", "rm", "mv") and paths and all(in_backlog(resolve(path, folder)) for path in paths):
                continue
            if sub == "pull" and "--ff-only" in rest:
                continue  # how a backlog checkout is brought up to date; it changes no history
            if backlog_checkout(folder):
                continue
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
            takes = [n for n, arg in enumerate(args) if re.fullmatch(r"-\w*[ef]|--expression|--file", arg)]
            files = [arg for n, arg in enumerate(args) if arg and not arg.startswith("-") and n - 1 not in takes]
            if any(not free(path, cwd) for path in (files if takes else files[1:])):
                return FILES
        elif name == "find" and ("-delete" in args or CHANGERS & {after for flag, after in zip(args, args[1:]) if flag in ("-exec", "-execdir")}):
            return FILES
        elif name in CHANGERS:
            paths = plain[-1:] if name in ("cp", "ln", "install") else plain[1:] if name in ("chmod", "chown") else plain
            if not paths or any(not free(path, cwd) for path in paths):
                return FILES
    return ""


def main():
    event = json.load(sys.stdin)
    given = event["tool_input"]
    if event.get("tool_name") == "Bash":
        what = work(given.get("command", ""), os.path.abspath(event.get("cwd") or "."))
    else:
        path = given.get("file_path") or given.get("notebook_path") or given.get("relative_path") or ""
        backlog = path.lower().endswith(".md") and "backlog" in path.lower()
        scratch = path.startswith("/") and not in_backlog(path) and free(path, "/")
        what = "" if backlog or scratch else "edit files"
    if what:
        print(f"The coordinator does not {what}. Hand this to a worker. Do not look for another way to run it here.", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
