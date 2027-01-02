#!/usr/bin/env python3
"""End-to-end tests on throwaway folders: local bare repos stand in for GitHub. macOS only."""
import json, os, shutil, subprocess, sys, tempfile, time, signal
from pathlib import Path
ROOT = Path(tempfile.mkdtemp(prefix="git-sync-tests-")).resolve()
SRC = Path(__file__).resolve().parents[1]
APP = ROOT / "app"; APP.mkdir(parents=True)
for f in ("git_autosync.py", "menubar_app.py", "new_repo.py", "dialogs.py", "icon.png", "menubar-icon.png"):
    shutil.copy(SRC / f, APP / f)
(ROOT / "gitconfig").write_text("[user]\n name=T\n email=t@example.com\n[init]\n defaultBranch=main\n")
BIN = ROOT / "bin"; BIN.mkdir()
(BIN / "gh").write_text(f'''#!/bin/sh
[ "$1" = auth ] && exit 0
# gh repo create NAME VIS --source DIR --remote origin --push
echo "$4" >> "{ROOT}/visibility"
git init -q --bare "{ROOT}/remotes/$3.git" && git -C "$6" remote add origin "{ROOT}/remotes/$3.git" && git -C "$6" push -q -u origin HEAD
''')
(BIN / "gh").chmod(0o755)
os.environ.update(GIT_CONFIG_GLOBAL=str(ROOT / "gitconfig"), GIT_CONFIG_NOSYSTEM="1", PATH=f"{BIN}:{os.environ['PATH']}")
sys.path.insert(0, str(APP))
import git_autosync as ga, menubar_app as mb, dialogs
import threading
RealThread = threading.Thread  # some tests swap it out to run jobs immediately

results = []
def check(name, ok, extra=""):
    results.append(ok); print(("PASS" if ok else "FAIL"), name, extra if not ok else "")
def sh(*a, cwd=None):
    return subprocess.run(a, cwd=cwd, capture_output=True, text=True).stdout.strip()
def project(name):
    d = ROOT / name; r = ROOT / "remotes" / f"{name}.git"
    sh("git", "init", "-q", "--bare", str(r)); sh("git", "clone", "-q", str(r), str(d))
    (d / "a.txt").write_text("1\n"); sh("git", "add", "-A", cwd=d); sh("git", "commit", "-qm", "init", cwd=d)
    sh("git", "push", "-q", "-u", "origin", "HEAD", cwd=d)
    return d, r
def remote_files(r): return set(sh("git", "-C", str(r), "ls-tree", "-r", "--name-only", "main").split())
def show(r, f): return sh("git", "-C", str(r), "show", f"main:{f}")

print("== ignore list and .gitignore")
d, r = project("ig")
(d / ".gitignore").write_text(".env\n*.log\nsecret/\n")
(d / ".env").write_text("KEY=1"); (d / "x.log").write_text("l"); (d / "secret").mkdir(); (d / "secret/k").write_text("k")
(d / "sub").mkdir(); (d / "sub/.gitignore").write_text("tmp\n"); (d / "sub/code.py").write_text("x"); (d / "b.txt").write_text("b")
ga.sync_repo(d); f = remote_files(r)
check("normal files are committed and pushed", {"a.txt", "b.txt", "sub/code.py"} <= f, f)
check("files on the ignore list are not committed", not f & {".env", "x.log", "secret/k"}, f)
check(".gitignore (root and nested) is committed", {".gitignore", "sub/.gitignore"} <= f, f)
(d / "old.log").write_text("v1"); sh("git", "add", "-f", "old.log", cwd=d); sh("git", "commit", "-qm", "f", cwd=d); sh("git", "push", "-q", cwd=d)
(d / "old.log").write_text("v2"); (d / "a.txt").write_text("2"); ga.sync_repo(d)
check("ignored file already on GitHub is removed from GitHub", "old.log" not in remote_files(r) and show(r, "a.txt") == "2")
check("...and stays on the laptop with its contents", (d / "old.log").read_text() == "v2")
(d / "mv.txt").write_text("m"); ga.sync_repo(d); assert "mv.txt" in remote_files(r)
with open(d / ".gitignore", "a") as fh: fh.write("mv.txt\nsub/code.py\n")
ga.sync_repo(d)
check("file newly added to the list comes off GitHub, stays on laptop",
      not remote_files(r) & {"mv.txt", "sub/code.py"} and (d / "mv.txt").exists() and (d / "sub/code.py").exists(), remote_files(r))
