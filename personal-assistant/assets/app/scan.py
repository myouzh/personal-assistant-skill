import hashlib
import json
import stat
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path

from skill_inventory import sync_inventory
from conversations import collect
from core import ZONE, add_event, day, reference, rollover_tasks, rows, today
from reviews import refresh_reviews
import scan_status

SKIP = {
    "node_modules",
    "dist",
    "build",
    "target",
    "out",
    "coverage",
    "vendor",
    "__pycache__",
    "site-packages",
    "pods",
    "deriveddata",
    "venv",
    "env",
    "uploads",
    "upload",
    "storage",
    "备份",
    "backup",
    "backups",
    "launch-readiness-deliveries",
    "个人助理",
}
EXT = set(
    ".py .js .jsx .ts .tsx .mjs .cjs .vue .svelte .html .css .scss .go .rs .rb .java .kt .swift .c .cpp .h .hpp .cs .sh .ps1 .bat .md .txt .sql .yaml .yml .toml .json .xml .wxml .wxss .dart .php .ipynb .docx .xlsx .pptx .pdf".split()
)
REPORT_DIRS = {"daily-report", "daily-reports", "日报", "工作日报", "handoff", "交接"}
SHA = re.compile(r"(?<![0-9a-zA-Z])([0-9a-fA-F]{7,64})(?![0-9a-zA-Z])")


def skip(name):
    return name.startswith(".") or name.lower() in SKIP or name.lower().startswith("uploads-")


def linked_path(path):
    # Windows junctions on Python versions without Path.is_junction().
    return linked_entry(path.lstat())


