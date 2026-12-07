"""Helpers for tests that run the repository's Bash scripts in disposable checkouts.

Only the Python standard library is used, so these tests run on Python 3.9+.
"""

import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile

SOURCE = Path(__file__).resolve().parents[1]


def write_lf(path, text, mode="w"):
    """Write with LF endings on every platform (Path.write_text(newline=) needs 3.10)."""
    with open(path, mode, encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def git_for_windows():
    """The Git for Windows installation directory, or None."""
    git = shutil.which("git")
    if os.name == "nt" and git:
        for parent in Path(git).parents:
            if (parent / "usr" / "bin" / "bash.exe").is_file():
                return parent
    return None


def bash_executable():
    """Bash for running the scripts under test.

    On Windows this is Git's MSYS bash (usr\\bin\\bash.exe). System32\\bash.exe may be
    the WSL launcher, and Git's bin\\bash.exe launcher puts /usr/bin ahead of PATH,
    which would hide the stub tools these tests put first on PATH.
    """
    root = git_for_windows()
    return str(root / "usr" / "bin" / "bash.exe") if root else "bash"


def tool_path(*first):
    """PATH with FIRST ahead of it; on Windows, Git's Unix tools stay available after it."""
    parts = [str(path) for path in first] + [os.environ.get("PATH", "")]
    root = git_for_windows()
    if root:
        parts += [str(root / name / "bin") for name in ("usr", "ucrt64", "mingw64")
                  if (root / name / "bin").is_dir()]
    return os.pathsep.join(parts)


def context_id(user, branch):
    return hashlib.sha256(f"{user}\0{branch}".encode()).hexdigest()[:8]


class ScriptCheckout:
    """A temporary Git checkout containing copies of selected repository files."""

    def __init__(self, files, user="Dev Tester", branch="feature/runtime-test"):
        self.temporary = tempfile.TemporaryDirectory(prefix="datacart scripts ")
        self.base = Path(self.temporary.name).resolve()
        self.root = self.base / "checkout"
        self.bin = self.base / "bin"
        self.root.mkdir()
        self.bin.mkdir()
        for name in files:
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(SOURCE / name, target)
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("GIT_", "LAKEBASE_", "DEV_", "DATACART_", "WATCHFILES_", "MSYS"))}
        self.env.update(
            HOME=self.base.as_posix(), GIT_CONFIG_GLOBAL=str(self.base / "gitconfig"),
            GIT_CONFIG_NOSYSTEM="1", DATABRICKS_CONFIG_FILE=str(self.base / "databrickscfg"),
            PATH=tool_path(self.bin),
        )
        self.git("init", "-q")
        self.git("checkout", "-q", "-b", branch)
        if user is not None:
            self.git("config", "user.name", user)
        self.git("config", "user.email", "dev@example.invalid")
        self.user = user
        self.branch = branch

    def cleanup(self):
        self.temporary.cleanup()

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, env=self.env, check=True,
                              capture_output=True, text=True)

    def stub(self, name, body):
        """Write an executable Bash stub that shadows a tool on PATH."""
        path = self.bin / name
        write_lf(path, "#!/usr/bin/env bash\n" + body)
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return path

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        write_lf(path, text)
        return path

    def bash(self, *args, env=None, input=None, timeout=60):
        merged = dict(self.env)
        merged.update(env or {})
        return subprocess.run([bash_executable(), *args], cwd=self.root, env=merged, input=input,
                              stdin=None if input is not None else subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=timeout)
