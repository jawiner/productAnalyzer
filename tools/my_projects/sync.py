"""
My projects: keeps Mapflow's project cards in step with the project folders on this PC.

USER 2026-12-14: the CRM should have the projects I work on, added automatically from here,
with "a clean sight on everything"; every folder gets a card, quiet ones fold away.

Every 2 hours and at sign-in (Task Scheduler, see setup_schedule.ps1) it lists:
  .            the WAT framework itself
  saas/*       apps        websites/*  websites        internal/*  internal tools
  the other project folders at the WAT root, and git repos right in the home folder that
  this PC's git user committed to (cloned tools like open-seo stay out)
and sends, for each: its folder, name (projects.json "names", else the folder's name),
other names it goes by ("aliases": the product "Lifemaxing" for saas/lifemaxer), kind,
when it was last worked on (this PC's own commits on any branch, files changed and not yet
committed, or for a folder without git its newest file), commits in the last 7 days, the
repo's web address (any login stripped) and its live link from projects.json. Two folders
with the same name (a second clone) make one project.

Mapflow matches each folder to a card (by folder, then name or alias) or makes a new one;
it never deletes a card. Only names, dates, counts and links leave the PC: never code or
file contents.

Usage:
  python sync.py              gather and send (what the scheduled task runs)
  python sync.py --dry-run    gather only: prints the list, writes .tmp/my_projects/last_payload.json
  python sync.py --force      send even if nothing changed since the last send
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from mapflow import MapflowError, MyProjects

HERE = Path(__file__).resolve().parent
WAT = HERE.parent.parent
HOME = Path.home()
STATE_DIR = WAT / ".tmp" / "my_projects"
STATE = STATE_DIR / "state.json"
LOG = STATE_DIR / "sync.log"
CONFIG = HERE / "projects.json"
LOCAL_CONFIG = HERE / "projects.local.json"   # git-ignored: client folders
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

WEEK_DAYS = 7
RESEND_AFTER_H = 12     # an unchanged list is still sent this often
MAX_FILES = 40000       # newest-file walk of a folder without git stops here
MAX_DIRTY = 500         # changed files looked at per repo
KINDS = ("app", "website", "internal", "other")


# ---- Small helpers ---------------------------------------------------------------------------

def log(message: str) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {message}"
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    if sys.stdout and not sys.stdout.closed:
        try:
            print(line)
        except Exception:
            pass


def git(repo: Path, *args: str, timeout: int = 60) -> str:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, creationflags=NO_WINDOW,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout if result.returncode == 0 else ""


def load_config(base: Path = CONFIG, local: Path = LOCAL_CONFIG) -> dict:
    config = json.loads(base.read_text(encoding="utf-8"))
    if local.exists():
        extra = json.loads(local.read_text(encoding="utf-8"))
        for key, value in extra.items():
            if key.startswith("_"):
                continue
            if isinstance(value, dict) and isinstance(config.get(key), dict):
                config[key] = {**config[key], **value}
            elif isinstance(value, list) and isinstance(config.get(key), list):
                config[key] = config[key] + value
            else:
                config[key] = value
    return config


def title_case(name: str) -> str:
    words = re.split(r"[-_\s]+", name.strip())
    return " ".join(w[:1].upper() + w[1:] for w in words if w)


def folder_key(path: Path, wat: Path = WAT, home: Path = HOME) -> str:
    """'.' for the WAT root, 'saas/wakey' under it, '~/pizzamashta' in the home folder."""
    p = path.resolve()
    for base, prefix in ((wat.resolve(), ""), (home.resolve(), "~/")):
        try:
            r = p.relative_to(base).as_posix()
        except ValueError:
            continue
        return "." if r == "." and not prefix else prefix + r
    return p.as_posix()


def iso(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).isoformat(timespec="seconds")


def is_junction(path: Path) -> bool:
    check = getattr(os.path, "isjunction", None)
    return bool(check and check(path)) or path.is_symlink()


def web_url(remote: str) -> str | None:
    """A git remote as a web address, with any login taken out; None if it isn't one."""
    r = remote.strip()
    for pattern in (r"^git@([^:/\s]+):(.+?)(?:\.git)?/?$",
                    r"^ssh://(?:[^@/\s]+@)?([^/:\s]+)(?::\d+)?/(.+?)(?:\.git)?/?$",
                    r"^https?://(?:[^@/\s]+@)?([^/\s]+)/(.+?)(?:\.git)?/?$"):
        m = re.match(pattern, r)
        if m and re.fullmatch(r"[\w.-]+", m.group(1)) and re.fullmatch(r"[\w./-]+", m.group(2)):
            return f"https://{m.group(1)}/{m.group(2)}"
    return None


# ---- Which folders ---------------------------------------------------------------------------

