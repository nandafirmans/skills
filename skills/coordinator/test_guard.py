import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from guard import BUILD, FILES, GIT, work

REPO = "/home/me/shop"
# How a backlog skill may find or create its checkout.
SETUP = """C=../docs-repo          # the clone, if any
B=../shop-backlog  # the user's checkout
if [ "$(git -C "$C" branch --show-current 2>/dev/null)" = docs/backlog ]; then B=$C; git -C "$B" pull --ff-only
elif git -C "$B" rev-parse --git-dir >/dev/null 2>&1; then git -C "$B" pull --ff-only
elif git -C "$C" rev-parse --git-dir >/dev/null 2>&1; then git -C "$C" fetch origin docs/backlog && git -C "$C" worktree add "$B" docs/backlog
else git clone --branch docs/backlog --single-branch git@host:a/b.git "$B"; fi
echo "BACKLOG_DIR=$(cd "$B" && pwd)"
"""
BLOCKED = {
    BUILD: ["npm test", "cd web && npm run build", "rtk npm ci", "CI=1 npx jest a.test.js", "timeout 60 yarn test", "python3 -m unittest", "bash -c 'npm test'", "ls | xargs eslint", "ls\nmake", "node --test a.js", "npm test # don't stop", "npm test && echo backlog", "bash -lc 'npm test'", "eval 'npm test'", 'echo "$(npm test)"', "echo `npm test`", "bash <<'E'\nnpm test\nE", "bash <<< 'npm test'", "cat <<E\n$(npm test)\nE", "echo $(cat $(npm test))", "npm run backlog", "rtk lint src", "rtk format", "rtk next build", "rtk err npm test", "rtk test npm test", "rtk run 'npm test'", "rtk run -c 'npm test'"],
    GIT: ["git commit -m x", "git -C src/lib push origin main", "git status && git add .", "rtk git checkout -b x", "git stash", "git branch -D old", "git submodule update --init", "git tag v1", "glab mr merge 4", "gh pr create -t x", "git commit -m 'docs(backlog): x'", "git add docs/backlog/1.md src/a.js", "rtk run git push", "rtk bypass git push", "rtk run -- git push"],
    FILES: ["sed -i s/a/b/ src/a.js", "echo hi > src/a.js", "cat > a.txt <<'E'\nx\nE", "rm -rf build", "cp /tmp/a src/a", "echo x | tee src/a", "find . -name x -delete", "perl -pi -e s/a/b/ a", "sed -Ei.bak s/a/b/ a", "sed -i s/a/b/ a.js docs/backlog/1.md", "sed -i -e s/a/b/ a.js /tmp/x", "perl -pi -e s/a/b/ a.js /tmp/x", "find . -name x -exec rm {} \\;", "cd /tmp && echo x > /home/me/a", "echo x > $PWD/a.js", "echo x > $OUT", 'echo x > "$(git rev-parse --show-toplevel)/a"', "echo x > /tmp/../home/me/a", "echo x > a-backlog.js/../a.js"],
}
ALLOWED = [
    "git status", "rtk run git status", "rtk bypass git log", "rtk run 'git status'", "rtk run grep '>' src", "test -f a", "git -C src/lib log --oneline -5", "git diff > /tmp/review.diff", "git stash list", "git branch --show-current", "git fetch origin",
    "git worktree add ../shop-dev-2 -b fix", "git tag --list", "glab mr view 4", "gh pr list", "perl -Mstrict -ne print a", "node -e 1", "npm ls react", "npm --version", "docker ps", "ls 2>/dev/null", "ls 2>&1 | head", "grep -rn '>' src", 'rg "a > b" src', "sed -n 1,5p a", "sed -n '/import/p' a",
    'herdr agent prompt dev-1 "Fix it, run npm test; then git commit > done" --wait',
    "herdr agent prompt dev-1 \"$(cat <<'EOF'\nSay \"hi\"; it's done when\nnpm test\nrm -rf build\nEOF\n)\" --wait",
    "cat > /tmp/brief.md <<'EOF'\nnpm test && git push\nEOF\nherdr agent prompt dev-1 \"$(cat /tmp/brief.md)\"",
    "D=/tmp/x; mkdir -p $D; git diff > \"$D/a.diff\"", "F=$(mktemp); git diff > \"$F\"",
    "python3 ~/.claude/skills/coordinator/task.py add 'Fix; npm test' --note 'a > b' --you x --details y",
    "herdr tab rename \"$HERDR_TAB_ID\" $'\\uf0e8  coordinator'",
    'git -C "$HOME/fe-backlog" commit -m "docs(backlog): x"', "cd ~/x/fe-backlog && npx prettier --write docs/fe-backlog",
    "# don't stop\nls", "echo it's broken", "ls # it's fine; npm test", "echo a#b", "echo '$(npm test)'", "cat <<'E'\n$(npm test)\nE", "echo x > $TMPDIR/a", "echo x > /tmp/a.$$",
    "git add docs/backlog/1.md && ls", "cat > docs/backlog/1.md <<'E'\nnpm test\nE", "../shop/node_modules/.bin/prettier --write docs/backlog", "bash -c 'git status'", "echo \"$(git log | head)\"",
    "sed -i s/a/b/ /tmp/x docs/backlog/1.md", "sed -i -e s/a/b/ /tmp/x", "sed -i '' s/a/b/ /tmp/x", "perl -pi -e s/a/b/ /tmp/x",
    SETUP,
]


