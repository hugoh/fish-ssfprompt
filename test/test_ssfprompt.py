import fcntl
import os
import pty
import re
import select
import shutil
import struct
import subprocess
import tempfile
import termios
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FISH = shutil.which(os.environ.get("FISH", "fish")) or "fish"
ESCAPES = re.compile(
    r"\x1b(\[[0-9;:?<>=]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)|P[^\x1b]*\x1b\\|[=>()].?)"
)


class Sandbox(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="ssfprompt-test.")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.bin = self.home / "bin"
        self.tmp = self.home / "tmp"
        self.work = self.home / "work"
        for path in (self.bin, self.tmp, self.work):
            path.mkdir()
        config = self.home / ".config/fish"
        config.mkdir(parents=True)
        for name in ("conf.d", "functions"):
            (config / name).symlink_to(ROOT / name)
        self.env = {
            "HOME": str(self.home),
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "TERM": "xterm-256color",
            "TMPDIR": str(self.tmp),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "GIT_CONFIG_GLOBAL": "/dev/null",
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        for role in ("AUTHOR", "COMMITTER"):
            self.env[f"GIT_{role}_NAME"] = "t"
            self.env[f"GIT_{role}_EMAIL"] = "t@example.com"

    def run_in(self, cwd, *cmd):
        subprocess.run(cmd, cwd=cwd, env=self.env, check=True, capture_output=True)

    def git_repo(self, name="work", branch="main"):
        repo = self.home / name
        repo.mkdir(exist_ok=True)
        self.run_in(repo, "git", "init", "-q")
        self.run_in(repo, "git", "symbolic-ref", "HEAD", f"refs/heads/{branch}")
        self.run_in(repo, "git", "commit", "-q", "--allow-empty", "-m", "first")
        return repo


class Shell:
    def __init__(self, test, cwd):
        self.output = ""
        self.pid, self.fd = pty.fork()
        if self.pid == 0:
            os.chdir(cwd)
            os.execve(FISH, [FISH, "-i"], test.env)
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 100, 0, 0))
        test.addCleanup(self.close)
        self.closed = False

    def pump(self, seconds=0.05):
        if not select.select([self.fd], [], [], seconds)[0]:
            return
        try:
            data = os.read(self.fd, 65536)
        except OSError:
            data = b""
        if not data:
            self.closed = True
            return
        if b"\x1b[c" in data or b"\x1b[0c" in data:
            os.write(self.fd, b"\x1b[?62;22c")
        self.output += ESCAPES.sub("", data.decode(errors="replace"))

    def wait_for(self, text, timeout=8):
        deadline = time.monotonic() + timeout
        while text not in self.output:
            if self.closed or time.monotonic() > deadline:
                raise AssertionError(f"{text!r} not in {self.output!r}")
            self.pump()

    def settle(self, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline and not self.closed:
            self.pump()

    def run(self, line):
        self.output = ""
        os.write(self.fd, line.encode() + b"\r")

    def close(self):
        if not self.closed:
            os.kill(self.pid, 9)
        os.close(self.fd)
        os.waitpid(self.pid, 0)


class AsyncTest(Sandbox):
    def slow_git(self, delay):
        real = shutil.which("git")
        fake = self.bin / "git"
        fake.write_text(f'#!/bin/sh\nsleep {delay}\nexec {real} "$@"\n')
        fake.chmod(0o755)

    def test_prompt_is_shown_before_the_status(self):
        repo = self.git_repo(branch="topic")
        self.slow_git(1)
        shell = Shell(self, repo)
        shell.wait_for("work > ")
        self.assertNotIn("topic", shell.output)
        shell.wait_for("topic")

    def test_failure_marker_survives_the_status_repaint(self):
        shell = Shell(self, self.git_repo(branch="topic"))
        shell.wait_for("topic")
        shell.run("false")
        shell.wait_for("work!> ")
        shell.output = ""
        shell.wait_for("topic")
        shell.settle(0.3)
        self.assertNotIn("work > ", shell.output)

    def test_lookup_is_not_a_job_and_does_not_block_exit(self):
        repo = self.git_repo()
        self.slow_git(5)
        shell = Shell(self, repo)
        shell.wait_for("work > ")
        shell.run("jobs")
        shell.wait_for("There are no jobs")
        shell.run("exit")
        shell.settle(2)
        self.assertTrue(shell.closed, shell.output)
        self.assertEqual(list(self.tmp.glob("ssfprompt*")), [])

    def test_abandoned_lookup_does_not_leak_into_the_next_directory(self):
        repo = self.git_repo(branch="topic")
        self.slow_git(1)
        shell = Shell(self, repo)
        shell.wait_for("work > ")
        shell.run("cd /")
        shell.wait_for("/ > ")
        shell.settle(2)
        self.assertNotIn("topic", shell.output)

    def test_lookup_does_not_signal_a_program_that_replaced_the_shell(self):
        repo = self.git_repo()
        self.slow_git(1)
        shell = Shell(self, repo)
        shell.wait_for("work > ")
        shell.run("exec sh -c 'sleep 4; echo SURV''IVED'")
        shell.wait_for("SURVIVED")

    def test_cancelled_lookup_stops_git(self):
        repo = self.git_repo()
        pids = self.home / "pids"
        fake = self.bin / "git"
        fake.write_text(f"#!/bin/sh\necho $$ >>{pids}\nexec sleep 6\n")
        fake.chmod(0o755)
        shell = Shell(self, repo)
        for count in (1, 2, 3):
            deadline = time.monotonic() + 5
            while not pids.exists() or len(pids.read_text().split()) < count:
                self.assertLess(time.monotonic(), deadline, shell.output)
                shell.pump()
            if count < 3:
                shell.run("true")
        shell.settle(0.3)
        running = subprocess.run(
            ["ps", "-o", "pid=", "-p", ",".join(pids.read_text().split())],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.split()
        self.assertEqual(len(running), 1)

    def test_cancelled_lookup_lets_jj_finish(self):
        (self.work / ".jj").mkdir()
        log = self.home / "log"
        fake = self.bin / "jj"
        fake.write_text(f"#!/bin/sh\necho start >>{log}\nsleep 1\necho end >>{log}\n")
        fake.chmod(0o755)
        shell = Shell(self, self.work)
        deadline = time.monotonic() + 5
        while not log.exists():
            self.assertLess(time.monotonic(), deadline, shell.output)
            shell.pump()
        shell.run("cd /")
        shell.settle(1.5)
        self.assertEqual(log.read_text().split(), ["start", "end"])

    def test_replacing_the_shell_leaves_no_files_behind(self):
        shell = Shell(self, self.git_repo(branch="topic"))
        shell.wait_for("topic")
        shell.run("exec sh -c 'echo REPLA''CED; sleep 1'")
        shell.wait_for("REPLACED")
        self.assertEqual(list(self.tmp.glob("ssfprompt*")), [])

    def test_status_can_be_overridden_from_conf_d(self):
        config = self.home / ".config/fish/conf.d"
        config.unlink()
        shutil.copytree(ROOT / "conf.d", config)
        (config / "my_status.fish").write_text(
            "function ssfprompt_vcs_status\n    echo MINE\nend\n"
        )
        Shell(self, self.git_repo()).wait_for("MINE")

    def test_no_lookup_outside_a_repository(self):
        log = self.home / "log"
        fake = self.bin / "mktemp"
        fake.write_text(
            f'#!/bin/sh\necho call >>{log}\nexec {shutil.which("mktemp")} "$@"\n'
        )
        fake.chmod(0o755)
        repo = self.git_repo("repo", branch="topic")
        shell = Shell(self, self.work)
        shell.wait_for("work > ")
        shell.settle(0.5)
        self.assertFalse(log.exists())
        shell.run(f"cd {repo}")
        shell.wait_for("topic")
        self.assertTrue(log.exists())

    def test_overridden_status_is_shown_outside_a_repository(self):
        config = self.home / ".config/fish/conf.d"
        config.unlink()
        shutil.copytree(ROOT / "conf.d", config)
        (config / "my_status.fish").write_text(
            "function ssfprompt_vcs_status\n    echo MINE\nend\n"
        )
        Shell(self, self.work).wait_for("MINE")

    def test_prompt_survives_removal_of_the_current_directory(self):
        shell = Shell(self, self.work)
        shell.wait_for("work > ")
        shell.run(f"command rmdir {self.work}")
        shell.wait_for("work > ")
        shell.settle(0.3)
        shell.run("echo ALI''VE")
        shell.wait_for("ALIVE")
        self.assertNotIn("pwd:", shell.output)

    def test_missing_tmpdir_leaves_no_files_behind(self):
        repo = self.git_repo()
        self.env["TMPDIR"] = str(self.home / "missing")
        shell = Shell(self, repo)
        shell.wait_for("work > ")
        for _ in range(2):
            shell.run("true")
            shell.wait_for("work > ")
            shell.settle(0.5)
        self.assertEqual([path.name for path in repo.iterdir()], [".git"])
        self.assertNotIn("mktemp", shell.output)

    def test_status_survives_temporary_directory_removal(self):
        shell = Shell(self, self.git_repo(branch="topic"))
        shell.wait_for("topic")
        shell.settle(0.3)
        for path in self.tmp.glob("ssfprompt*"):
            shutil.rmtree(path)
        shell.run("cd .")
        shell.wait_for("work > ")
        shell.output = ""
        shell.wait_for("topic")

    def test_final_rendering_drops_the_status(self):
        out = subprocess.run(
            [
                FISH,
                "-c",
                "set -g __ssfprompt_vcs STATUS; fish_right_prompt; echo;"
                + "fish_right_prompt --final-rendering",
            ],
            env=self.env,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        self.assertEqual(out, "STATUS\n")


class StatusCase(Sandbox):
    def status(self, cwd):
        out = subprocess.run(
            [
                FISH,
                "--no-config",
                "-c",
                "source $argv[1]; ssfprompt_vcs_status",
                ROOT / "functions/ssfprompt_vcs_status.fish",
            ],
            cwd=cwd,
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(out.stderr, "")
        return ESCAPES.sub("", out.stdout).strip()


class GitStatusTest(StatusCase):
    def test_outside_a_repository(self):
        self.assertEqual(self.status(self.work), "")

    def test_git_clean_from_a_subdirectory(self):
        repo = self.git_repo()
        (repo / "sub").mkdir()
        self.assertEqual(self.status(repo / "sub"), "\uf418 main")

    def test_git_through_a_symlink_to_a_subdirectory(self):
        repo = self.git_repo()
        (repo / "sub").mkdir()
        link = self.home / "link"
        link.symlink_to(repo / "sub")
        self.env["PWD"] = str(link)
        self.assertEqual(self.status(link), "\uf418 main")

    def test_git_counts(self):
        repo = self.git_repo()
        for name in ("a", "b"):
            (repo / name).write_text("1")
        self.run_in(repo, "git", "add", "a", "b")
        self.run_in(repo, "git", "commit", "-qm", "second")
        (repo / "a").write_text("2")
        self.run_in(repo, "git", "add", "a")
        (repo / "a").write_text("3")
        (repo / "b").write_text("2")
        (repo / "c").write_text("new")
        self.assertEqual(self.status(repo), "\uf418 main[!2|+1|?1]")

    def test_git_ahead_behind(self):
        repo = self.git_repo()
        self.run_in(repo, "git", "branch", "base")
        self.run_in(repo, "git", "commit", "-q", "--allow-empty", "-m", "mine")
        self.run_in(repo, "git", "checkout", "-q", "base")
        for message in ("x", "y"):
            self.run_in(repo, "git", "commit", "-q", "--allow-empty", "-m", message)
        self.run_in(repo, "git", "checkout", "-q", "main")
        self.run_in(repo, "git", "branch", "-q", "--set-upstream-to=base")
        self.assertEqual(self.status(repo), "\uf418 main ⇡1 ⇣2")

    def test_git_detached_head(self):
        repo = self.git_repo()
        self.run_in(repo, "git", "checkout", "-q", "--detach")
        self.assertRegex(self.status(repo), "^\uf418 [0-9a-f]{7}$")

    def test_git_rebase_in_progress(self):
        repo = self.git_repo()
        (repo / ".git/rebase-merge").mkdir()
        self.assertEqual(self.status(repo), "\uf418 main|rebase")

    def test_git_branch_name_is_literal(self):
        name = "x$(touch${IFS}PWNED)%n"
        repo = self.git_repo(branch=name)
        self.assertEqual(self.status(repo), f"\uf418 {name}")
        self.assertFalse((repo / "PWNED").exists())


@unittest.skipUnless(shutil.which("jj"), "jj is not installed")
class JjStatusTest(StatusCase):
    def setUp(self):
        super().setUp()
        config = self.home / "jj.toml"
        config.write_text('user.name = "t"\nuser.email = "t@example.com"\n')
        self.env["JJ_CONFIG"] = str(config)
        self.run_in(self.work, "jj", "git", "init", "--colocate")

    def test_jj_without_bookmarks(self):
        self.assertRegex(self.status(self.work), r"^󰣁 root\(\)\([a-z]+\)$")

    def test_jj_counts_changes_since_bookmark(self):
        (self.work / "a").write_text("1")
        self.run_in(self.work, "jj", "commit", "-m", "one")
        self.run_in(self.work, "jj", "bookmark", "create", "main", "-r", "@-")
        self.run_in(self.work, "jj", "commit", "-m", "empty")
        (self.work / "a").write_text("2")
        (self.work / "b").write_text("1")
        self.run_in(self.work, "jj", "commit", "-m", "two")
        (self.work / "a").unlink()
        self.assertRegex(self.status(self.work), r"^󰣁 main\([a-z]+\)\[D1\] ↑2$")

    def test_jj_ahead_of_remote(self):
        remote = self.home / "remote.git"
        self.run_in(self.home, "git", "init", "-q", "--bare", str(remote))
        self.run_in(self.work, "jj", "git", "remote", "add", "origin", str(remote))
        self.run_in(self.work, "jj", "commit", "-m", "one")
        self.run_in(self.work, "jj", "bookmark", "create", "main", "-r", "@-")
        self.run_in(self.work, "jj", "bookmark", "track", "main", "--remote=origin")
        self.run_in(self.work, "jj", "git", "push", "--bookmark", "main")
        self.run_in(self.work, "jj", "commit", "-m", "two")
        self.run_in(self.work, "jj", "bookmark", "set", "main", "-r", "@-")
        self.assertRegex(self.status(self.work), r"^󰣁 main\*\([a-z]+\) ⇡1$")

    def test_jj_conflict(self):
        (self.work / "a").write_text("base")
        self.run_in(self.work, "jj", "commit", "-m", "base")
        (self.work / "a").write_text("left")
        self.run_in(self.work, "jj", "commit", "-m", "left")
        self.run_in(self.work, "jj", "new", "@--")
        (self.work / "a").write_text("right")
        self.run_in(self.work, "jj", "rebase", "-r", "@", "-d", "subject(left)")
        self.assertIn("[⚡]", self.status(self.work))


if __name__ == "__main__":
    unittest.main()
