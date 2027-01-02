# git-autosync

Automatically commits and pushes your project folders to GitHub. Save a file, and a few seconds later the change is on GitHub.

- **git-sync** (`menubar_app.py`, with `dialogs.py`): a Mac menu bar app to create, add and check projects.
- `git_autosync.py`: the watcher that commits and pushes. The menu bar app runs it for you.
- `new_repo.py`: creates a GitHub repo for a folder from Terminal.

You can use it for free, but not change it: see [LICENSE](LICENSE).

---

## Install on a Mac

You need your own GitHub account ([sign up](https://github.com/signup)). Open **Terminal** and run the commands one at a time.

### 1. Install the tools

Install [Homebrew](https://brew.sh) by following the instructions on its site, including any "Next steps" it prints. Then:

```bash
brew install git gh python
```

### 2. Set up git and sign in to GitHub

Use your own name and email:

```bash
git config --global user.name "Your Name"
git config --global user.email "you@example.com"
gh auth login
```

Choose **GitHub.com** and **HTTPS**, answer **Yes** to authenticating Git, and sign in through the browser.

Then run this, so Git uses that sign-in:

```bash
gh auth setup-git
```

If macOS keeps asking to let `git-credential-osxkeychain` use your keychain, run that command again and restart git-sync with `launchctl kickstart -k gui/$(id -u)/com.gitautosync.menubar`.

### 3. Get the code

The project must end up in a folder called `git-autosync` in your home folder.

```bash
gh repo clone DagogoWilliam-Jumbo/git-autosync ~/git-autosync
```

Or on the [GitHub page](https://github.com/DagogoWilliam-Jumbo/git-autosync), click **Code → Download ZIP**, unzip it, rename the folder to `git-autosync` and move it into your home folder.

### 4. Install the Python packages

```bash
cd ~/git-autosync
python3 -m venv .venv
.venv/bin/pip install watchdog rumps
```

### 5. Start git-sync

This copies the service file, filling in your own paths, and starts the app:

```bash
cd ~/git-autosync
mkdir -p ~/Library/LaunchAgents
sed -e "s|__PYTHON__|$PWD/.venv/bin/python3|g" -e "s|__FOLDER__|$PWD|g" \
    com.gitautosync.menubar.plist > ~/Library/LaunchAgents/com.gitautosync.menubar.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.gitautosync.menubar.plist
```

**git-sync** appears in the menu bar at the top right of your screen, and starts again each time you log in. If macOS asks to let Python access a folder such as Documents, click **Allow**.

---

## Tutorial: using the menu bar

Click **git-sync** in the menu bar.

### Start a project in a new folder

1. Choose **New project…**, then **Create a new folder**.
2. Type a name. This is also the GitHub repo name.
3. Say where to create it: type a path, drag a folder onto the box, or click **Browse…**. Then click **Create here**.
4. Choose **Private** or **Public**.

Now save any file in that folder. It reaches GitHub a few seconds later.

### Use a folder you already have

1. Choose **New project…**, then **Use an existing folder**.
2. Type or paste its path, drag it onto the box, or click **Browse…**.
3. If it's already connected to GitHub, click **Start syncing**. Otherwise type a repo name and choose **Private** or **Public**.

**Add this folder…** starts auto-syncing a project that's already on GitHub. You choose the folder, and no new repo is created. If the project isn't on GitHub yet, use **New project…** instead.

### Check on your projects

| Status | Meaning |
| --- | --- |
| synced | everything is committed and pushed |
| pending changes | edits are waiting to be committed |
| not pushed yet | committed, but the push hasn't succeeded; it is retried every 60 seconds |
| conflict, fix manually | see [Fixing a conflict](#fixing-a-conflict) |

**Open sync log** shows what was synced and any errors.

### Stop syncing a folder

Choose **Quit**, then the folder, and confirm. Only that folder stops syncing, and git-sync stays in the menu bar. Nothing is deleted from your Mac or GitHub.

To start again, choose **Add this folder…**; changes made in the meantime are then committed and pushed.

To close git-sync altogether, see [Uninstall](#uninstall).

---

### Password and key files

git-sync doesn't upload new files whose names look like passwords or keys, such as `.env`, `*.pem`, `*.key`, `credentials*`, `secrets*` and `id_rsa`. They stay on your Mac, git-sync adds them to the project's `.gitignore`, and a pop-up tells you. Blank examples such as `.env.example` are uploaded.

To upload one anyway (a Keynote file also ends in `.key`), add a line with `!` and its name to the end of `.gitignore`, for example `!slides.key`.

This goes by file name only. It can't spot:

- a password typed inside an ordinary file, such as your code
- files that were already on GitHub, or that you committed yourself

If a password has ever been uploaded, change it. Old copies stay in the Git history.

### If you delete a project

If a synced folder is deleted or moved, or its repository is deleted on GitHub, git-sync asks whether to stop syncing it. Choose **Stop syncing** to take it off the list, or **Not now** to be asked again after a restart. A deleted repository can take up to 5 minutes to be noticed.

### New branches

If you switch to a new branch in a synced project, git-sync pushes it to GitHub at the next sync. In a public repository, anyone can then see it.

### If something stops working

git-sync shows a pop-up if it stops noticing changes, or if a folder has been failing to sync for 3 minutes (for example a conflict, or no access to the repository).

## Tutorial: using Terminal

Start in the project folder:

```bash
cd ~/git-autosync
```

While git-sync is running, it picks up anything you add or remove here.

### Create a project

This asks where to create the folder:

```bash
.venv/bin/python new_repo.py my-project
```

Use a folder you choose (the path is the project folder itself):

```bash
.venv/bin/python new_repo.py my-project ~/Projects/my-project
```

Add `--public` for a public repo. The default is private.

### Track a folder already connected to GitHub

```bash
.venv/bin/python git_autosync.py add ~/Projects/some-repo
```

### List or stop tracking projects

```bash
.venv/bin/python git_autosync.py list
.venv/bin/python git_autosync.py remove ~/Projects/some-repo
```

`remove` only stops syncing. It deletes nothing from your Mac or GitHub.

### See what happened

```bash
tail -20 git_autosync.log
```

### Run without the menu bar

Run this only if git-sync is not running. Press Ctrl+C to stop.

```bash
.venv/bin/python git_autosync.py
```

---

## Fixing a conflict

This happens when the same lines were changed here and somewhere else. In the project's folder:

```bash
git pull --rebase
```

Open the files it lists, keep the text you want and delete the `<<<<<<<`, `=======` and `>>>>>>>` lines. Then:

```bash
git add -A
git rebase --continue
git push
```

## Updating

Changes to git-sync don't reach your Mac on their own. If you cloned the repo, run:

```bash
git -C ~/git-autosync pull
launchctl kickstart -k gui/$(id -u)/com.gitautosync.menubar
```

The first command downloads the changes and the second restarts git-sync to use them. Your project list and logs are kept.

If you downloaded the ZIP, download it again and copy the new files over the old ones, then run the second command.

If the service file changed, redo step 5 (run `launchctl bootout gui/$(id -u)/com.gitautosync.menubar` first). If a new Python package is needed, redo step 4.

## Uninstall

```bash
launchctl bootout gui/$(id -u)/com.gitautosync.menubar
rm ~/Library/LaunchAgents/com.gitautosync.menubar.plist
```

Your project folders and GitHub repos stay as they are. If you move the `git-autosync` folder, uninstall, then redo steps 4 and 5.

---

## Running the tests

On a Mac, from the `git-autosync` folder:

```bash
.venv/bin/python tests/run_tests.py
.venv/bin/python tests/run_watcher_tests.py
```

They work on throwaway folders, never your own projects, and take a few minutes. GitHub Actions runs them on every push. The second one also works on Linux and Windows.

## Linux and Windows (watcher only, no menu bar)

Install git, `gh`, Python 3 and `watchdog`, sign in with `gh auth login`, then use the Terminal commands above with your own `python3`.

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
- Files listed in `.gitignore` never stay on GitHub. If one was uploaded before you listed it, git-sync removes it from GitHub at the next sync and leaves it on your computer. Old versions remain in the Git history.
- The `.gitignore` file itself is uploaded like any other file, so every copy of the project has the same protection. It shows file names, so don't put anything private in it.
- On any *other* computer that already has the project, pulling a removal deletes that computer's copy of the file.
- Keep projects out of iCloud. If iCloud Drive manages your Documents and Desktop, it can take files off your Mac when space runs low, and syncing then fails. If git-sync can't read a project's own git files, it saves nothing and alerts you.
- Everything else in a tracked folder gets committed and pushed, except new [password and key files](#password-and-key-files).
- Nothing here ever touches a password, token, or your GitHub credentials — `gh auth login` is the one step you do yourself, once.
- Git-sync only adds commits; it never rewrites history or deletes a repository.
