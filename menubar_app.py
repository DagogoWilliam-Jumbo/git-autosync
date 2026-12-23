#!/usr/bin/env python3
"""
menubar_app.py — a macOS menu-bar front end for git_autosync.py / new_repo.py.

Shows every tracked project and its sync status in the menu bar, and lets
you create a new GitHub repo (or add an existing folder) without opening
Terminal. The actual watching/committing/pushing logic is unchanged —
this just wraps it in a UI.

Requires:
    pip3 install --user rumps
"""
import subprocess
import sys
import threading
import time
from pathlib import Path

try:
    import rumps
    from AppKit import NSApplication
except ImportError:
    sys.exit("Missing dependency 'rumps'. Install it with:\n\n    pip3 install --user rumps\n")

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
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
    if not (p / ".git").exists():
        return "not a git repo"
    try:
        out = subprocess.run(
            ["git", "status", "--porcelain"], cwd=str(p),
            capture_output=True, text=True, timeout=5,
        )
    except Exception:
        return "unknown"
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


def bring_to_front():
    # Otherwise dialogs from a menu-bar script can open behind other windows.
    NSApplication.sharedApplication().activateIgnoringOtherApps_(True)


class AutoCommitApp(rumps.App):
    def __init__(self):
        super().__init__("auto-commit", title="git-sync", quit_button=None)
        self.project_items = {}
        self.menu_stale = False
        self.rebuild_menu()
        self.watch_thread = threading.Thread(target=ga.cmd_watch, daemon=True)
        self.watch_thread.start()
        self.timer = rumps.Timer(self.refresh, 10)
        self.timer.start()
        # Menus may only be changed on the main thread, so workers just set a flag.
        self.stale_timer = rumps.Timer(self.rebuild_if_stale, 1)
        self.stale_timer.start()

    def rebuild_if_stale(self, _):
        if self.menu_stale:
            self.menu_stale = False
            self.rebuild_menu()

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
        self.menu.add(rumps.MenuItem("Quit", callback=rumps.quit_application))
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

    def new_project(self, _):
        bring_to_front()
        name_resp = rumps.Window(
            "Project name (this becomes the GitHub repo name):",
            title="New project", default_text="", ok="Next", cancel="Cancel",
        ).run()
        name = name_resp.text.strip()
        if not name_resp.clicked or not name:
            return

        folder_resp = rumps.Window(
            f"Folder to use (leave blank to create ~/{name}):",
            title="Project folder", default_text="", ok="Next", cancel="Cancel",
        ).run()
        if not folder_resp.clicked:
            return
        path = folder_resp.text.strip() or str(Path.home() / name)

        # "ok" returns 1, "cancel" 0, "other" -1
        choice = rumps.alert(
            title="Visibility",
            message=f"Make '{name}' public or private on GitHub?",
            ok="Private", cancel="Cancel", other="Public",
        )
        if choice not in (1, -1):
            return

        def do_create():
            args = [sys.executable, str(NEW_REPO_SCRIPT), name, path]
            if choice == -1:
                args.append("--public")
            result = subprocess.run(args, capture_output=True, text=True)
            if result.returncode == 0:
                notify("Repo created", f"'{name}' is live on GitHub")
            else:
                err = (result.stderr or result.stdout or "unknown error").strip().splitlines()[-1][:200]
                notify("Couldn't create repo", err)
            self.menu_stale = True

        threading.Thread(target=do_create, daemon=True).start()

    def add_existing(self, _):
        bring_to_front()
        resp = rumps.Window(
            "Full path to an existing git repo (with a GitHub remote already set up):",
            title="Add existing folder", default_text=str(Path.home()), cancel="Cancel",
        ).run()
        if not resp.clicked or not resp.text.strip():
            return
        path = resp.text.strip()

        def do_add():
            result = subprocess.run(
                [sys.executable, str(HERE / "git_autosync.py"), "add", path],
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
