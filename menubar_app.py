#!/usr/bin/env python3
"""
menubar_app.py — a macOS menu-bar front end for git_autosync.py / new_repo.py.

Shows every tracked project and its sync status in the menu bar, and lets
you create a new GitHub repo (or add an existing folder) without opening
Terminal. The actual watching/committing/pushing logic is unchanged —
this just wraps it in a UI.

Requires rumps: see "Install the Python packages" in README.md.
"""
import subprocess
import sys
import threading
import time
from pathlib import Path

try:
    import rumps
except ImportError:
    sys.exit("Missing dependency 'rumps'. In the git-autosync folder, run:\n\n"
             "    .venv/bin/pip install watchdog rumps\n")

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dialogs  # noqa: E402
import git_autosync as ga  # noqa: E402

NEW_REPO_SCRIPT = HERE / "new_repo.py"


def last_synced_line(path_str):
    """Scan the log for the most recent 'Synced <path>' entry, newest first."""
    if not ga.LOG_PATH.exists():
        return None
    try:
        lines = ga.LOG_PATH.read_text().splitlines()
    except Exception:
        return None
    needle = f"Synced {path_str}"
    for line in reversed(lines):
        if needle in line:
            return line
    return None


def git_status_label(path_str):
    p = Path(path_str)
    if not p.is_dir():
        return "folder deleted or moved"
    if not (p / ".git").exists():
        return "not a git repo"
    out = ga.git(["status", "--porcelain"], cwd=p, timeout=5)
    if out.returncode != 0:
        return "unknown"
    if ga.needs_manual_fix(p):
        return "conflict, fix manually"
    if out.stdout.strip():
        return "pending changes"
    if ga.unpushed(p):
        return "not pushed yet"
    synced = last_synced_line(str(p))
    if synced:
        # "[2026-12-23 18:17:41] Synced /path" -> show just the time
        ts = synced.split("]")[0].lstrip("[")
        return f"synced ({ts.split(' ')[-1]})"
    return "synced"


def notify(subtitle, message):
    # rumps.notification needs an app bundle, which a plain script doesn't have.
    script = ('on run argv\n'
              'display notification (item 2 of argv) with title "auto-commit" subtitle (item 1 of argv)\n'
              'end run')
    subprocess.run(["osascript", "-e", script, subtitle, message], capture_output=True)


def ask_name(default):
    """Ask for the repo name. Returns None if cancelled or unusable."""
    name = dialogs.ask_text("New project", "Project name (this becomes the GitHub repo name):", default)
    if not name:
        return None
    if "/" in name or name.startswith((".", "-")):
        dialogs.choose("Can't use that name", "A name can't contain '/' or start with '.' or '-'.", ["OK"])
        return None
    return name


def ask_parent_folder(name):
    """Ask where the new folder should go. Returns a Path, or None."""
    entered = dialogs.ask_folder(
        f"Where should '{name}' be created?",
        "Choose the location to create it in: type a path, drag a folder onto the box, or click Browse.",
        "Create here",
    )
    return to_folder(entered) if entered else None


def to_folder(entered):
    """Turn what was typed or dropped into a real folder, or explain why not."""
    # Dragging into a Terminal or "Copy as Pathname" can leave quotes around the path.
    folder = Path(entered.strip("'\"")).expanduser()
    if not folder.is_absolute() or not folder.is_dir():
        dialogs.choose("Folder not found", f"There is no folder at:\n{entered}", ["OK"])
        return None
    return folder.resolve()


def ask_existing_folder(title):
    """Ask for a folder that is safe to sync. Returns a Path, or None."""
    entered = dialogs.ask_folder(title)
    if not entered:
        return None
    folder = to_folder(entered)
    if not folder:
        return None
    home = Path.home().resolve()
    if folder == home or folder in home.parents:
        dialogs.choose("Folder too broad",
                       "That would upload all your personal files. Choose a project folder instead.", ["OK"])
        return None
    return folder


