#!/usr/bin/env python3
"""Tests of the watcher and its password/key protection, on throwaway folders. Mac, Linux and Windows."""
import os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
ROOT = Path(tempfile.mkdtemp(prefix="git-sync-watcher-")).resolve()
SRC = Path(__file__).resolve().parents[1]
APP = ROOT / "my app"; APP.mkdir()
for f in ("git_autosync.py", "new_repo.py"):
    shutil.copy(SRC / f, APP / f)
(ROOT / "gitconfig").write_text("[user]\n name=T\n email=t@example.com\n[init]\n defaultBranch=main\n")
os.environ.update(GIT_CONFIG_GLOBAL=str(ROOT / "gitconfig"), GIT_CONFIG_NOSYSTEM="1")
sys.path.insert(0, str(APP))
import git_autosync as ga, new_repo

results = []
def check(name, ok, extra=""):
    results.append(bool(ok)); print("PASS" if ok else "FAIL", name, extra if not ok else "", flush=True)
def sh(*a, cwd=None):
    return subprocess.run(a, cwd=cwd, capture_output=True, text=True, encoding="utf-8").stdout.strip()
def put(d, *names, text="x"):
    for n in names:
        (d / n).parent.mkdir(parents=True, exist_ok=True); (d / n).write_text(text, encoding="utf-8")
def project(name):
    d = ROOT / name; r = ROOT / "remotes" / f"{name}.git"
    sh("git", "init", "-q", "--bare", str(r)); sh("git", "clone", "-q", str(r), str(d))
    put(d, "a.txt"); sh("git", "add", "-A", cwd=d); sh("git", "commit", "-qm", "init", cwd=d)
    sh("git", "push", "-q", "-u", "origin", "HEAD", cwd=d)
    return d, r
def remote_files(r): return set(filter(None, sh("git", "-C", str(r), "ls-tree", "-r", "-z", "--name-only", "main").split("\0")))
def everything(r):
    """Every file name in every commit, not just the latest."""
    return sh("git", "-C", str(r), "log", "--all", "--root", "--format=", "--name-only")
def uncommitted(d): return sh("git", "status", "--porcelain", cwd=d)

print("== password and key files")
d, r = project("keys"); ga.kept_private.clear()
secret = [".env", ".ENV.local", "server.pem", "api.key", "credentials.json", "my app/secrets.yml", "id_rsa", "odd [1] #.pem",
          "secrets/one.txt", "secrets/deep/two.txt"]
fine = ["code.py", ".env.example", "id_rsa.pub", "monkey.txt", "environment.md", "café.txt"]
put(d, *secret, *fine); ga.sync_repo(d); f = remote_files(r)
check("password and key files are not uploaded", not f & set(secret), f)
check("...not even in an older commit", not any(s in everything(r) for s in ("credentials.json", "server.pem", "two.txt")), everything(r))
check("normal files, blank examples and public keys are uploaded", set(fine) <= f, f)
check("...private ones stay on the computer", all((d / s).read_text() == "x" for s in secret))
check("...are listed in .gitignore, a whole folder as one line", "/secrets/\n" in (d / ".gitignore").read_text() and "two.txt" not in (d / ".gitignore").read_text(), (d / ".gitignore").read_text())
check("...and nothing is left pending", not uncommitted(d) and d not in ga.failing_syncs(after=0), uncommitted(d))
check("the menu app is told once", len(ga.kept_private) == 1 and ".env" in ga.kept_private[0][1], ga.kept_private)
before = (d / ".gitignore").read_text(); put(d, "b.txt"); ga.sync_repo(d)
check("the next sync changes nothing in .gitignore", (d / ".gitignore").read_text() == before and len(ga.kept_private) == 1 and "b.txt" in remote_files(r))
with open(d / ".gitignore", "a") as fh: fh.write("!credentials.json\n")
ga.sync_repo(d)
check("a file allowed by name is uploaded, the others still aren't", "credentials.json" in remote_files(r) and not remote_files(r) & {".env", "server.pem"}, remote_files(r))

d, r = project("rules"); (d / ".gitignore").write_bytes(b"*.log\r\n!*.json")  # no newline at the end
put(d, "credentials.json", "x.log"); ga.sync_repo(d)
check("a broad exception like !*.json doesn't let keys through", "credentials.json" not in everything(r), everything(r))
check("...and the existing rules are kept as they were", (d / ".gitignore").read_bytes().startswith(b"*.log\r\n!*.json\n") and "x.log" not in remote_files(r), (d / ".gitignore").read_bytes())
put(d, "sub/.gitignore", text="!.env\n"); put(d, "sub/.env", "later.txt"); ga.sync_repo(d)
check("if a key file can't be kept out, nothing is uploaded", "sub/.env" not in everything(r) and "later.txt" not in remote_files(r))
check("...and it is reported", "look private" in ga.failing_syncs(after=0).get(d, ""), ga.failing_syncs(after=0))
ga.sync_repo(d)
check("...and retrying doesn't keep growing .gitignore", (d / ".gitignore").read_text().count("/sub/.env") == 1)
ga._failing.clear()