check("nothing left pending in the menu", mb.git_status_label(str(d)).startswith("synced"), mb.git_status_label(str(d)))
d2, r2 = project("neg")
ex_file = d2 / ".git/info/exclude"; ex_file.write_text("# mine\nnotes.txt\n.gitignore\n")
(d2 / "notes.txt").write_text("n"); (d2 / ".env").write_text("k"); (d2 / ".gitignore").write_text(".env\n"); ga.sync_repo(d2)
check("a .gitignore hidden by an older git-sync is uploaded", ".gitignore" in remote_files(r2), remote_files(r2))
check("...other private exclude rules are kept", ex_file.read_text() == "# mine\nnotes.txt\n" and not remote_files(r2) & {"notes.txt", ".env"}, ex_file.read_text())
check("...and nothing shows as pending", mb.git_status_label(str(d2)).startswith("synced"), mb.git_status_label(str(d2)))
(d2 / ".gitignore").write_text(".env\n*.key\n"); ga.sync_repo(d2)
check("changes to .gitignore are uploaded", show(r2, ".gitignore") == ".env\n*.key", show(r2, ".gitignore"))
ex2 = ROOT / "ex2"; sh("git", "init", "-q", str(ex2)); (ex2 / ".env").write_text("k"); (ex2 / "m.py").write_text("x"); sh("git", "add", "-A", cwd=ex2); sh("git", "commit", "-qm", "c", cwd=ex2); (ex2 / ".gitignore").write_text(".env\n")
out = subprocess.run([sys.executable, str(APP / "new_repo.py"), "ex2", str(ex2)], capture_output=True, text=True)
check("new project refuses a history that holds a password file", "history" in out.stderr and not (ROOT / "remotes/ex2.git").exists() and (ex2 / ".env").exists(), out.stderr)
ex3 = ROOT / "ex3"; sh("git", "init", "-q", str(ex3)); (ex3 / "x.log").write_text("k"); (ex3 / "m.py").write_text("x"); sh("git", "add", "-A", cwd=ex3); sh("git", "commit", "-qm", "c", cwd=ex3); (ex3 / ".gitignore").write_text("*.log\n")
subprocess.run([sys.executable, str(APP / "new_repo.py"), "ex3", str(ex3)], capture_output=True)
check("new project from folder with an already-committed ignored file", remote_files(ROOT / "remotes/ex3.git") == {"m.py", ".gitignore"} and (ex3 / "x.log").exists())

print("== syncing")
d, r = project("s")
ga.sync_repo(d); check("nothing changed -> no commit", sh("git", "-C", str(r), "rev-list", "--count", "main") == "1")
url = sh("git", "remote", "get-url", "origin", cwd=d)
sh("git", "remote", "set-url", "origin", str(ROOT / "nowhere"), cwd=d); (d / "c.txt").write_text("c"); ga.sync_repo(d)
check("offline: commit kept locally", ga.unpushed(d))
sh("git", "remote", "set-url", "origin", url, cwd=d); ga.sync_repo(d)
check("offline commit is pushed on retry", "c.txt" in remote_files(r))
o = ROOT / "other"; sh("git", "clone", "-q", str(r), str(o))
(o / "theirs.txt").write_text("t"); sh("git", "add", "-A", cwd=o); sh("git", "commit", "-qm", "t", cwd=o); sh("git", "push", "-q", cwd=o)
(d / "mine.txt").write_text("m"); ga.sync_repo(d)
check("change made elsewhere: pulls, then pushes", {"theirs.txt", "mine.txt"} <= remote_files(r))
sh("git", "pull", "-q", cwd=o); (o / "a.txt").write_text("THEIRS\n"); sh("git", "commit", "-qam", "t", cwd=o); sh("git", "push", "-q", cwd=o)
(d / "a.txt").write_text("MINE\n"); ga.sync_repo(d)
check("conflict: no conflict markers pushed, local edit kept", show(r, "a.txt") == "THEIRS" and (d / "a.txt").read_text() == "MINE\n")
msgs = sh("git", "log", "--format=%an|%B", cwd=d)
check("auto commits carry no Claude credit", "claude" not in msgs.lower())

