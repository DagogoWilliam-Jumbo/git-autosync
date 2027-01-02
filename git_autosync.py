#!/usr/bin/env python3
"""
git_autosync.py — watches registered project folders and automatically
commits + pushes to GitHub whenever files change, from any editor, any
tool, any place on disk.

Usage:
    python3 git_autosync.py              # start watching all registered repos
    python3 git_autosync.py add <path>   # register an existing repo folder
    python3 git_autosync.py list         # show registered repos
    python3 git_autosync.py remove <path>

Repos created with new_repo.py are registered automatically. You can also
register any existing git repo (one that already has a GitHub remote) with
the `add` command above.

This watcher re-checks its config every couple of seconds while running,
so a project registered while it's already running gets picked up live.

Requires watchdog: see "Install the Python packages" in README.md.
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
from fnmatch import fnmatchcase
from pathlib import Path

try:
    from watchdog.observers import Observer
    from watchdog.events import FileSystemEventHandler
except ImportError:
    sys.exit(
        "Missing dependency 'watchdog'. In the git-autosync folder, run:\n\n"
        "    python3 -m venv .venv\n    .venv/bin/pip install watchdog rumps\n\n"
        "Then start it with .venv/bin/python instead of python3.\n"
    )

CONFIG_PATH = Path(__file__).resolve().parent / "repos.json"
LOG_PATH = Path(__file__).resolve().parent / "git_autosync.log"
DEBOUNCE_SECONDS = 8  # wait for a quiet period before committing, to batch rapid saves
RETRY_SECONDS = 60  # how often to retry syncs that failed
ALERT_AFTER_SECONDS = 180  # a sync still failing after this long is worth telling the user about

IGNORED_DIR_NAMES = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build"}

# Files that usually hold passwords or keys. They are never uploaded unless .gitignore allows them by name.
PRIVATE_NAMES = (".env*", "*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "id_rsa*", "id_dsa*",
                 "id_ecdsa*", "id_ed25519*", "credentials*", "secrets*", "keys.txt", ".netrc", ".pgpass")
SAFE_NAMES = ("*.example", "*.sample", "*.template", "*.pub")  # blank examples and public keys


def log(msg):
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line)
    with open(LOG_PATH, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_config():
    if CONFIG_PATH.exists():
        return json.loads(CONFIG_PATH.read_text())
    return {"repos": []}


def save_config(cfg):
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2))


def git(args, cwd, timeout=300):
    cmd = ["git"] + args
    # Never wait on a password prompt: nobody can answer it in the background.
    # Ceiling: if this project's .git can't be read, fail. Git would otherwise use one in a folder above.
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GIT_CEILING_DIRECTORIES=str(Path(cwd).parent))
    try:
        return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", env=env, timeout=timeout,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))  # no pop-up windows on Windows
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(cmd, 1, "", "git timed out")


def unreadable(path: Path) -> bool:
    """True if git can't open this folder's own .git, for example because iCloud hasn't downloaded it."""
    top = git(["rev-parse", "--show-toplevel"], cwd=path).stdout.strip()
    return not top or not os.path.samefile(top, path)


def share_ignore_list(path: Path):
    """Let .gitignore upload: older versions of git-sync hid it using the repo's private exclude file."""
    exclude = path / git(["rev-parse", "--git-path", "info/exclude"], cwd=path).stdout.strip()
    lines = exclude.read_text().splitlines() if exclude.is_file() else []
    if ".gitignore" in lines:
        exclude.write_text("".join(line + "\n" for line in lines if line != ".gitignore"))


def untrack_ignored(path: Path):
    """Take ignored files out of git. They stay on this computer."""
    listed = git(["ls-files", "-z", "--cached", "--ignored", "--exclude-standard"], cwd=path).stdout
    names = [name for name in listed.split("\0") if name]
    if names:
        git(["rm", "--cached", "-q", "-f", "--"] + [f":(literal){name}" for name in names], cwd=path)


def private_part(name: str, allowed: set):
    """The part of this path that looks private ("config/.env"), or None. `allowed` holds exceptions."""
    parts = name.split("/")
    if any(fnmatchcase(parts[-1].lower(), safe) for safe in SAFE_NAMES):
        return None
    for i, part in enumerate(parts):
        prefix = "/".join(parts[:i + 1])
        if any(fnmatchcase(part.lower(), private) for private in PRIVATE_NAMES) and not {part, prefix} & allowed:
            return prefix
    return None