d, r = project("tracked"); put(d, "credentials/login.ts", ".env"); sh("git", "add", "-A", cwd=d); sh("git", "commit", "-qm", "c", cwd=d); sh("git", "push", "-q", cwd=d)
put(d, "credentials/new.ts", "c.txt"); ga.sync_repo(d)
check("files already on GitHub are not removed by this", {"credentials/login.ts", ".env", "c.txt"} <= remote_files(r) and "credentials/new.ts" not in remote_files(r), remote_files(r))
put(d, *[f".env-tools/{'long-folder-name' * 6}/{i}.txt" for i in range(3000)]); start = time.monotonic(); ga.sync_repo(d)
check("a private folder with thousands of files works, quickly", time.monotonic() - start < 20 and not uncommitted(d) and ".env-tools" not in everything(r), uncommitted(d)[:200])

print("== new_repo.py")
# Stand in for GitHub's own program, which would create a real repository.
real_run = new_repo.subprocess.run
def fake_run(cmd, **kw):
    if cmd[0] != "gh": return real_run(cmd, **kw)
    if cmd[1] == "repo":
        rem = ROOT / "remotes" / f"{cmd[3]}.git"; sh("git", "init", "-q", "--bare", str(rem))
        sh("git", "remote", "add", "origin", str(rem), cwd=kw["cwd"]); sh("git", "push", "-q", "-u", "origin", "HEAD", cwd=kw["cwd"])
    return subprocess.CompletedProcess(cmd, 0, "", "")
def create(name):
    new_repo.subprocess.run = fake_run; sys.argv = ["new_repo.py", name, str(ROOT / name), "--public"]
    try: new_repo.main(); return ""
    except SystemExit as e: return str(e.code)
    finally: new_repo.subprocess.run = real_run
def created(name): return ROOT / "remotes" / f"{name}.git"
put(ROOT / "n1", ".env", "main.py", "credentials.json", ".env.example"); err = create("n1")
check("folder with no ignore list: keys stay out", remote_files(created("n1")) == {".gitignore", "main.py", ".env.example"}, (err, remote_files(created("n1"))))
put(ROOT / "n2", ".env", "main.py"); put(ROOT / "n2", ".gitignore", text="*.log\n"); err = create("n2")
check("folder with its own ignore list: keys stay out", remote_files(created("n2")) == {".gitignore", "main.py"} and ".env" not in everything(created("n2")), (err, remote_files(created("n2"))))
n3 = ROOT / "n3"; put(n3, ".env", "main.py"); sh("git", "init", "-q", cwd=n3); sh("git", "add", "-A", cwd=n3); sh("git", "commit", "-qm", "1", cwd=n3)
(n3 / ".env").unlink(); sh("git", "commit", "-qam", "2", cwd=n3); err = create("n3")
check("keys deleted earlier but still in the history: refuses, uploads nothing", "history" in err and ".env" in err and not created("n3").exists(), err)
check("...and the folder is left as it was", not uncommitted(n3) and not (n3 / ".gitignore").exists(), uncommitted(n3))

print("== projects git can't read")
outer = ROOT / "outer"; sh("git", "init", "-q", str(outer)); put(outer, "private.txt")
inn, innr = project("outer/inner"); head = (inn / ".git/HEAD").read_text(); (inn / ".git/HEAD").write_text(""); put(inn, "new.txt"); ga.sync_repo(inn)
check("nothing is saved into the folder above", not (outer / ".git/index").exists() and "can't read" in ga.failing_syncs(after=0).get(inn, ""), ga.failing_syncs(after=0))
(inn / ".git/HEAD").write_text(head); ga.sync_repo(inn)
check("...and it uploads once readable again", "new.txt" in remote_files(innr))

print("== real watcher process")
w, wr = project("watch"); put(w, "before.txt")
cli = lambda *a: subprocess.run([sys.executable, str(APP / "git_autosync.py"), *a], capture_output=True, text=True)
def appears(name):
    end = time.monotonic() + 40
    while time.monotonic() < end and name not in remote_files(wr): time.sleep(1)
    return name in remote_files(wr)
p = subprocess.Popen([sys.executable, str(APP / "git_autosync.py")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    cli("add", str(w)); check("add and list work", str(w) in cli("list").stdout)
    check("edits made before it was added are pushed", appears("before.txt"))
    put(w, "live.txt", ".env"); check("a saved file is pushed by itself", appears("live.txt"))
    check("...without the key file next to it", ".env" not in everything(wr))
    cli("remove", str(w)); time.sleep(4); put(w, "after.txt"); time.sleep(14)
    check("after remove, changes are not pushed", "after.txt" not in remote_files(wr) and str(w) not in cli("list").stdout)
finally:
    p.terminate(); p.wait(timeout=20)

shutil.rmtree(ROOT, ignore_errors=True)
print(f"\n{sum(results)}/{len(results)} passed")
sys.exit(0 if all(results) else 1)