class AutoCommitApp(rumps.App):
    def __init__(self):
        super().__init__("auto-commit", title="git-sync", quit_button=None,
                         icon=str(HERE / "menubar-icon.png"), template=True)  # follows light/dark menu bar
        self.project_items = {}
        self.menu_stale = False
        self.result = None  # (title, message) to show after a background job
        self.gone = {}  # path -> "folder" or "repository", waiting to be confirmed
        self.asked = set()  # don't ask twice about the same thing while running
        self.asking = False
        self.warned = set()  # failures already shown; cleared when they recover
        dialogs.install_edit_menu()
        self.rebuild_menu()
        self.watch_thread = threading.Thread(target=ga.cmd_watch, daemon=True)
        self.watch_thread.start()
        self.timer = rumps.Timer(self.refresh, 10)
        self.timer.start()
        # Menus may only be changed on the main thread, so workers just set a flag.
        self.stale_timer = rumps.Timer(self.rebuild_if_stale, 1)
        self.stale_timer.start()
        threading.Thread(target=self.watch_for_deletions, daemon=True).start()

    def find_deleted(self, check_github):
        for r in ga.load_config().get("repos", []):
            try:
                reason = ga.gone_reason(Path(r["path"]), check_github)
            except OSError:
                continue  # it changed while we looked; try again next time
            if reason:
                self.gone[r["path"]] = reason
            elif check_github:
                self.gone.pop(r["path"], None)
                self.asked.discard(r["path"])

    def watch_for_deletions(self):
        rounds = 0
        while True:
            # Folders every 10 seconds; GitHub every 5 minutes.
            self.find_deleted(check_github=rounds % 30 == 0)
            rounds += 1
            time.sleep(10)

    def warn_if_broken(self):
        """One pop-up when watching stops or a folder keeps failing to sync."""
        if self.asking:
            return
        broken = {path: problem for path, problem in ga.failing_syncs().items() if str(path) not in self.gone}
        if ga.watching_stopped():
            broken["watcher"] = ""
        self.warned &= set(broken)
        new = [key for key in broken if key not in self.warned]
        if not new:
            return
        key = new[0]
        self.warned.add(key)
        if key == "watcher":
            title = "git-sync has stopped watching"
            detail = "Changes are not being synced. Restart your Mac, or restart git-sync from Terminal."
        else:
            title = f"{key.name} is not syncing"
            detail = f"{key}\n\n{broken[key][:300]}\n\nOpen sync log for details."
        self.asking = True
        choice = dialogs.choose(title, detail, ["OK", "Open sync log"])
        self.asking = False
        if choice == "Open sync log":
            self.open_log(None)

    def tell_kept_private(self):
        if self.asking or not ga.kept_private:
            return
        path, names = ga.kept_private.pop(0)
        listed = "\n".join(names[:10]) + (f"\n…and {len(names) - 10} more" if len(names) > 10 else "")
        self.asking = True
        choice = dialogs.choose(
            f"Private files in {path.name} were kept off GitHub",
            f"These look like passwords or keys, so they stay only on this Mac:\n\n{listed}\n\n"
            f"To upload one anyway, add a line with ! and its name to the end of .gitignore, "
            f"for example:\n!{names[0].rstrip('/')}", ["OK", "Open .gitignore"])
        self.asking = False
        if choice == "Open .gitignore":
            subprocess.run(["open", "-t", str(path / ".gitignore")])

    def confirm_deleted(self):
        """Ask about one deleted project; on confirmation, stop syncing it."""
        if self.asking:
            return
        waiting = [path for path in self.gone if path not in self.asked]
        if not waiting:
            return
        path = waiting[0]
        reason = self.gone[path]
        self.asked.add(path)
        if reason == "folder" and (Path(path) / ".git").exists():
            self.asked.discard(path)  # it came back
            del self.gone[path]
            return
        if reason == "folder":
            title, detail = "A synced folder was deleted", "It is no longer at this location (deleted or moved)."
        else:
            title, detail = "A GitHub repository was deleted", "GitHub says this folder's repository doesn't exist."
        self.asking = True
        choice = dialogs.choose(
            title, f"{path}\n\n{detail}\n\nStop syncing it? Nothing else is deleted.",
            ["Stop syncing", "Not now"],
        )
        self.asking = False
        if choice == "Stop syncing":
            ga.cmd_remove(path)
            ga.log(f"Stopped syncing {path}: {reason} deleted (confirmed)")
            self.gone.pop(path, None)
            self.asked.discard(path)
            self.menu_stale = True

    def rebuild_if_stale(self, _):
        if self.menu_stale:
            self.menu_stale = False
            self.rebuild_menu()
        if self.result:
            (title, message), self.result = self.result, None
            dialogs.choose(title, message, ["OK"])
        self.confirm_deleted()
        self.warn_if_broken()
        self.tell_kept_private()

    def rebuild_menu(self):
        if self.project_items or len(self.menu):
            self.menu.clear()
        self.project_items = {}
        cfg = ga.load_config()
        repos = cfg.get("repos", [])
        if not repos:
            self.menu.add(rumps.MenuItem("No projects yet"))
        for r in repos:
            item = rumps.MenuItem(f'{r["name"]} — checking…')
            self.project_items[r["path"]] = item
            self.menu.add(item)
        self.menu.add(rumps.separator)
        self.menu.add(rumps.MenuItem("New project…", callback=self.new_project))
        self.menu.add(rumps.MenuItem("Add this folder…", callback=self.add_existing))
        self.menu.add(rumps.MenuItem("Open sync log", callback=self.open_log))
        self.menu.add(rumps.separator)
        # Quit stops one folder; the app itself stays in the menu bar.
        quit_menu = rumps.MenuItem("Quit")
        names = [r["name"] for r in repos]
        for r in repos:
            label = r["name"] if names.count(r["name"]) == 1 else f'{r["name"]} ({r["path"]})'
            quit_menu.add(rumps.MenuItem(label, callback=lambda _, path=r["path"]: self.stop_syncing(path)))
        if not repos:
            quit_menu.add(rumps.MenuItem("No folders are syncing"))
        self.menu.add(quit_menu)
        self.refresh(None)

    def refresh(self, _):
        cfg = ga.load_config()
        current = {r["path"]: r["name"] for r in cfg.get("repos", [])}
        if set(current) != set(self.project_items):
            self.rebuild_menu()
            return
        for path, item in self.project_items.items():
            name = current.get(path, Path(path).name)
            item.title = f"{name} — {git_status_label(path)}"

    def stop_syncing(self, path):
        choice = dialogs.choose(
            "Stop syncing this folder?",
            f"{path}\n\nNothing is deleted from your Mac or GitHub. "
            "To start again, choose 'Add this folder…'.",
            ["Stop syncing", "Cancel"],
        )
        if choice == "Stop syncing":
            ga.cmd_remove(path)
            self.menu_stale = True

    def new_project(self, _):
        choice = dialogs.choose(
            "New project",
            "Make a brand new folder, or use a folder you already have?",
            ["Create a new folder", "Use an existing folder", "Cancel"],
        )
        if choice == "Create a new folder":
            self.create_new_folder()
        elif choice == "Use an existing folder":
            self.use_existing_folder()

    def create_new_folder(self):
        name = ask_name("")
        if not name:
            return
        parent = ask_parent_folder(name)
        if not parent:
            return
        folder = parent / name
        if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
            dialogs.choose("That already exists",
                           f"{folder} is already there. Pick another name or place, "
                           "or choose 'Use an existing folder'.", ["OK"])
            return
        self.create_repo(name, str(folder))

    def use_existing_folder(self):
        folder = ask_existing_folder("Which folder?")
        if not folder:
            return
        if (folder / ".git").exists() and ga.git(["remote", "get-url", "origin"], cwd=folder).returncode == 0:
            if dialogs.choose("Already connected to a repository",
                              f"Start auto-syncing {folder}?", ["Start syncing", "Cancel"]) == "Start syncing":
                self.register(folder)
            return
        name = ask_name(folder.name)
        if name:
            self.create_repo(name, str(folder))

    def create_repo(self, name, path):
        choice = dialogs.choose(
            "Visibility",
            f"Everything in {path} will be uploaded to GitHub, except files on its ignore list and "
            f"files named like passwords or keys. Make '{name}' private or public?",
            ["Private", "Public", "Cancel"],
        )
        if choice == "Cancel":
            return

        def do_create():
            args = [sys.executable, str(NEW_REPO_SCRIPT), name, path]
            if choice == "Public":
                args.append("--public")
            result = subprocess.run(args, capture_output=True, text=True)
            if result.returncode == 0:
                ga.log(f"Created repo '{name}' from {path}")
                kept = [line for line in result.stdout.splitlines() if line.startswith("Kept off GitHub")]
                self.result = ("Project created",
                               "\n\n".join([f"'{name}' is on GitHub and syncing from:\n{path}"] + kept))
            else:
                output = f"{result.stdout}\n{result.stderr}".strip() or "unknown error"
                ga.log(f"CREATE FAILED for '{name}' at {path}:\n{output}")
                self.result = ("Couldn't create the project",
                               "\n".join(output.splitlines()[-4:])[-400:] + "\n\nFull details: Open sync log.")
            self.menu_stale = True

        threading.Thread(target=do_create, daemon=True).start()

    def add_existing(self, _):
        folder = ask_existing_folder("Add an existing folder")
        if folder:
            self.register(folder)

    def register(self, folder):
        problem = ga.add_problem(Path(folder))
        if problem:
            dialogs.choose("Can't sync this folder yet", problem, ["OK"])
            return

        def do_add():
            result = subprocess.run(
                [sys.executable, str(HERE / "git_autosync.py"), "add", str(folder)],
                capture_output=True, text=True,
            )
            lines = (result.stdout or result.stderr or "").strip().splitlines()
            notify("Add folder", lines[-1][:200] if lines else "unknown error")
            self.menu_stale = True

        threading.Thread(target=do_add, daemon=True).start()

    def open_log(self, _):
        subprocess.run(["open", str(ga.LOG_PATH)])


if __name__ == "__main__":
    AutoCommitApp().run()