def private_files(path: Path, names):
    """{file: private part} for the names that must not be uploaded."""
    ignore = path / ".gitignore"
    lines = ignore.read_text(encoding="utf-8", errors="replace").splitlines() if ignore.is_file() else []
    # Only an exact name counts as permission: "!*.json" wasn't written with credentials.json in mind.
    allowed = {line[1:].strip().strip("/") for line in lines if line.startswith("!")}
    found = {name: private_part(name, allowed) for name in names if name}
    return {name: part for name, part in found.items() if part}


def newly_added_private(path: Path):
    added = git(["diff", "--cached", "--name-only", "--no-renames", "--diff-filter=A", "-z"], cwd=path)
    if added.returncode != 0:
        raise RuntimeError(f"couldn't check for private files: {added.stderr.strip()}")
    return private_files(path, added.stdout.split("\0"))


def keep_private(path: Path):
    """Put newly added password and key files on the ignore list instead of uploading them.

    Files already on GitHub are left alone. Returns what was added to .gitignore.
    """
    found = newly_added_private(path)
    if not found:
        return []
    git(["reset", "-q"], cwd=path)  # unstage everything; it is added again below
    # Ignore a whole private folder, unless some of it is already on GitHub: that would remove it there.
    folders = {part for part in set(found.values()) - set(found)
               if not git(["ls-files", "--", f":(literal){part}"], cwd=path).stdout}
    kept = {part + "/" if part in folders else name for name, part in found.items()}
    ignore = path / ".gitignore"
    old = ignore.read_bytes() if ignore.is_file() else b""
    lines = ["/" + re.sub(r"([\\*?\[ ])", r"\\\1", item) for item in sorted(kept)]
    lines = [line for line in lines if line.encode() not in old.splitlines()]  # may be there from a failed try
    if lines:
        with open(ignore, "a", encoding="utf-8", newline="\n") as f:
            f.write("\n" if old and not old.endswith(b"\n") else "")
            f.write("# Kept off GitHub by git-sync. To upload one, add a line with ! and its name below.\n")
            f.write("\n".join(lines) + "\n")
    git(["add", "-A"], cwd=path)
    untrack_ignored(path)
    left = newly_added_private(path)
    if left:  # for example a second .gitignore further down that lets it through
        git(["reset", "-q"], cwd=path)
        raise RuntimeError(f"nothing was uploaded, because these look private: {', '.join(list(left)[:5])}. "
                           "Add them to .gitignore")
    return sorted(kept)


def gone_reason(path: Path, check_github=True):
    """What has been deleted ("folder" or "repository"), or None if the project is still there."""
    if not (path / ".git").exists():
        return "folder"
    if check_github:
        result = git(["ls-remote", "--heads"], cwd=path)
        # Only a definite "no such repository": being offline or signed out must not count.
        error = result.stderr.lower()
        if result.returncode != 0 and ("repository not found" in error
                                       or ("repository '" in error and "' not found" in error)
                                       or "does not appear to be a git repository" in error):
            return "repository"
    return None


def unpushed(path: Path) -> bool:
    """True if there are local commits the upstream branch doesn't have."""
    result = git(["rev-list", "--count", "@{u}..HEAD"], cwd=path)
    return result.returncode == 0 and result.stdout.strip() != "0"


def new_branch(path: Path) -> bool:
    """True on a branch that isn't on GitHub under its own name yet, in a repo that already is."""
    branch = git(["symbolic-ref", "-q", "--short", "HEAD"], cwd=path).stdout.strip()
    if not branch or git(["config", f"branch.{branch}.merge"], cwd=path).stdout.strip() == f"refs/heads/{branch}":
        return False
    # Never publish a project for the first time: something must have been pushed or fetched before.
    return bool(git(["for-each-ref", "refs/remotes/origin"], cwd=path).stdout.strip())


def needs_manual_fix(path: Path) -> bool:
    """True mid-merge/rebase or with conflicts: committing then would push conflict markers."""
    markers = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "rebase-merge", "rebase-apply")
    if any((path / ".git" / m).exists() for m in markers):
        return True
    return bool(git(["ls-files", "--unmerged"], cwd=path).stdout.strip())


_repo_locks = {}
_last_problem = {}  # path -> last problem logged, so retries don't flood the log


kept_private = []  # (path, names) kept off GitHub, for the menu app to tell the user about
_failing = {}  # path -> (when it started failing, latest problem)
_observer = None
_heartbeat = None  # when the watch loop last went round


def report(path: Path, kind: str, detail: str):
    since = _failing.get(path, (time.monotonic(), None))[0]
    _failing[path] = (since, f"{kind}: {detail.strip()}")
    if _last_problem.get(path) != kind:
        _last_problem[path] = kind
        log(f"{kind} in {path}: {detail.strip()}")


