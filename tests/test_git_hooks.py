"""Exercise hook installation with real Git repos, without cloud access."""

import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from shell_support import bash_executable, tool_path

SOURCE = Path(__file__).resolve().parents[1]


def write_lf(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


class GitHooksTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="datacart hook tests ")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(
            HOME=self.base.as_posix(), GIT_CONFIG_GLOBAL=str(self.base / "global.config"),
            GIT_CONFIG_NOSYSTEM="1",
        )
        self.git("init", "-q")
        self.git("config", "user.name", "Hook Test")
        self.git("config", "user.email", "test@example.invalid")
        (self.repo / "scripts").mkdir()
        for name in ("manage_git_hooks.py", "manage-post-checkout-hook.sh", "python.sh"):
            shutil.copy2(SOURCE / "scripts" / name, self.repo / "scripts" / name)
        self.write_hook(self.repo / ".githooks/post-checkout", 'printf "app:%s:%s\\n" "$(git rev-parse --show-toplevel)" "$*" >> "$HOME/events"\n')
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")

    def run_command(self, args, cwd=None, **kwargs):
        return subprocess.run(args, cwd=cwd or self.repo, env=self.env, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs)

    def git(self, *args, cwd=None, check=True, **kwargs):
        return self.run_command(["git", *args], cwd=cwd, check=check, **kwargs)

    def manage(self, command, cwd=None, check=True):
        cwd = cwd or self.repo
        return self.run_command([sys.executable, str(cwd / "scripts/manage_git_hooks.py"), command], cwd=cwd, check=check)

    def write_hook(self, path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        write_lf(path, "#!/bin/sh\n" + body)
        path.chmod(0o755)
        return path

    def events(self):
        path = self.base / "events"
        return path.read_text().splitlines() if path.exists() else []

    def test_default_hooks_restore_and_repeat(self):
        hook = self.write_hook(self.repo / ".git/hooks/post-checkout", 'echo existing >> "$HOME/events"\n')
        content = hook.read_bytes()
        self.manage("install")
        path = self.git("config", "--get", "core.hooksPath").stdout.strip()
        self.manage("install")
        self.git("switch", "-qc", "feature")
        self.assertEqual(len(self.events()), 2)
        self.assertEqual(self.events()[0], "existing")
        self.assertTrue(self.events()[1].startswith("app:"))
        self.manage("uninstall")
        self.manage("uninstall")
        self.assertEqual(self.git("config", "--local", "--get", "core.hooksPath", check=False).returncode, 1)
        self.assertFalse(Path(path).exists())
        self.assertEqual(hook.read_bytes(), content)

    def test_shell_wrapper_installs_with_python_39_floor(self):
        env = dict(self.env, DATACART_PYTHON=sys.executable)
        bash = "bash"
        if os.name == "nt":
            git_path = Path(shutil.which("git"))
            bash = str(next(p / "bin/bash.exe" for p in git_path.parents if (p / "bin/bash.exe").is_file()))
        for command in ("install", "uninstall"):
            result = subprocess.run([bash, "scripts/manage-post-checkout-hook.sh", command], cwd=self.repo,
                                    env=env, text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)

    @unittest.skipIf(os.name == "nt", "Windows wrappers record the interpreter path")
    def test_posix_wrappers_keep_portable_python3_command(self):
        # Installations made before Windows support must still uninstall cleanly.
        self.manage("install")
        managed = Path(self.git("config", "--get", "core.hooksPath").stdout.strip())
        self.assertEqual((managed / "post-checkout").read_text(), (
            "#!/usr/bin/env bash\n# datacart-storefront standard Git hook dispatcher\nexec python3 "
            + shlex.quote(str(managed / "dispatch.py")) + ' dispatch post-checkout "$@"\n'))
        self.assertNotIn("python", json.loads((managed / "state.json").read_text()))

    def test_global_hooks_and_other_hook_input_exit_status(self):
        hooks = self.base / "shared hooks"
        self.git("config", "--global", "core.hooksPath", str(hooks))
        self.write_hook(hooks / "post-checkout", 'echo global >> "$HOME/events"\nexit 7\n')
        self.write_hook(hooks / "pre-push", 'printf "%s\\n" "$@" > "$HOME/args"\ncat > "$HOME/stdin"\nexit 9\n')
        self.manage("install")
        result = self.git("hook", "run", "post-checkout", "--", "old", "new", "1", check=False)
        self.assertEqual(result.returncode, 7)
        self.assertEqual(self.events()[0], "global")
        self.assertEqual(len(self.events()), 2)
        managed = Path(self.git("config", "--get", "core.hooksPath").stdout.strip())
        bash = "bash"
        if os.name == "nt":
            git_path = Path(shutil.which("git"))
            bash = str(next(p / "bin/bash.exe" for p in git_path.parents if (p / "bin/bash.exe").is_file()))
        result = self.run_command([bash, (managed / "pre-push").as_posix(), "origin", "url with spaces"], input="input line\n", check=False)
        self.assertEqual(result.returncode, 9)
        self.assertEqual((self.base / "stdin").read_text(), "input line\n")
        self.assertEqual((self.base / "args").read_text(), "origin\nurl with spaces\n")
        self.manage("uninstall")
        self.assertEqual(self.git("config", "--get", "core.hooksPath").stdout.strip(), str(hooks))
        self.assertTrue((hooks / "post-checkout").exists())

    def test_relative_path_and_linked_worktree(self):
        self.git("config", "core.hooksPath", ".existing-hooks")
        self.write_hook(self.repo / ".existing-hooks/post-checkout", 'echo main-existing >> "$HOME/events"\n')
        self.manage("install")
        other = self.base / "linked worktree"
        self.git("worktree", "add", "-qb", "linked", str(other))
        (self.base / "events").unlink(missing_ok=True)
        self.write_hook(other / ".existing-hooks/post-checkout", 'echo linked-existing >> "$HOME/events"\n')
        self.git("switch", "-qc", "linked-feature", cwd=other)
        self.assertEqual(self.events()[0], "linked-existing")
        self.assertIn(f"app:{other.as_posix()}:", self.events()[1])
        self.manage("uninstall", cwd=other)
        self.assertEqual(self.git("config", "--get", "core.hooksPath").stdout.strip(), ".existing-hooks")

    def test_worktree_specific_override(self):
        self.git("config", "extensions.worktreeConfig", "true")
        self.git("config", "--local", "core.hooksPath", ".shared")
        self.git("config", "--worktree", "core.hooksPath", ".specific")
        self.write_hook(self.repo / ".specific/post-checkout", 'echo specific >> "$HOME/events"\n')
        self.manage("install")
        self.git("hook", "run", "post-checkout", "--", "old", "new", "1")
        self.assertEqual(self.events()[0], "specific")
        self.manage("uninstall")
        self.assertEqual(self.git("config", "--worktree", "--get", "core.hooksPath").stdout.strip(), ".specific")
        self.assertEqual(self.git("config", "--local", "--get", "core.hooksPath").stdout.strip(), ".shared")

    def test_existing_repo_hook_runs_once(self):
        self.git("config", "core.hooksPath", ".githooks")
        # Model the skip guard in the real repo hook for a legacy dispatch chain.
        hook = self.repo / ".githooks/post-checkout"
        write_lf(hook, hook.read_text().replace('#!/bin/sh\n', '#!/bin/sh\n[ "${DATACART_SKIP_POST_CHECKOUT:-0}" != "1" ] || exit 0\n'))
        self.manage("install")
        self.git("hook", "run", "post-checkout", "--", "old", "new", "1")
        self.assertEqual(len(self.events()), 1)
        self.manage("uninstall")
        self.assertEqual(self.git("config", "--get", "core.hooksPath").stdout.strip(), ".githooks")

    def test_multiple_local_values_are_restored(self):
        self.git("config", "--add", "core.hooksPath", ".one")
        self.git("config", "--add", "core.hooksPath", ".two")
        self.manage("install")
        self.manage("uninstall")
        self.assertEqual(self.git("config", "--get-all", "core.hooksPath").stdout.splitlines(), [".one", ".two"])

    def test_config_changes_and_modified_wrappers_are_preserved(self):
        self.manage("install")
        managed = Path(self.git("config", "--get", "core.hooksPath").stdout.strip())
        hook = managed / "post-checkout"
        write_lf(hook, hook.read_text() + "# user change\n")
        self.assertNotEqual(self.manage("uninstall", check=False).returncode, 0)
        self.assertTrue(hook.exists())
        self.git("config", "core.hooksPath", ".new-choice")
        self.manage("uninstall")
        self.assertEqual(self.git("config", "--get", "core.hooksPath").stdout.strip(), ".new-choice")
        self.assertTrue(hook.exists())

    def test_disabled_hooks_and_nonexecutable_hook(self):
        self.git("config", "core.hooksPath", "/dev/null")
        self.manage("install")
        self.git("hook", "run", "post-checkout", "--", "old", "new", "1")
        self.assertEqual(len(self.events()), 1)
        self.manage("uninstall")
        self.assertEqual(self.git("config", "--get", "core.hooksPath").stdout.strip(), "/dev/null")
        self.git("config", "--unset", "core.hooksPath")
        hook = self.write_hook(self.repo / ".git/hooks/post-checkout", "exit 17\n")
        hook.chmod(0o644)
        self.manage("install")
        # Windows does not provide POSIX executable permission bits.
        if os.name != "nt":
            self.git("hook", "run", "post-checkout", "--", "old", "new", "1")

    def test_lakebase_failure_does_not_mask_original_status(self):
        self.write_hook(self.repo / ".githooks/post-checkout", "exit 21\n")
        self.manage("install")
        result = self.git("hook", "run", "post-checkout", "--", "old", "new", "1", check=False)
        self.assertEqual(result.returncode, 0)


class PostCheckoutHookTest(unittest.TestCase):
    """The repository's real .githooks/post-checkout with a stub branch manager."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="datacart post-checkout ")
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name).resolve()
        self.repo = self.base / "repo"
        (self.repo / ".githooks").mkdir(parents=True)
        (self.repo / "scripts").mkdir()
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(HOME=self.base.as_posix(), GIT_CONFIG_GLOBAL=str(self.base / "global.config"),
                        GIT_CONFIG_NOSYSTEM="1", PATH=tool_path())
        shutil.copy2(SOURCE / ".githooks/post-checkout", self.repo / ".githooks/post-checkout")
        # The Windows branch launches the worker through the real interpreter finder.
        shutil.copy2(SOURCE / "scripts/python.sh", self.repo / "scripts/python.sh")
        self.manager = self.repo / "scripts/lakebase-branch.sh"
        write_lf(self.manager, '#!/usr/bin/env bash\nprintf "args:%s\\n" "$*"\nexit "${STUB_STATUS:-0}"\n')
        self.manager.chmod(0o755)
        self.log = self.repo / "lakebase-branch-post-commit.log"
        for args in (("init", "-q"), ("config", "user.name", "Hook Test"),
                     ("config", "user.email", "test@example.invalid"), ("add", "."),
                     ("commit", "-qm", "fixture"), ("config", "core.hooksPath", ".githooks")):
            subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True, capture_output=True)

    def bash(self, *args, env=None):
        return subprocess.run([bash_executable(), *args], cwd=self.repo, env=dict(self.env, **(env or {})),
                              text=True, capture_output=True, timeout=30)

    def wait_for_log(self, text, timeout=15):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.log.exists() and text in self.log.read_text():
                return self.log.read_text()
            time.sleep(0.1)
        self.fail(f"{text!r} never appeared in the hook log: {self.log.read_text() if self.log.exists() else ''}")

    def test_worker_mode_records_success_and_failure(self):
        hook = ".githooks/post-checkout"
        self.bash(hook, "--run-provisioning", self.manager.as_posix(), self.log.as_posix(), "refs/heads/x@1")
        self.assertIn("args:--expected-checkout-id refs/heads/x@1", self.log.read_text())
        self.assertIn("post-checkout: refs/heads/x@1 succeeded", self.log.read_text())
        self.bash(hook, "--run-provisioning", self.manager.as_posix(), self.log.as_posix(), "refs/heads/y@2",
                  env={"STUB_STATUS": "3"})
        self.assertIn("post-checkout: refs/heads/y@2 failed\npost-checkout: exit status 3", self.log.read_text())

    def test_branch_checkout_provisions_in_the_background(self):
        result = subprocess.run(["git", "checkout", "-q", "-b", "feature/hook"], cwd=self.repo, env=self.env,
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        text = self.wait_for_log("succeeded")
        self.assertTrue(text.startswith("post-checkout: refs/heads/feature/hook@"), text)
        self.assertIn("running", text)
        if os.name == "nt":
            # The detached worker logs just before it exits; Windows will not delete
            # a directory that a running process is using.
            time.sleep(2)

    def test_file_checkout_and_forwarded_calls_are_ignored(self):
        self.bash(".githooks/post-checkout", "old", "new", "0")
        self.bash(".githooks/post-checkout", "old", "new", "1", env={"DATACART_SKIP_POST_CHECKOUT": "1"})
        self.assertFalse(self.log.exists())

    def run_windows_branch(self, launcher):
        """Run the hook's Git Bash branch on any platform with a stub launcher and cygpath."""
        write_lf(self.repo / "scripts/python.sh", "#!/usr/bin/env bash\n" + launcher)
        stub_bin = self.base / "bin"
        stub_bin.mkdir()
        write_lf(stub_bin / "cygpath", '#!/usr/bin/env bash\nprintf "WIN:%s\\n" "$2"\n')
        (stub_bin / "cygpath").chmod(0o755)
        path = os.pathsep.join([str(stub_bin), self.env["PATH"]])
        result = self.bash("-c", 'OSTYPE=msys; source .githooks/post-checkout "$@"', "hook", "old", "new", "1",
                           env={"PATH": path, "ARGV_LOG": str(self.base / "argv.log")})
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.log.read_text()

    def test_windows_launcher_receives_the_worker_command(self):
        text = self.run_windows_branch('printf "%s\\0" "$@" >"$ARGV_LOG"\n')
        argv = (self.base / "argv.log").read_text().split("\0")
        self.assertEqual(argv[:2], ["-I", "-c"])
        self.assertIn("CREATE_NEW_CONSOLE", argv[2])
        checkout_id = text.split()[1]
        self.assertEqual(argv[-6:-1], [".githooks/post-checkout", "--run-provisioning",
                                       f"{self.repo.as_posix()}/scripts/lakebase-branch.sh",
                                       f"{self.repo.as_posix()}/lakebase-branch-post-commit.log", checkout_id])
        self.assertTrue(argv[-7].startswith("WIN:"), argv)
        self.assertEqual(text, f"post-checkout: {checkout_id} running\n")

    def test_windows_launch_failure_is_logged_for_synchronous_fallback(self):
        text = self.run_windows_branch('echo "Python 3.9+ is required." >&2\nexit 1\n')
        self.assertIn(" running\n", text)
        self.assertIn("Python 3.9+ is required.", text)
        self.assertTrue(text.rstrip().endswith("failed"), text)
        self.assertNotIn("succeeded", text)


if __name__ == "__main__":
    unittest.main()
