#!/usr/bin/env python3
"""
new_repo.py — create a GitHub repo for a project folder and register it
for automatic syncing by git_autosync.py.

Usage:
    python3 new_repo.py <repo-name>                 # asks where to create the folder
    python3 new_repo.py <repo-name> /path/to/folder # uses/creates that folder instead
    python3 new_repo.py <repo-name> --public        # make it public (default: private)

Requires:
    - git
    - GitHub CLI (`gh`), already authenticated: run `gh auth login` once, yourself,
      before using this script. This script never asks for or touches your
      GitHub password or token.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from git_autosync import (PRIVATE_NAMES, SAFE_NAMES, git, keep_private, private_files, share_ignore_list,
                          unreadable, untrack_ignored)

CONFIG_PATH = Path(__file__).resolve().parent / "repos.json"

DEFAULT_GITIGNORE = """\
# Passwords and keys. To upload one anyway, add a line with ! and its name at the end.
""" + "\n".join(PRIVATE_NAMES + tuple(f"!{safe}" for safe in SAFE_NAMES)) + """

# OS / editor noise
.DS_Store
Thumbs.db
*.swp

# Common dependency / build dirs
node_modules/
__pycache__/
.venv/
venv/
dist/
build/
*.pyc
"""


def run(cmd, cwd=None, check=True):
    print(f"$ {' '.join(cmd)}")
    result = subprocess.run(cmd, cwd=cwd, text=True)
    if check and result.returncode != 0:
        sys.exit(f"Command failed: {' '.join(cmd)}")
    return result


def load_config():
    if CONFIG_PATH.exists():
        return json.loads(CONFIG_PATH.read_text())
    return {"repos": []}


def save_config(cfg):
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2))


def ask_location(name):
    """Ask where the new project folder should be created."""
    try:
        while True:
            entered = input(f"Where should the '{name}' folder be created? Type or drag a folder here: ")
            # Dragging onto Terminal adds quotes or backslashes to the path.
            entered = entered.strip().strip("'\"").replace("\\ ", " ")
            parent = Path(entered).expanduser()
            if entered and parent.is_dir():
                return (parent / name).resolve()
            print("That isn't a folder, try again (Ctrl+C to cancel).")
    except (EOFError, KeyboardInterrupt):
        sys.exit("\nCancelled.")


def main():
    parser = argparse.ArgumentParser(description="Create a GitHub repo and register it for auto-sync.")
    parser.add_argument("name", help="Name of the repository to create on GitHub")
    parser.add_argument("path", nargs="?", default=None, help="Folder to use, created if missing (asked for if left out)")
    parser.add_argument("--public", action="store_true", help="Create a public repo (default: private)")
    args = parser.parse_args()

    # Make sure gh is available and authenticated
    gh_check = subprocess.run(["gh", "auth", "status"], capture_output=True, text=True)
    if gh_check.returncode != 0:
        sys.exit(
            "GitHub CLI isn't authenticated yet.\n"
            "Run this once yourself, then try again:\n\n    gh auth login\n"
        )

    folder = Path(args.path).expanduser().resolve() if args.path else ask_location(args.name)
    folder.mkdir(parents=True, exist_ok=True)

    # Init git if needed
    if not (folder / ".git").exists():
        run(["git", "init"], cwd=folder)
    if unreadable(folder):  # git would otherwise use a repository in a folder above
        sys.exit(f"Can't read the git files in {folder}. If it is in iCloud, download it in Finder first.")

    # Uploading sends the whole saved history, including private files that were deleted since.
    history = git(["-c", "log.showRoot=true", "log", "--format=", "--name-only", "--no-renames", "-m",
                   "--diff-filter=A", "-z", "HEAD"], cwd=folder)
    if history.returncode != 0 and git(["rev-parse", "--verify", "HEAD"], cwd=folder).returncode == 0:
        sys.exit(f"Nothing was uploaded: couldn't check the Git history for private files. {history.stderr.strip()}")
    found = private_files(folder, {name.strip("\n") for name in history.stdout.split("\0")})
    if found:
        sys.exit("Nothing was uploaded: this folder's Git history holds files that look private: "
                 f"{', '.join(sorted(found)[:5])}. Take them out of the history first, or allow one "
                 "by adding a line with ! and its name to .gitignore.")

    # Add a .gitignore if there isn't one
    gitignore = folder / ".gitignore"
    if not gitignore.exists():
        gitignore.write_text(DEFAULT_GITIGNORE, encoding="utf-8")

    # Upload .gitignore, but keep everything it lists on this computer only.
    share_ignore_list(folder)
    run(["git", "add", "-A"], cwd=folder)
    untrack_ignored(folder)
    try:
        kept = keep_private(folder)
    except RuntimeError as error:
        sys.exit(str(error))

    # Make sure there's at least one commit (gh repo create --push needs this)
    diff = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=folder)
    has_head = subprocess.run(["git", "rev-parse", "--verify", "HEAD"], cwd=folder, capture_output=True)
    if diff.returncode != 0 or has_head.returncode != 0:
        # --allow-empty: a folder whose files are all ignored still needs a first commit.
        run(["git", "commit", "--allow-empty", "-m", "Initial commit"], cwd=folder, check=False)

    visibility = "--public" if args.public else "--private"

    # Create the GitHub repo from this folder and push
    run(
        ["gh", "repo", "create", args.name, visibility, "--source", str(folder), "--remote", "origin", "--push"],
        cwd=folder,
    )

    # Register with the auto-sync watcher
    cfg = load_config()
    existing = {Path(r["path"]).resolve() for r in cfg["repos"]}
    if folder not in existing:
        cfg["repos"].append({"name": args.name, "path": str(folder)})
        save_config(cfg)
        print(f"Registered {folder} for auto-sync.")
    else:
        print(f"{folder} was already registered for auto-sync.")

    if kept:
        print(f"Kept off GitHub: {', '.join(kept)} (added to .gitignore)")
    print(f"\nDone. '{args.name}' is live on GitHub and will auto-sync from {folder}.")


if __name__ == "__main__":
    main()