def find_folders(config: dict, wat: Path = WAT, home: Path = HOME) -> list[tuple[Path, str | None, bool]]:
    """(folder, kind from its category, must have own commits). WAT folders always count;
    a repo in the home folder only if this PC's git user committed to it."""
    skip = set(config.get("skip", []))
    key = lambda p: folder_key(p, wat, home)  # noqa: E731
    found: list[tuple[Path, str | None, bool]] = [(wat, "internal", False)]

    def children(base: Path):
        try:
            return sorted(e for e in base.iterdir() if e.is_dir() and not e.name.startswith((".", "_"))
                          and not is_junction(e))
        except OSError:
            return []

    categories = config.get("categories", {})
    for category, kind in categories.items():
        for folder in children(wat / category):
            if key(folder) not in skip:
                found.append((folder, kind, False))
    core = set(config.get("wat_core_dirs", [])) | set(categories)
    for folder in children(wat):
        if folder.name not in core and key(folder) not in skip:
            found.append((folder, None, False))
    for folder in children(home):
        if folder.resolve() == wat.resolve() or key(folder) in skip:
            continue
        if (folder / ".git").exists():
            found.append((folder, None, True))
    return found


# ---- What happened in a folder ---------------------------------------------------------------

def my_emails(repos: list[Path]) -> set[str]:
    emails = set()
    out = git(WAT, "config", "--global", "user.email").strip()
    if out:
        emails.add(out.lower())
    for repo in repos:
        out = git(repo, "config", "user.email").strip()
        if out:
            emails.add(out.lower())
    return emails


def changed_files_newest(repo: Path, pathspec: str | None = None) -> float | None:
    """Newest change time of files changed and not committed (new folders not counted:
    at the WAT root those are other projects)."""
    args = ["status", "--porcelain=v1", "-z", "--untracked-files=normal"]
    if pathspec:
        args += ["--", pathspec]
    tokens = git(repo, *args).split("\0")
    newest = None
    i = 0
    seen = 0
    while i < len(tokens) and seen < MAX_DIRTY:
        entry = tokens[i]
        i += 1
        if len(entry) < 4:
            continue
        code, path = entry[:2], entry[3:]
        if code[0] in "RC":
            i += 1  # the old name follows a rename or copy
        if path.endswith("/"):
            continue
        seen += 1
        try:
            mtime = (repo / path).stat().st_mtime
        except OSError:
            continue
        newest = mtime if newest is None else max(newest, mtime)
    return newest


def repo_activity(repo: Path, emails: set[str], pathspec: str | None = None) -> dict:
    authors = [f"--author={re.escape(e)}" for e in sorted(emails)]
    tail = ["--", pathspec] if pathspec else []
    last = None
    commits: set[tuple[str, str]] = set()
    if authors:
        when = git(repo, "log", "--all", "-1", "--format=%aI", *authors, *tail).strip()
        if when:
            last = dt.datetime.fromisoformat(when).timestamp()
            out = git(repo, "log", "--all", "--no-merges", f"--since={WEEK_DAYS} days ago",
                      "--format=%aI%x1f%s", *authors, *tail)
            for line in out.splitlines():
                if "\x1f" in line:
                    a, s = line.split("\x1f", 1)
                    commits.add((a.strip(), s.strip()))
    own = last is not None
    dirty = changed_files_newest(repo, pathspec)
    if dirty and (last is None or dirty > last):
        last = dirty
    repo_url = None
    if not pathspec:
        repo_url = web_url(git(repo, "remote", "get-url", "origin"))
    return {"last": last, "commits": commits, "own": own, "repo_url": repo_url}


def newest_file(folder: Path, skip_dirs: set[str]) -> float | None:
    newest = None
    count = 0
    stack = [folder]
    while stack and count < MAX_FILES:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for e in entries:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if e.name in skip_dirs or e.name.startswith(".") or is_junction(Path(e.path)):
                                continue
                            stack.append(Path(e.path))
                        elif e.is_file(follow_symlinks=False):
                            count += 1
                            mtime = e.stat(follow_symlinks=False).st_mtime
                            newest = mtime if newest is None else max(newest, mtime)
                    except OSError:
                        continue
        except OSError:
            continue
    return newest


def folder_activity(folder: Path, emails: set[str], skip_dirs: set[str]) -> dict:
    if (folder / ".git").exists():
        return repo_activity(folder, emails)
    # A folder of repos (saas/lifemaxer holds the app and its copies).
    subs = []
    try:
        subs = [c for c in sorted(folder.iterdir()) if c.is_dir() and (c / ".git").exists()]
    except OSError:
        pass
    if subs:
        parts = [repo_activity(s, emails) for s in subs]
        lasts = [p["last"] for p in parts if p["last"]]
        return {"last": max(lasts) if lasts else None,
                "commits": set().union(*(p["commits"] for p in parts)),
                "own": any(p["own"] for p in parts),
                "repo_url": next((p["repo_url"] for p in parts if p["repo_url"]), None)}
    # Tracked by the repo around it (the WAT root keeps internal/work-showcase).
    top = git(folder, "rev-parse", "--show-toplevel").strip()
    if top:
        top_path = Path(top)
        try:
            rel = folder.resolve().relative_to(top_path.resolve()).as_posix()
        except ValueError:
            rel = ""
        if rel and git(top_path, "ls-files", "--", rel).strip():
            return repo_activity(top_path, emails, pathspec=rel)
    return {"last": newest_file(folder, skip_dirs), "commits": set(), "own": False, "repo_url": None}


