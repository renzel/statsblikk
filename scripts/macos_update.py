"""Install and run the weekday Statsblikk update as a per-user macOS LaunchAgent."""

import argparse
import os
import plistlib
import shutil
import subprocess
import tempfile
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

LABEL = "no.statsblikk.update"
LIBRARY = Path.home() / "Library"
AGENT = LIBRARY / "LaunchAgents" / f"{LABEL}.plist"
SCRIPT = LIBRARY / "Application Support" / "Statsblikk" / "macos_update.py"
LOG = LIBRARY / "Logs" / "Statsblikk" / "update.log"


def origin() -> str:
    remote = subprocess.check_output(["git", "remote", "get-url", "origin"], text=True).strip()
    if urlsplit(remote).scheme in ("http", "https") and "@" in urlsplit(remote).netloc:
        raise SystemExit("Use an origin URL without embedded credentials.")
    return remote


def install() -> None:
    uv = shutil.which("uv")
    if not uv:
        raise SystemExit("Install uv before setting up the LaunchAgent.")
    for folder in (AGENT.parent, SCRIPT.parent, LOG.parent):
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    config = {
        "Label": LABEL,
        "ProgramArguments": ["/usr/bin/python3", str(SCRIPT), "run", origin()],
        "StartCalendarInterval": [{"Weekday": day, "Hour": 14, "Minute": 0} for day in range(1, 6)],
        "EnvironmentVariables": {
            "PATH": f"{Path(uv).parent}:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
            "GIT_SSH_COMMAND": "ssh -o BatchMode=yes",
            "GIT_TERMINAL_PROMPT": "0",
            "PYTHONUNBUFFERED": "1",
        },
        "StandardOutPath": str(LOG),
        "StandardErrorPath": str(LOG),
    }
    domain = f"gui/{os.getuid()}"
    service = f"{domain}/{LABEL}"
    if subprocess.run(["launchctl", "print", service], capture_output=True).returncode == 0:
        subprocess.run(["launchctl", "bootout", service], check=True)
    shutil.copyfile(__file__, SCRIPT)
    AGENT.write_bytes(plistlib.dumps(config))
    subprocess.run(["launchctl", "bootstrap", domain, AGENT], check=True)
    print(f"Installed {service}. Log: {LOG}")


def update(remote: str, *, dry_run: bool) -> None:
    print(f"{datetime.now().isoformat(timespec='seconds')} Starting update (dry_run={dry_run})", flush=True)
    with tempfile.TemporaryDirectory(prefix="statsblikk-") as folder:

        def run(*args: str) -> None:
            subprocess.run(args, cwd=folder, check=True)

        run("git", "clone", "--quiet", "--depth=1", "--branch=main", "--", remote, ".")
        run("uv", "run", "--frozen", "statsblikk", "update", *(["--no-ai"] if dry_run else []))
        run("git", "add", "--", "data/")
        diff = subprocess.run(["git", "diff", "--cached", "--quiet", "--", "data/"], cwd=folder)
        if diff.returncode == 0:
            print("No data changes.")
            return
        if diff.returncode != 1:
            diff.check_returncode()
        run("git", "commit", "-m", f"Oppdater data ({date.today()})", "--", "data/")
        run("git", "push", *(["--dry-run"] if dry_run else []), "origin", "HEAD:refs/heads/main")
    print(f"{datetime.now().isoformat(timespec='seconds')} Update complete.")


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("install")
    commands.add_parser("run").add_argument("remote")
    commands.add_parser("check")
    args = parser.parse_args()
    if args.action == "install":
        install()
    elif args.action == "check":
        update(origin(), dry_run=True)
    else:
        update(args.remote, dry_run=False)