def linked_entry(info):
    flags = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(flags & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def folder_stats(path, exclude=None):
    root_info = path.lstat()
    if not stat.S_ISDIR(root_info.st_mode) or linked_entry(root_info):
        return None
    size = 0
    modified = root_info.st_mtime
    directories = [path]
    while directories:
        directory = directories.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    if directory == path and entry.name == exclude:
                        continue
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue
                    if linked_entry(info):
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        directories.append(entry.path)
                    elif stat.S_ISREG(info.st_mode):
                        size += info.st_size
                    else:
                        continue
                    modified = max(modified, info.st_mtime)
        except FileNotFoundError:
            if directory == path:
                raise
    return size, datetime.fromtimestamp(modified, ZONE).isoformat(timespec="seconds")


def eligible(path):
    return (
        not any(skip(p) for p in path.parts)
        and path.suffix.lower() in EXT
        and not re.search(
            r"(^|[._-])(credentials?|secrets?|private[-_]key)([._-]|$)", path.name, re.I
        )
        and path.name not in {"package-lock.json", "pnpm-lock.yaml", "yarn.lock"}
    )


def run_git(root, *args):
    p = subprocess.run(
        [
            "git",
            "--no-optional-locks",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.hooksPath=",
            "-C",
            str(root),
            *args,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=90,
        env={
            **os.environ,
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_OPTIONAL_LOCKS": "0",
            "GIT_NO_LAZY_FETCH": "1",
        },
    )
    if p.returncode:
        raise OSError("Git 读取失败：" + str(root) + " " + p.stderr.decode(errors="replace")[:250])
    return p.stdout


def scan_repo(db, pid, base, repo, when, since, report):
    rel = repo.relative_to(base).as_posix()
    refs = run_git(repo, "rev-parse", "--all").decode().split()
    # A detached HEAD can contain work reachable from no branch.
    head = run_git(repo, "rev-parse", "--revs-only", "HEAD").decode().strip()
    tips = sorted(set(refs + ([head] if re.fullmatch(r"[0-9a-f]{40,64}", head) else [])))
    prev = db.execute("SELECT head FROM repos WHERE project=? AND path=?", (pid, rel)).fetchone()
    value = " ".join(tips)
    changed = set()
    if tips and (not prev or prev[0] != value):
        args = [
            "log",
            "--no-ext-diff",
            "--no-renames",
            "--format=%x1e%H%x00%ct%x00%s%x00",
            "--name-only",
            "-z",
            *tips,
        ]
        try:
            raw = run_git(
                repo, *args, *(["--not", *prev[0].split()] if prev and prev[0] else []), "--"
            )
        except OSError:
            raw = run_git(repo, *args, "--")
        for entry in raw.split(b"\x1e")[1:]:
            parts = entry.split(b"\0", 3)
            if len(parts) < 4:
                continue
            sha, timestamp, subject, names = parts
            sha = sha.decode("ascii")
            stamp = datetime.fromtimestamp(int(timestamp), ZONE).date().isoformat()
            if stamp < since:
                report["older"] = True
                continue
            eid = add_event(
                db,
                f"git:{pid}:{sha}",
                stamp,
                pid,
                None,
                subject.decode(errors="replace"),
                "提交",
                f"{rel} · git {sha[:12]}",
            )
            db.execute("INSERT OR IGNORE INTO commits VALUES(?,?,?,?)", (pid, rel, sha, eid))
            if stamp == when:
                for name in names.lstrip(b"\0\n").split(b"\0"):
                    if name:
                        changed.add((Path(rel) / os.fsdecode(name)).as_posix())
    db.execute("INSERT OR REPLACE INTO repos VALUES(?,?,?)", (pid, rel, value))
    return changed


def report_date(path):
    m = re.search(r"(20\d\d)[-_]?(\d\d)[-_]?(\d\d)", path.stem)
    if m:
        try:
            return day("-".join(m.groups()))
        except ValueError:
            pass
    return datetime.fromtimestamp(path.stat().st_mtime, ZONE).date().isoformat()


def scan_report(db, pid, base, path, stamp, force):
    rel = path.relative_to(base).as_posix()
    prev = db.execute("SELECT stamp FROM reports WHERE project=? AND path=?", (pid, rel)).fetchone()
    if prev and prev[0] == stamp and not force:
        return
    with path.open("rb") as f:
        body = f.read(131072).decode("utf-8-sig", errors="replace")
    src = "文档 · " + rel
    db.execute(
        "DELETE FROM sources WHERE source=? AND event IN (SELECT id FROM events WHERE project=?)",
        (src, pid),
    )
    key = f"doc:{pid}:{rel}"
    db.execute("DELETE FROM events WHERE key=?", (key,))
    linked = set()
    for token in set(SHA.findall(body)):
        try:
            linked.add(reference(db, pid, token))
        except ValueError:
            pass
    if linked:
        db.executemany("INSERT OR IGNORE INTO sources VALUES(?,?)", [(eid, src) for eid in linked])
    else:
        title = next((s.strip("# ").strip() for s in body.splitlines() if s.strip()), path.stem)
        add_event(db, key, report_date(path), pid, None, title[:300], "工作记录", src)
    db.execute("INSERT OR REPLACE INTO reports VALUES(?,?,?)", (pid, rel, stamp))


def scan_project(db, p, base, when, since, git):
    pid = p["id"]
    if not base.is_dir() or linked_path(base):
        return
    previous = {
        r[0]: r[1] for r in db.execute("SELECT path,stamp FROM files WHERE project=?", (pid,))
    }
    baseline = not db.execute("SELECT 1 FROM config WHERE key=?", (f"baseline:{pid}",)).fetchone()
    seen, changed, docs, repos = {}, set(), [], []

    def fail(err):
        raise err

    for directory, dirs, names in os.walk(base, onerror=fail):
        folder = Path(directory)
        if (".git" in dirs or ".git" in names) and not linked_path(folder / ".git"):
            repos.append(folder)
        dirs[:] = [d for d in dirs if not skip(d) and not linked_path(folder / d)]
        for name in names:
            path = folder / name
            relative = path.relative_to(base)
            if not eligible(relative) or path.is_symlink():
                continue
            try:
                stat = path.stat()
            except FileNotFoundError:
                continue
            rel = relative.as_posix()
            stamp = f"{stat.st_mtime_ns}:{stat.st_size}"
            seen[rel] = stamp
            is_report = path.suffix.lower() == ".md" and (
                any(part.lower() in REPORT_DIRS for part in relative.parts[:-1])
                or path.stem.lower() in {"handoff", "交接", "交接记录"}
            )
            if is_report:
                docs.append((path, stamp))
            elif not baseline and previous.get(rel) != stamp:
                changed.add(rel)
    removed = previous.keys() - seen.keys()
    if not baseline:
        changed.update(removed)
    committed = set()
    old_count = db.execute("SELECT count(*) FROM commits WHERE project=?", (pid,)).fetchone()[0]
    if git is not None:
        git["inputs"] += len(repos)
        for repo in repos:
            committed.update(scan_repo(db, pid, base, repo, when, since, git))
    new_count = db.execute("SELECT count(*) FROM commits WHERE project=?", (pid,)).fetchone()[0]
    for path, stamp in docs:
        scan_report(db, pid, base, path, stamp, new_count != old_count)
    db.executemany("DELETE FROM files WHERE project=? AND path=?", [(pid, r) for r in removed])
    db.executemany(
        "INSERT OR REPLACE INTO files VALUES(?,?,?)",
        [(pid, r, s) for r, s in seen.items() if previous.get(r) != s],
    )
    db.executemany(
        "INSERT OR IGNORE INTO file_changes VALUES(?,?,?)", [(pid, when, r) for r in changed]
    )
    # A file can still have local edits after a commit. Keep those changes visible.
    # Compare raw blobs without running filters or hooks from the observed repository.
    pending = {
        r[0]
        for r in db.execute("SELECT path FROM file_changes WHERE project=? AND day=?", (pid, when))
    }
    committed.intersection_update(pending)
    remaining = committed.copy()
    for repo in sorted(repos, key=lambda r: len(r.parts), reverse=True):
        subset = {r for r in remaining if (base / r).is_relative_to(repo)}
        remaining.difference_update(subset)
        if not subset:
            continue
        objects = {}
        for entry in run_git(repo, "ls-tree", "-rz", "HEAD").split(b"\0"):
            if entry:
                metadata, name = entry.split(b"\t", 1)
                objects[os.fsdecode(name)] = metadata.split()[-1].decode()
        for r in subset:
            path = base / r
            if not matches_blob(path, objects.get(path.relative_to(repo).as_posix())):
                committed.discard(r)
    db.executemany(
        "DELETE FROM file_changes WHERE project=? AND day=? AND path=?",
        [(pid, when, r) for r in committed],
    )
    key = f"files:{pid}:{when}"
    paths = [
        r[0]
        for r in db.execute(
            "SELECT path FROM file_changes WHERE project=? AND day=? ORDER BY path", (pid, when)
        )
    ]
    if paths:
        eid = add_event(db, key, when, pid, None, "普通文件变化", "文件", "文件变化")
        db.execute("DELETE FROM sources WHERE event=?", (eid,))
        db.executemany("INSERT INTO sources VALUES(?,?)", [(eid, r) for r in paths])
    else:
        db.execute("DELETE FROM events WHERE key=?", (key,))
    db.execute("INSERT OR REPLACE INTO config VALUES(?,?)", (f"baseline:{pid}", "1"))


def matches_blob(path, oid):
    if not path.exists():
        return oid is None
    if not oid or path.is_symlink() or not path.is_file():
        return False
    data = path.read_bytes()
    algorithm = "sha256" if len(oid) == 64 else "sha1"

    def matches(raw):
        header = f"blob {len(raw)}\0".encode()
        digest = hashlib.new(algorithm, header)
        digest.update(raw)
        return digest.hexdigest() == oid

    return matches(data) or (b"\r\n" in data and matches(data.replace(b"\r\n", b"\n")))


def scan(db, root, initial=False):
    when = today()
    errors = []
    options = scan_status.settings(db)
    since = scan_status.cutoff(when, options["days"])
    diagnostics = {s: dict(inputs=0, older=False, errors=[]) for s in options["sources"]}
    git = diagnostics.get("Git")
    root_project = db.execute("SELECT value FROM config WHERE key='root_project'").fetchone()
    if root_project:
        db.execute("INSERT OR IGNORE INTO projects(path,state) VALUES(?,'tracked')", (root_project[0],))
    else:
        for path in sorted(root.iterdir(), key=lambda x: x.name.casefold()):
            if not skip(path.name) and path.is_dir() and not linked_path(path):
                db.execute(
                    "INSERT OR IGNORE INTO projects(path,state) VALUES(?,?)",
                    (path.name, "tracked" if initial else "pending"),
                )
    for p in rows(db, "SELECT * FROM projects"):
        base = root if root_project else root / p["path"]
        try:
            stats = folder_stats(base, exclude="个人助理" if root_project else None)
        except FileNotFoundError:
            stats = None
        except OSError as err:
            stats = None
            errors.append(str(err))
        if stats is None:
            db.execute("DELETE FROM project_folders WHERE project=?", (p["id"],))
        else:
            db.execute(
                """INSERT INTO project_folders VALUES(?,?,?) ON CONFLICT(project) DO UPDATE
                   SET size_bytes=excluded.size_bytes, modified_at=excluded.modified_at
                   WHERE size_bytes<>excluded.size_bytes OR modified_at<>excluded.modified_at""",
                (p["id"], *stats),
            )
        if p["state"] != "tracked":
            continue
        db.execute("SAVEPOINT project_scan")
        try:
            scan_project(db, p, base, when, since, git)
        except (OSError, subprocess.SubprocessError) as err:
            db.execute("ROLLBACK TO project_scan")
            errors.append(str(err))
            if git is not None:
                git["errors"].append(str(err))
        finally:
            db.execute("RELEASE project_scan")
    sync_inventory(db, root)
    errors.extend(collect(db, root, diagnostics, since))
    now = datetime.now(ZONE)
    rollover_tasks(db, now.date().isoformat())
    refresh_reviews(db, now)
    scan_status.update(db, options, diagnostics, now)
    db.execute(
        "INSERT OR REPLACE INTO config VALUES('scanned',?)",
        (now.isoformat(timespec="seconds"),),
    )
    db.execute(
        "INSERT OR REPLACE INTO config VALUES('scan_errors',?)",
        (json.dumps(errors, ensure_ascii=False),),
    )
    return errors