def succeeded(path: Path):
    _failing.pop(path, None)
    _last_problem.pop(path, None)


def still_stuck(path: Path):
    """False once nothing is left to send, for example after a fix made by hand."""
    ahead = git(["rev-list", "--count", "@{u}..HEAD"], cwd=path)
    if ahead.returncode != 0 or ahead.stdout.strip() != "0" or needs_manual_fix(path):
        return True
    return bool(git(["status", "--porcelain"], cwd=path).stdout.strip())


def failing_syncs(after=ALERT_AFTER_SECONDS):
    """{path: problem} for folders that have been failing for a while."""
    problems = {}
    for path, (since, problem) in list(_failing.items()):
        if not (path / ".git").exists():
            _failing.pop(path, None)  # deleted: the menu app asks about that separately
        elif time.monotonic() - since >= after:
            if still_stuck(path):
                problems[path] = problem
            else:
                succeeded(path)
    return problems


def watching_stopped():
    """True if changes are no longer being noticed."""
    if _heartbeat is None:
        return False  # not started
    return time.monotonic() - _heartbeat > 120 or not _observer.is_alive()


def sync_repo(path: Path):
    """Stage, commit (if there's anything to commit), and push anything not yet pushed."""
    with _repo_locks.setdefault(path, threading.Lock()):
        try:
            _sync_repo(path)
        except Exception as error:
            report(path, "SYNC ERROR", str(error))


def _sync_repo(path: Path):
    if not (path / ".git").exists():
        report(path, "SKIP (not a git repo)", "missing .git")
        return
    if unreadable(path):
        report(path, "SKIP (can't read the project's git files)",
               "nothing was saved. If the folder is in iCloud, download it in Finder or move it out of iCloud")
        return
    if needs_manual_fix(path):
        report(path, "SKIP (unfinished merge or rebase)", "resolve manually")
        return

    share_ignore_list(path)
    add = git(["add", "-A"], cwd=path)
    if add.returncode != 0:
        report(path, "ADD FAILED", f"{add.stderr.strip()} (will retry)")
        return
    # Anything on the ignore list that was committed earlier comes off GitHub.
    untrack_ignored(path)
    kept = keep_private(path)
    if kept:
        kept_private.append((path, kept))
        log(f"Kept off GitHub in {path}: {', '.join(kept)} (added to .gitignore)")
    if git(["diff", "--cached", "--quiet"], cwd=path).returncode != 0:
        commit = git(["commit", "-m", f"Auto-sync: {time.strftime('%Y-%m-%d %H:%M:%S')}"], cwd=path)
        if commit.returncode != 0:
            report(path, "COMMIT FAILED", commit.stderr or commit.stdout)
            return
    elif not unpushed(path) and not new_branch(path):
        if not still_stuck(path):
            succeeded(path)
        return  # nothing to commit and nothing waiting to be pushed

    if new_branch(path):
        push = git(["push", "-u", "origin", "HEAD"], cwd=path)
        if push.returncode != 0:
            report(path, "PUSH FAILED", f"{push.stderr.strip()} (will retry)")
            return
        succeeded(path)
        log(f"Synced {path}")
        return

    push = git(["push"], cwd=path)
    if push.returncode != 0:
        # Common cause: remote has commits we don't (pushed from elsewhere). Rebase and retry once.
        pull = git(["pull", "--rebase", "--autostash"], cwd=path)
        if pull.returncode != 0:
            git(["rebase", "--abort"], cwd=path)  # leave the folder as it was, not half-merged
            report(path, "PULL FAILED", f"{pull.stderr.strip()} (will retry; conflicts need resolving manually)")
            return
        push = git(["push"], cwd=path)
        if push.returncode != 0:
            report(path, "PUSH FAILED", f"{push.stderr.strip()} (will retry)")
            return
    succeeded(path)
    log(f"Synced {path}")


class RepoWatcher(FileSystemEventHandler):
    def __init__(self, path: Path):
        self.path = path
        self._timer = None
        self._lock = threading.Lock()

    def _schedule_sync(self):
        with self._lock:
            if self._timer:
                self._timer.cancel()
            self._timer = threading.Timer(DEBOUNCE_SECONDS, sync_repo, args=(self.path,))
            self._timer.daemon = True
            self._timer.start()

    def cancel(self):
        with self._lock:
            if self._timer:
                self._timer.cancel()

    def _is_ignored(self, event_path: str) -> bool:
        parts = Path(event_path).relative_to(self.path).parts
        return any(p in IGNORED_DIR_NAMES for p in parts)

    def on_any_event(self, event):
        # An error here would kill the one thread that delivers events for every folder.
        try:
            if not self._is_ignored(event.src_path):
                self._schedule_sync()
        except ValueError:
            pass  # the tracked folder itself was moved or deleted
        except Exception as error:
            log(f"Could not handle a change in {self.path}: {error}")