print("== a project whose git files can't be read, inside another repo")
outer = ROOT / "outer"; sh("git", "init", "-q", str(outer)); (outer / "private.txt").write_text("p")
inn, innr = project("outer/inner"); head = (inn / ".git/HEAD").read_text()
(inn / ".git/HEAD").write_text(""); (inn / "new.txt").write_text("n"); ga.sync_repo(inn)
check("nothing is saved into the repo above", not (outer / ".git/index").exists() and not [f for f in (outer / ".git/objects").rglob("*") if f.is_file()])
check("...and it is reported as failing", "can't read" in ga.failing_syncs(after=0).get(inn, ""), ga.failing_syncs(after=0))
check("...and the menu doesn't say synced", mb.git_status_label(str(inn)) == "unknown", mb.git_status_label(str(inn)))
out = subprocess.run([sys.executable, str(APP / "new_repo.py"), "inner", str(inn)], capture_output=True, text=True)
check("New project refuses it too", out.returncode != 0 and "Can't read" in out.stderr and not (outer / ".git/index").exists(), out.stderr)
(inn / ".git/HEAD").write_text(head); ga.sync_repo(inn)
check("...and it uploads once readable again", "new.txt" in remote_files(innr) and inn not in ga.failing_syncs(after=0))

print("== add this folder: connection check")
plain = ROOT / "plain"; plain.mkdir(); check("non-git folder refused", bool(ga.add_problem(plain)))
loc = ROOT / "loc"; sh("git", "init", "-q", str(loc)); check("repo with no GitHub remote refused", "not connected" in (ga.add_problem(loc) or ""))
sh("git", "remote", "add", "origin", "x", cwd=loc); check("never-pushed repo refused", "never been pushed" in (ga.add_problem(loc) or ""))
check("connected repo accepted", ga.add_problem(d) is None)

