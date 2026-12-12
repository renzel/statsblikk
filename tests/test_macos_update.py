import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "macos_update.py"


@pytest.mark.parametrize("mode", ["success", "unchanged", "failed", "check"])
def test_scheduled_update_publishes_only_successful_data(tmp_path: Path, mode: str):
    remote = tmp_path / "remote.git"
    env = {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "HOME": str(tmp_path),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "MODE": mode,
    }

    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=tmp_path, env=env, text=True).strip()

    git("init", "--bare", "--initial-branch=main", str(remote))
    git("init", "--initial-branch=main")
    git("remote", "add", "origin", remote.as_uri())
    (tmp_path / "data").mkdir()
    (tmp_path / "data/runs.json").write_text("[]")
    git("add", "data/")
    env.update({"GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.org"})
    env.update({"GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.org"})
    git("commit", "-m", "Initial data")
    git("push", "origin", "main")
    initial = git("rev-parse", "HEAD")

    uv = tmp_path / "uv"
    uv.write_text(
        """#!/bin/sh
set -eu
if [ "$MODE" = check ]; then
    test "$*" = "run --frozen statsblikk update --no-ai"
else
    test "$*" = "run --frozen statsblikk update"
fi
if [ "$MODE" != unchanged ]; then echo '[{}]' >data/runs.json; fi
echo ignored >unrelated.txt
if [ "$MODE" = failed ]; then exit 1; fi
"""
    )
    uv.chmod(0o700)
    args = ["check"] if mode == "check" else ["run", remote.as_uri()]
    result = subprocess.run([sys.executable, SCRIPT, *args], cwd=tmp_path, env=env)
    assert (result.returncode == 0) == (mode != "failed")
    head = git("--git-dir", str(remote), "rev-parse", "main")
    if mode == "success":
        assert git("--git-dir", str(remote), "diff", "--name-only", initial, head) == "data/runs.json"
    else:
        assert head == initial
    assert git("rev-parse", "HEAD") == initial
    assert (tmp_path / "data/runs.json").read_text() == "[]"