class GuardTest(unittest.TestCase):
    def test_work_is_refused(self):
        for reason, commands in BLOCKED.items():
            for command in commands:
                with self.subTest(command):
                    self.assertEqual(work(command, REPO), reason)

    def test_coordinating_is_allowed(self):
        for command in ALLOWED:
            with self.subTest(command):
                self.assertEqual(work(command, REPO), "")

    def test_a_checkout_in_the_temporary_folder_is_not_scratch(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as folder:
            self.assertEqual(work("echo x > a", folder), "")
            (Path(folder) / ".git").mkdir()
            self.assertEqual(work("echo x > a", folder), FILES)

    def test_a_checkout_on_a_backlog_branch_is_the_backlog(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as folder:
            subprocess.run(["git", "init", "-q", "-b", "main", folder], check=True)
            self.assertEqual(work("git commit -m x", folder), GIT)
            subprocess.run(["git", "-C", folder, "symbolic-ref", "HEAD", "refs/heads/docs/backlog"], check=True)
            self.assertEqual(work(f"git -C {folder} commit -m x", REPO), "")

    def test_a_backlog_folder_in_a_code_checkout_opens_only_that_folder(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as folder:
            subprocess.run(["git", "init", "-q", "-b", "main", folder], check=True)
            os.makedirs(f"{folder}/docs/backlog")
            for command, what in {"git commit -am x": GIT, "git add -A": GIT, "npm test": BUILD, "git add .": "", "npx prettier --write .": "", "echo x > 1.md": ""}.items():
                self.assertEqual(work(f"cd docs/backlog && {command}", folder), what, command)
            own = f"{folder}/shop-backlog"
            subprocess.run(["git", "init", "-q", "-b", "main", own], check=True)
            self.assertEqual([work(command, own) for command in ("git commit -am x", "npm run backlog")], ["", ""])

    def test_the_hook_answers_claude_code(self):
        def run(tool, **given):
            event = json.dumps({"tool_name": tool, "tool_input": given, "cwd": REPO})
            return subprocess.run([sys.executable, Path(__file__).with_name("guard.py")], input=event, capture_output=True, text=True)

        self.assertEqual(run("Bash", command="git status").returncode, 0)
        self.assertEqual(run("Bash", command="npm test").returncode, 2)
        self.assertIn("Hand this to a worker", run("Edit", file_path="/home/me/shop/a.js").stderr)
        self.assertEqual(run("Write", file_path="/home/me/docs/fe-backlog/1.md").returncode, 0)
        with tempfile.TemporaryDirectory(dir="/tmp") as folder:
            self.assertEqual(run("Write", file_path=f"{folder}/note.md").returncode, 0)
            self.assertEqual(run("Write", file_path=f"{folder}/../../home/me/a.js").returncode, 2)
            (Path(folder) / ".git").mkdir()
            self.assertEqual(run("Write", file_path=f"{folder}/a.js").returncode, 2)
        self.assertEqual(run("Write", file_path="note.md").returncode, 2)

    def test_a_relative_folder_gets_an_answer(self):
        with tempfile.TemporaryDirectory(dir="/tmp") as folder:
            os.makedirs(f"{folder}/.git")
            event = json.dumps({"tool_name": "Bash", "tool_input": {"command": "echo x > a"}, "cwd": "src"})
            guard = Path(__file__).with_name("guard.py")
            run = subprocess.run([sys.executable, guard], input=event, cwd=folder, capture_output=True, text=True, timeout=5)
            self.assertEqual(run.returncode, 2)


if __name__ == "__main__":
    unittest.main()