# ---- The list --------------------------------------------------------------------------------

def build_payload(config: dict, entries: list[tuple[Path, str | None, bool]], activity, wat: Path = WAT,
                  home: Path = HOME) -> list[dict]:
    """One item per project. activity(folder) -> {last, commits, own, repo_url}."""
    names, aliases = config.get("names", {}), config.get("aliases", {})
    kinds, live = config.get("kinds", {}), config.get("live", {})
    by_name: dict[str, dict] = {}
    order: list[str] = []
    for folder, category_kind, needs_own in entries:
        key = folder_key(folder, wat, home)
        act = activity(folder)
        if needs_own and not act["own"]:
            continue  # a cloned tool, not a project of ours
        name = (names.get(key) or names.get(folder.name) or title_case(folder.name))[:60]
        kind = kinds.get(key) or category_kind or "other"
        row = by_name.get(name.lower())
        if row is None:
            row = {"folder": key, "name": name, "aliases": [], "kind": kind if kind in KINDS else "other",
                   "_last": None, "_commits": set(), "repo_url": None, "live_url": live.get(key)}
            by_name[name.lower()] = row
            order.append(name.lower())
        for alias in aliases.get(key, []):
            if alias.lower() != name.lower() and alias not in row["aliases"]:
                row["aliases"].append(alias)
        if act["last"] and (row["_last"] is None or act["last"] > row["_last"]):
            row["_last"] = act["last"]
        row["_commits"] |= act["commits"]
        row["repo_url"] = row["repo_url"] or act.get("repo_url")
        row["live_url"] = row["live_url"] or live.get(key)
    items = []
    for k in order:
        row = by_name[k]
        item = {"folder": row["folder"], "name": row["name"], "kind": row["kind"],
                "commits_week": len(row["_commits"])}
        if row["aliases"]:
            item["aliases"] = row["aliases"][:10]
        if row["_last"]:
            item["last_worked_at"] = iso(row["_last"])
        for link in ("repo_url", "live_url"):
            if row[link] and str(row[link]).startswith("https://"):
                item[link] = row[link]
        items.append(item)
    return items


def read_state() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__.strip().split("\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="gather only, send nothing")
    parser.add_argument("--force", action="store_true", help="send even if nothing changed")
    args = parser.parse_args()

    started = time.time()
    config = load_config()
    entries = find_folders(config)
    repos = [f for f, _, _ in entries if (f / ".git").exists()]
    emails = my_emails(repos)
    skip_dirs = set(config.get("skip_dirs", []))
    items = build_payload(config, entries, lambda f: folder_activity(f, emails, skip_dirs))
    summary = f"{len(items)} projects from {len(entries)} folders in {time.time() - started:.1f}s"

    if args.dry_run:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        (STATE_DIR / "last_payload.json").write_text(json.dumps(items, indent=1, ensure_ascii=False), encoding="utf-8")
        for it in items:
            when = (it.get("last_worked_at") or "-")[:10]
            extra = " ".join(x for x in ("repo" if it.get("repo_url") else "", "live" if it.get("live_url") else "") if x)
            also = f" (also {', '.join(it['aliases'])})" if it.get("aliases") else ""
            print(f"{when}  {it['commits_week']:3}  {it['kind']:<8} {it['name']}{also}  [{it['folder']}] {extra}")
        log(f"dry run: {summary}; payload in .tmp/my_projects/last_payload.json")
        return 0

    digest = hashlib.sha256(json.dumps(items, sort_keys=True).encode("utf-8")).hexdigest()
    state = read_state()
    fresh = state.get("digest") == digest and time.time() - state.get("sent_at", 0) < RESEND_AFTER_H * 3600
    if fresh and not args.force:
        log(f"nothing new: {summary}")
        return 0
    try:
        result = MyProjects().sync(items)
    except MapflowError as e:
        log(f"send failed: {e}")
        return 1
    state.update({"digest": digest, "sent_at": time.time()})
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state), encoding="utf-8")
    skipped = result.get("skipped") or []
    log(f"sent: {summary}; added {result.get('added', 0)}, updated {result.get('updated', 0)}, "
        f"unchanged {result.get('unchanged', 0)}, skipped {len(skipped)}"
        + "".join(f"\n  skipped {s.get('folder')}: {s.get('why')}" for s in skipped if isinstance(s, dict)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