print("== real watcher process")
w, wr = project("watch")
(ROOT / "app/repos.json").write_text(json.dumps({"repos": []}))
(w / "before.txt").write_text("edited while not running")
p = subprocess.Popen([sys.executable, str(APP / "git_autosync.py")], stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
try:
    time.sleep(2); ga.cmd_add(str(w)); time.sleep(16)
    check("added while running: picked up, earlier edits pushed", "before.txt" in remote_files(wr))
    (w / "live.txt").write_text("x"); time.sleep(14)
    check("a saved file is committed and pushed by itself", "live.txt" in remote_files(wr))
    ga.cmd_remove(str(w)); time.sleep(4); (w / "after.txt").write_text("x"); time.sleep(14)
    check("after stop syncing: new changes are not pushed", "after.txt" not in remote_files(wr))
    ga.cmd_add(str(w)); time.sleep(16)
    check("add again: catches up", "after.txt" in remote_files(wr))
finally:
    p.send_signal(signal.SIGINT); p.wait(timeout=20)

print("== deleted folders and repositories")
g1, g1r = project("gone1"); g2, g2r = project("stays")
lk, lkr = project("locked"); (lk / "n.txt").write_text("n"); (lk / ".git/index.lock").touch()
ga.save_config({"repos": [{"name": "gone1", "path": str(g1)}, {"name": "stays", "path": str(g2)}, {"name": "locked", "path": str(lk)}]})
errlog = open(ROOT / "watcher.err", "w")
p = subprocess.Popen([sys.executable, "-c", "import git_autosync as g; g.RETRY_SECONDS = 12; g.cmd_watch()"], cwd=APP, stdout=subprocess.DEVNULL, stderr=errlog)
try:
    time.sleep(14); (lk / ".git/index.lock").unlink(); shutil.rmtree(g1); time.sleep(5)
    (g2 / "after-delete.txt").write_text("x"); time.sleep(14)
    check("deleting a tracked folder doesn't stop the others syncing", "after-delete.txt" in remote_files(g2r))
    g3, g3r = project("moved"); ga.cmd_add(str(g3)); time.sleep(5); g3.rename(ROOT / "moved-away"); time.sleep(5)
    (g2 / "after-move.txt").write_text("x"); time.sleep(14)
    check("moving a tracked folder doesn't stop the others syncing", "after-move.txt" in remote_files(g2r))
    check("a locked project is retried and uploads once the lock is gone", "n.txt" in remote_files(lkr))
finally:
    p.send_signal(signal.SIGINT); p.wait(timeout=20)
check("watcher printed no errors", "Traceback" not in (ROOT / "watcher.err").read_text(), (ROOT / "watcher.err").read_text()[-600:])
check("existing project is not reported gone", ga.gone_reason(g2) is None)
url = sh("git", "remote", "get-url", "origin", cwd=g2)
sh("git", "remote", "set-url", "origin", "https://nohost.invalid/a/b.git", cwd=g2)
check("being offline is not mistaken for a deleted repository", ga.gone_reason(g2) is None)
sh("git", "remote", "set-url", "origin", url, cwd=g2)
g4, g4r = project("repogone"); shutil.rmtree(g4r)
check("deleted repository is detected", ga.gone_reason(g4) == "repository")
ga.cmd_watch = lambda: None
ga.save_config({"repos": [{"name": "gone1", "path": str(g1)}, {"name": "stays", "path": str(g2)}, {"name": "repogone", "path": str(g4)}]})
class Idle:
    def __init__(self, target, daemon=None): pass
    def start(self): pass
real = mb.threading.Thread; mb.threading.Thread = Idle
app = mb.AutoCommitApp(); mb.threading.Thread = real
asked = []; answers = ["Not now", "Stop syncing"]
dialogs.choose = lambda t, m, b: (asked.append((t, b)), answers.pop(0))[1]
app.find_deleted(True)
for _ in range(4): app.rebuild_if_stale(None)
names = [x["name"] for x in ga.load_config()["repos"]]
check("asks once for each deleted folder and repository", [a[0] for a in asked] == ["A synced folder was deleted", "A GitHub repository was deleted"], asked)
check("'Not now' keeps it, 'Stop syncing' removes it", names == ["gone1", "stays"], names)
check("confirmation is recorded in the log", "(confirmed)" in ga.LOG_PATH.read_text())
check("menu says the folder is gone", mb.git_status_label(str(g1)) == "folder deleted or moved")

print("== menu bar, New project, Quit (dialog answers scripted)")
notes = []; mb.notify = lambda *a: notes.append(a)
class Now:
    def __init__(self, target, daemon=None): self.t = target
    def start(self): self.t()
ga.cmd_watch = lambda: None
ga.save_config({"repos": [{"name": "s", "path": str(d)}, {"name": "watch", "path": str(w)}]})
mb.AutoCommitApp.watch_for_deletions = lambda self: None
app = mb.AutoCommitApp(); mb.threading.Thread = Now
keys = [k for k in app.menu.keys()]
check("menu has New project, Add this folder, sync log, Quit", {"New project…", "Add this folder…", "Open sync log", "Quit"} <= set(keys), keys)
check("Quit submenu lists each folder", list(app.menu["Quit"].keys()) == ["s", "watch"], list(app.menu["Quit"].keys()))
asked = []
def script(choices=(), texts=(), folders=()):
    c, t, f = list(choices), list(texts), list(folders)
    def choose(title, msg, buttons): asked.append((title, buttons)); return c.pop(0) if c else "OK"
    dialogs.choose = choose
    dialogs.ask_text = lambda *a: (asked.append((a[0], a[2:])), t.pop(0) if t else None)[1]
    dialogs.ask_folder = lambda *a: (asked.append((a[0], a[1:])), f.pop(0) if f else None)[1]
quit_exits = []
mb.rumps.quit_application = lambda *a: quit_exits.append(1)
script(["Cancel"]); app.stop_syncing(str(d)); check("Quit then Cancel keeps the folder", len(ga.load_config()["repos"]) == 2)
script(["Stop syncing"]); app.stop_syncing(str(d)); app.rebuild_if_stale(None)
check("Quit stops only the chosen folder", [x["name"] for x in ga.load_config()["repos"]] == ["watch"])
check("app stays in the menu bar and files are kept", not quit_exits and d.exists() and "Quit" in app.menu.keys())
asked.clear(); script(["Cancel"]); app.new_project(None)
check("New project offers new folder or existing folder", asked[0][1][:2] == ["Create a new folder", "Use an existing folder"], asked)
place = ROOT / "place"; place.mkdir()
asked.clear(); script(["Create a new folder", "Private"], ["fresh"], [str(place)]); app.new_project(None)
check("new folder: asks name, then where to create it", any("Where should 'fresh'" in a[0] for a in asked), asked)
check("new folder is created where chosen, pushed and tracked", (place / "fresh/.git").exists() and any(x["name"] == "fresh" for x in ga.load_config()["repos"]), notes)
check("new project uploads only its .gitignore", remote_files(ROOT / "remotes/fresh.git") == {".gitignore"})
check("Private is the choice that was applied", (ROOT / "visibility").read_text().split()[-1] == "--private")
asked.clear(); script(["Create a new folder"], ["nowhere"], [None]); app.new_project(None)
check("cancel at 'where' creates nothing (no default place)", not (Path.home() / "nowhere").exists() and not (Path.home() / "Documents/nowhere").exists())
ex = ROOT / "exist"; ex.mkdir(); (ex / "main.py").write_text("x"); (ex / ".env").write_text("k"); (ex / ".gitignore").write_text(".env\n")
script(["Use an existing folder", "Public"], ["exist"], [f"'{ex}'"]); app.new_project(None)
check("existing folder (quoted path) becomes a repo; ignored files stay out", (ROOT / "remotes/exist.git").exists() and remote_files(ROOT / "remotes/exist.git") == {"main.py", ".gitignore"})
for bad, label in ((str(Path.home()), "home folder"), ("/no/such/place", "missing folder")):
    n = len(ga.load_config()["repos"]); script([], [], [bad]); app.add_existing(None); check(f"Add this folder refuses {label}", len(ga.load_config()["repos"]) == n)
script([], [], [str(d)]); app.add_existing(None); check("Add this folder brings a stopped folder back", any(x["path"] == str(d) for x in ga.load_config()["repos"]))

print("== Terminal new_repo.py")
out = subprocess.run([sys.executable, str(APP / "new_repo.py"), "term"], input=f"\n{place}\n", capture_output=True, text=True)
check("asks where; blank answer is rejected", out.stdout.count("Where should") == 2 and (place / "term/.git").exists(), out.stdout + out.stderr)

print("== typing and drag-and-drop (real macOS controls, not shown on screen)")
from AppKit import NSPasteboard
from Foundation import NSURL
alert, field = dialogs.text_alert("t", "m", "")
check("name box is where typing goes", alert.window().initialFirstResponder() == field and field.isEditable())
alert, field, zone = dialogs.folder_alert("t")
check("path box is editable and takes typing", alert.window().initialFirstResponder() == field and field.isEditable())
pb = NSPasteboard.pasteboardWithUniqueName(); pb.writeObjects_([NSURL.fileURLWithPath_(str(place))])
class Drag:
    def draggingPasteboard(self): return pb
dialogs.dropped_path  # real function
check("dropping a folder fills in its path", zone.performDragOperation_(Drag()) and str(field.stringValue()).rstrip("/") == str(place), field.stringValue())
print("== pop-ups when creating fails or syncing breaks")
ga.LOG_PATH = ROOT / "log"; ga._failing.clear()
shown = []
dialogs.choose = lambda t, m, b: shown.append((t, m)) or ("Private" if "Private" in b else "OK")
ga.save_config({"repos": []}); mb.threading.Thread = Idle; app = mb.AutoCommitApp(); mb.threading.Thread = Now
app.create_repo("good", str(ROOT / "good")); app.rebuild_if_stale(None)
check("creating a project shows a success pop-up", shown[-1][0] == "Project created", shown[-1])
(BIN / "gh").write_text('#!/bin/sh\n[ "$1" = auth ] && exit 0\necho "Name already exists" >&2; exit 1\n')
app.create_repo("dup", str(ROOT / "dup")); app.rebuild_if_stale(None)
check("a failed create shows the reason and logs it", "already exists" in shown[-1][1] and "CREATE FAILED" in ga.LOG_PATH.read_text(), shown[-1])
nb, nbr = project("newbranch"); sh("git", "checkout", "-qb", "feat/x", cwd=nb); (nb / "n.txt").write_text("n"); ga.sync_repo(nb)
check("a new branch is pushed by itself", sh("git", "-C", str(nbr), "show", "feat/x:n.txt") == "n" and nb not in ga.failing_syncs(after=0))
sh("git", "checkout", "-qb", "from-main", "origin/main", cwd=nb); (nb / "m.txt").write_text("m"); ga.sync_repo(nb)
check("a branch started from main goes to its own branch, not main", sh("git", "-C", str(nbr), "show", "from-main:m.txt") == "m" and "m.txt" not in remote_files(nbr))
br, brr = project("broken"); br_url = sh("git", "remote", "get-url", "origin", cwd=br); sh("git", "remote", "set-url", "origin", str(ROOT / "nowhere"), cwd=br); (br / "n.txt").write_text("n"); ga.sync_repo(br)
check("a brand new failure is not alerted straight away", not ga.failing_syncs())
check("a lasting failure is reported", br in ga.failing_syncs(after=0))
lock = nb / ".git/index.lock"; lock.touch(); (nb / "l.txt").write_text("l"); ga.sync_repo(nb)
check("a project blocked by a leftover lock is reported", "index.lock" in ga.failing_syncs(after=0).get(nb, ""), ga.failing_syncs(after=0))
lock.unlink(); ga.sync_repo(nb)
check("...and the alert clears once it syncs", nb not in ga.failing_syncs(after=0))
shown.clear(); real_failing = ga.failing_syncs; ga.failing_syncs = lambda: real_failing(after=0)
app.rebuild_if_stale(None); app.rebuild_if_stale(None)
check("one pop-up per failing folder, not repeated", [t for t, _ in shown] == ["broken is not syncing"], shown)
sh("git", "remote", "set-url", "origin", br_url, cwd=br); sh("git", "push", "-q", cwd=br)
check("alert clears after a fix made by hand", br not in real_failing(after=0))
check("healthy watcher raises no alarm", not ga.watching_stopped())
class Dead:
    def is_alive(self): return False
ga._observer, ga._heartbeat = Dead(), time.monotonic(); shown.clear(); app.rebuild_if_stale(None)
check("a stopped watcher shows a pop-up", [t for t, _ in shown] == ["git-sync has stopped watching"], shown)
ga._heartbeat = None; ga.failing_syncs = real_failing
kp, kpr = project("keptprivate"); (kp / ".env").write_text("k"); ga._failing.clear(); ga.kept_private.clear(); ga.sync_repo(kp)
shown.clear(); app.rebuild_if_stale(None); app.rebuild_if_stale(None)
check("keeping a password file back shows one pop-up naming it", len(shown) == 1 and "keptprivate" in shown[0][0] and ".env" in shown[0][1] and ".env" not in remote_files(kpr), shown)

shutil.rmtree(ROOT, ignore_errors=True)
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
