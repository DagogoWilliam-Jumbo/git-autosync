# git-autosync

Automatically commits and pushes your project folders to GitHub.

- `new_repo.py` — tell it a name, it creates the GitHub repo and starts tracking that folder.
- `git_autosync.py` — runs in the background, watches every tracked folder, and automatically commits + pushes any change, no matter what app or device you edited the file from (as long as it's edited inside the watched folder on this machine).
- `menubar_app.py` — macOS menu bar app (**git-sync**) that runs the watcher and lets you create or add projects without Terminal.

## 1. One-time setup

You need three things installed on this computer:

1. **Git** — https://git-scm.com/downloads
2. **GitHub CLI (`gh`)** — https://cli.github.com
   Then authenticate it once, yourself:
   ```
   gh auth login
   ```
   (This logs you in through the browser — I never see or handle your password or token.)
3. **Python 3** + the `watchdog` package:
   ```
   pip install watchdog --break-system-packages
   ```
   For the menu bar app (macOS only), also install `rumps`:
   ```
   pip3 install --user rumps
   ```

Put these files in a folder, e.g. `~/git-autosync/`. The examples below assume that location.

## 2. Create a repo

```
cd ~/git-autosync
python3 new_repo.py my-project
```

This asks where to create the `my-project` folder, then initializes git, creates a **private** GitHub repo named `my-project`, pushes the first commit, and registers the folder so the watcher picks it up automatically. Add `--public` to make it public.

To do this for a folder that already exists somewhere else:
```
python3 new_repo.py my-project ~/Documents/my-project
```

To start tracking a folder/repo that already exists on GitHub (already has a remote):
```
python3 git_autosync.py add ~/Documents/some-existing-repo
```

See what's currently tracked:
```
python3 git_autosync.py list
```

## 3. Start the watcher

```
python3 git_autosync.py
```

While this is running, any change you save inside a tracked folder gets committed and pushed automatically (it waits ~8 seconds after your last save, so a burst of edits becomes one commit, not one per keystroke). Logs go to `git_autosync.log` in the same folder.

Leave this running in a terminal, or — better — set it up to run automatically in the background so it survives logging out or restarting your computer:

### macOS (menu bar app)

1. Edit `com.gitautosync.menubar.plist` so the Python, project and log paths match your machine (`which python3` shows the Python path). Keep the folder holding `gh` in `PATH`.
2. Install and start it:
   ```
   cp com.gitautosync.menubar.plist ~/Library/LaunchAgents/
   launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.gitautosync.menubar.plist
   ```

It starts at login and restarts if it crashes. The app runs the watcher itself, so don't also run `git_autosync.py`.

**New project…** first asks which you want:

- **Create a new folder:** name it, then pick where it should be created.
- **Use an existing folder:** type or paste its path, drag it onto the box, or click **Browse…**.

Keep `dialogs.py` in the same folder as `menubar_app.py`.

The menu shows each project's status:

| Status | Meaning |
| --- | --- |
| synced | everything is committed and pushed |
| pending changes | edits are waiting to be committed |
| not pushed yet | committed, but the push hasn't succeeded; it is retried every 60 seconds |
| conflict, fix manually | an unfinished merge or rebase; nothing is synced until you resolve it |

**Quit** closes it until your next login. To start it again sooner:
```
launchctl kickstart gui/$(id -u)/com.gitautosync.menubar
```

To stop it for good:
```
launchctl bootout gui/$(id -u)/com.gitautosync.menubar
rm ~/Library/LaunchAgents/com.gitautosync.menubar.plist
```

If you move the project folder, update the paths in the plist and in `repos.json`, then reinstall.

### Linux (systemd user service)
Save as `~/.config/systemd/user/git-autosync.service` (edit the path):
```ini
[Unit]
Description=git-autosync

[Service]
ExecStart=/usr/bin/python3 /home/YOURNAME/git-autosync/git_autosync.py
Restart=always

[Install]
WantedBy=default.target
```
Then:
```
systemctl --user daemon-reload
systemctl --user enable --now git-autosync
```

### Windows
Easiest: create a shortcut to
```
pythonw.exe C:\path\to\git-autosync\git_autosync.py
```
and place the shortcut in your Startup folder (`shell:startup` in Run). It'll start silently (no console window) at every login. For more robust restart-on-crash behavior, use Task Scheduler instead: create a task triggered "At log on", action = that same command, and check "Run whether user is logged on or not".

## Notes / limits

- This only catches changes made **on this computer**, inside a tracked folder — that covers any editor, IDE, terminal, or script on this machine. Edits made while the watcher was off are picked up when it starts.
- If a push is rejected, the watcher runs `pull --rebase` and pushes again. If that conflicts, it backs out, leaves your files as they were, and you resolve it by hand (the log says so).
- Everything in a tracked folder that `.gitignore` doesn't exclude gets committed and pushed, so keep passwords and keys out, or ignore them.
- Nothing here ever touches a password, token, or your GitHub credentials — `gh auth login` is the one step you do yourself, once.
- Nothing here deletes anything from GitHub; it only adds commits.