def add_problem(path: Path):
    """Why this folder can't be auto-synced, or None if it can."""
    if not (path / ".git").exists():
        return f"{path} is not a git repo. Use new_repo.py, or New project… in the menu."
    branch = git(["symbolic-ref", "--short", "HEAD"], cwd=path).stdout.strip()
    if not branch or (git(["config", f"branch.{branch}.remote"], cwd=path).stdout.strip() in ("", ".")
                      and not new_branch(path)):
        if git(["remote"], cwd=path).stdout.strip():
            return f"{path} has never been pushed from this branch. Run `git push -u origin HEAD` in it first."
        return f"{path} is not connected to GitHub. Use new_repo.py, or New project… in the menu."
    return None


def cmd_add(path_str):
    path = Path(path_str).expanduser().resolve()
    problem = add_problem(path)
    if problem:
        sys.exit(problem)
    cfg = load_config()
    if any(Path(r["path"]).resolve() == path for r in cfg["repos"]):
        print("Already registered.")
        return
    cfg["repos"].append({"name": path.name, "path": str(path)})
    save_config(cfg)
    print(f"Registered {path} for auto-sync.")


def cmd_remove(path_str):
    path = Path(path_str).expanduser().resolve()
    cfg = load_config()
    cfg["repos"] = [r for r in cfg["repos"] if Path(r["path"]).resolve() != path]
    save_config(cfg)
    print(f"Removed {path} from auto-sync.")


def cmd_list():
    cfg = load_config()
    if not cfg["repos"]:
        print("No repos registered yet. Use `python3 new_repo.py <name>` or `python3 git_autosync.py add <path>`.")
        return
    for r in cfg["repos"]:
        print(f"  {r['name']}  ->  {r['path']}")


def cmd_watch():
    """
    Runs forever. Re-reads repos.json periodically, so any project
    registered (via new_repo.py or `add`) while this is already running
    gets picked up live — no restart needed.
    """
    global _observer, _heartbeat
    observer = _observer = Observer()
    observer.start()
    _heartbeat = time.monotonic()
    watched = {}  # resolved path -> (ObservedWatch, RepoWatcher)
    missing = set()
    last_retry = time.monotonic()

    log("git_autosync is running. Press Ctrl+C to stop.")

    try:
        first = True
        while True:
            _heartbeat = time.monotonic()
            # Checked every time round, so a deleted folder is noticed without a config change.
            try:
                repos = load_config().get("repos", [])
            except ValueError:  # caught the file half-written; read it again shortly
                time.sleep(2)
                continue
            wanted = {}
            for r in repos:
                path = Path(r["path"]).expanduser().resolve()
                if path.is_dir():
                    wanted[path] = True
                    missing.discard(path)
                elif path not in missing:
                    missing.add(path)
                    log(f"WARNING: registered path {path} does not exist, skipping")

            if first or set(wanted) != set(watched):
                first = False
                # Start watching anything new
                for path in wanted:
                    if path not in watched:
                        handler = RepoWatcher(path)
                        watched[path] = (observer.schedule(handler, str(path), recursive=True), handler)
                        log(f"Watching {path}")
                        handler._schedule_sync()  # catch edits made while we weren't running

                # Stop watching anything removed from the config
                for path in list(watched):
                    if path not in wanted:
                        watch, handler = watched[path]
                        observer.unschedule(watch)
                        handler.cancel()  # drop any sync still waiting to run
                        del watched[path]
                        _failing.pop(path, None)
                        log(f"Stopped watching {path}")

                if not watched:
                    log("No repos registered yet. Run `new_repo.py <name>` or `git_autosync.py add <path>` "
                        "from anywhere -- this watcher will pick it up automatically.")

            if time.monotonic() - last_retry >= RETRY_SECONDS:
                last_retry = time.monotonic()
                for path, (_, handler) in watched.items():
                    if (path / ".git").exists() and (path in _failing or unpushed(path) or new_branch(path)):
                        handler._schedule_sync()

            time.sleep(2)
    except KeyboardInterrupt:
        observer.stop()
    observer.join()


def main():
    args = sys.argv[1:]
    if not args:
        cmd_watch()
    elif args[0] == "add" and len(args) == 2:
        cmd_add(args[1])
    elif args[0] == "remove" and len(args) == 2:
        cmd_remove(args[1])
    elif args[0] == "list":
        cmd_list()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
