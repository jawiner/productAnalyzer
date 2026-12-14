"""
Offline test of the project sync: a made-up folder tree, no git calls to real repos, nothing sent.

    python tools/my_projects/test_offline.py
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import mapflow
import sync

passed = failed = 0


def check(label: str, condition: bool, got=None) -> None:
    global passed, failed
    if condition:
        passed += 1
    else:
        failed += 1
        print(f"FAIL  {label}" + (f"  (got {got!r})" if got is not None else ""))


# --- remote addresses: logins never leave the PC ---------------------------------------
w = sync.web_url
check("https remote", w("https://github.com/me/app.git") == "https://github.com/me/app")
check("login stripped", w("https://me:ghp_secret123@github.com/me/app.git") == "https://github.com/me/app")
check("token-only login stripped", w("https://x-access-token:abc@github.com/me/app") == "https://github.com/me/app")
check("ssh scp form", w("git@github.com:me/app.git") == "https://github.com/me/app")
check("ssh url form", w("ssh://git@gitlab.com:22/team/app.git") == "https://gitlab.com/team/app")
check("no remote", w("") is None)
check("a local path isn't a web address", w("C:/repos/app") is None)
check("odd characters refused", w("https://github.com/me/app?x=<script>") is None)

# --- endpoint next to the content engine -------------------------------------------------
check("endpoint from content engine", mapflow.endpoint({"CONTENT_ENGINE_URL": "https://x.supabase.co/functions/v1/content-engine"})
      == "https://x.supabase.co/functions/v1/my-projects")
check("endpoint override", mapflow.endpoint({"MY_PROJECTS_URL": "https://y/z", "CONTENT_ENGINE_URL": "https://x/content-engine"}) == "https://y/z")
check("no endpoint without a url", mapflow.endpoint({}) is None)
try:
    mapflow.MyProjects(url="https://x/my-projects", secret="")
    check("empty key is refused", False)
except mapflow.MapflowError as e:
    check("empty key is refused", "connect_worker" in str(e))

# --- a made-up PC -----------------------------------------------------------------------
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    home = root / "home"
    wat = home / "wat"
    for rel in ("saas/wakey", "saas/lifemaxer/app", "websites/shop-site", "internal/films", "internal/_old",
                "internal/.hidden", "tools/x", "workflows", "talentflow", "maslul",
                "pizzamashta/.git", "open-seo/.git", "talentflow/.git", "notes"):
        (home / rel if rel.startswith(("pizzamashta", "open-seo", "talentflow/", "notes")) else wat / rel).mkdir(parents=True, exist_ok=True)
    (wat / "talentflow" / ".git").mkdir(exist_ok=True)

    base = root / "projects.json"
    local = root / "projects.local.json"
    base.write_text(json.dumps({
        "categories": {"saas": "app", "websites": "website", "internal": "internal"},
        "wat_core_dirs": ["tools", "workflows"], "skip": ["maslul"],
        "names": {".": "WAT framework", "saas/wakey": "WAKEY", "saas/lifemaxer": "LifeMaxer",
                  "talentflow": "Castly", "~/talentflow": "Castly"},
        "aliases": {"saas/lifemaxer": ["Lifemaxing", "LifeMaxer"]},
        "kinds": {"talentflow": "app"},
        "live": {"saas/wakey": "https://wakey.example", "saas/lifemaxer": "http://not-https.example"},
    }), encoding="utf-8")
    local.write_text(json.dumps({"_about": "x", "kinds": {"~/pizzamashta": "website"},
                                 "live": {"websites/shop-site": "https://shop.example"}, "skip": ["notes"]}),
                     encoding="utf-8")
    cfg = sync.load_config(base, local)
    check("local config adds to dicts", cfg["kinds"] == {"talentflow": "app", "~/pizzamashta": "website"}, cfg["kinds"])
    check("local config adds to lists", cfg["skip"] == ["maslul", "notes"], cfg["skip"])
    check("_about keys ignored", "_about" not in cfg)

    check("folder key: root", sync.folder_key(wat, wat, home) == ".")
    check("folder key: under root", sync.folder_key(wat / "saas" / "wakey", wat, home) == "saas/wakey")
    check("folder key: home", sync.folder_key(home / "pizzamashta", wat, home) == "~/pizzamashta")

    entries = sync.find_folders(cfg, wat, home)
    keys = [sync.folder_key(f, wat, home) for f, _, _ in entries]
    check("root first", keys[0] == ".", keys)
    for want in ("saas/wakey", "saas/lifemaxer", "websites/shop-site", "internal/films", "talentflow",
                 "~/pizzamashta", "~/open-seo", "~/talentflow"):
        check(f"found {want}", want in keys, keys)
    for not_want in ("internal/_old", "internal/.hidden", "tools", "workflows", "maslul", "~/notes", "~/wat"):
        check(f"left out {not_want}", not_want not in keys, keys)
    kinds = {sync.folder_key(f, wat, home): k for f, k, _ in entries}
    check("category kinds", kinds["saas/wakey"] == "app" and kinds["websites/shop-site"] == "website"
          and kinds["internal/films"] == "internal")
    needs_own = {sync.folder_key(f, wat, home): n for f, _, n in entries}
    check("home repos need own commits", needs_own["~/open-seo"] and not needs_own["saas/wakey"])

    acts = {
        "saas/wakey": {"last": 1_800_000_000, "commits": {("a", "1"), ("b", "2")}, "own": True, "repo_url": "https://github.com/me/wakey"},
        "talentflow": {"last": 1_700_000_000, "commits": {("c", "x"), ("d", "y")}, "own": True, "repo_url": "https://github.com/me/castly"},
        "~/talentflow": {"last": 1_790_000_000, "commits": {("c", "x"), ("e", "z")}, "own": True, "repo_url": None},
        "~/open-seo": {"last": None, "commits": set(), "own": False, "repo_url": "https://github.com/x/open-seo"},
        "~/pizzamashta": {"last": 1_600_000_000, "commits": set(), "own": True, "repo_url": None},
    }
    empty = {"last": None, "commits": set(), "own": False, "repo_url": None}
    payload = sync.build_payload(cfg, entries, lambda f: acts.get(sync.folder_key(f, wat, home), empty), wat, home)
    by = {p["name"]: p for p in payload}
    check("cloned tool left out", "Open Seo" not in by, list(by))
    check("names from the map", "WAKEY" in by and "LifeMaxer" in by and "WAT framework" in by, list(by))
    check("folder name made readable", "Shop Site" in by and "Films" in by, list(by))
    check("two Castly folders make one project", sum(1 for p in payload if p["name"] == "Castly") == 1)
    castly = by["Castly"]
    check("…kept the WAT folder", castly["folder"] == "talentflow", castly)
    check("…newest of the two", castly["last_worked_at"].startswith("2026-09"), castly.get("last_worked_at"))
    check("…commits counted once", castly["commits_week"] == 3, castly["commits_week"])
    check("…repo from the copy that has one", castly["repo_url"] == "https://github.com/me/castly")
    check("kind override", castly["kind"] == "app")
    check("aliases without its own name", by["LifeMaxer"].get("aliases") == ["Lifemaxing"], by["LifeMaxer"].get("aliases"))
    check("only https live links", "live_url" not in by["LifeMaxer"] and by["WAKEY"]["live_url"] == "https://wakey.example")
    check("live link from the local file", by["Shop Site"].get("live_url") == "https://shop.example")
    check("no date when nothing is known", "last_worked_at" not in by["Films"])
    check("unknown kind is other", by["Pizzamashta"]["kind"] == "website" and by["WAT framework"]["kind"] == "internal")
    check("dates are ISO with a zone", by["WAKEY"]["last_worked_at"].endswith("+00:00"))
    check("names fit Mapflow (60)", all(len(p["name"]) <= 60 for p in payload))

    # Newest file of a folder without git: skips node_modules.
    site = wat / "websites" / "shop-site"
    (site / "index.html").write_text("x", encoding="utf-8")
    (site / "node_modules").mkdir()
    (site / "node_modules" / "late.js").write_text("x", encoding="utf-8")
    import os  # noqa: E402
    os.utime(site / "index.html", (1_700_000_000, 1_700_000_000))
    os.utime(site / "node_modules" / "late.js", (1_800_000_000, 1_800_000_000))
    check("newest file skips node_modules", sync.newest_file(site, {"node_modules"}) == 1_700_000_000)

    # A real little repo: own commits, a changed file, a remote with a login.
    repo = root / "repo"
    repo.mkdir()
    def g(*a):
        subprocess.run(["git", "-C", str(repo), *a], capture_output=True, check=True)
    g("init", "-q")
    g("config", "user.email", "me@example.com")
    g("config", "user.name", "Me")
    (repo / "a.txt").write_text("1", encoding="utf-8")
    g("add", "a.txt")
    g("commit", "-q", "-m", "first")
    g("remote", "add", "origin", "https://me:tok@github.com/me/repo.git")
    act = sync.repo_activity(repo, {"me@example.com"})
    check("own commit found", act["own"] and act["last"] and len(act["commits"]) == 1, act)
    check("remote without the login", act["repo_url"] == "https://github.com/me/repo", act["repo_url"])
    other = sync.repo_activity(repo, {"someone@else.com"})
    check("someone else's commits don't count", not other["own"] and not other["commits"])
    (repo / "a.txt").write_text("2", encoding="utf-8")
    os.utime(repo / "a.txt", (2_000_000_000, 2_000_000_000))
    (repo / "newdir").mkdir()
    (repo / "newdir" / "f.txt").write_text("x", encoding="utf-8")
    check("changed file counts as work", sync.repo_activity(repo, {"me@example.com"})["last"] == 2_000_000_000)

# Each script must import on its own (the scheduled task runs sync.py alone).
for script in ("sync", "mapflow"):
    proc = subprocess.run([sys.executable, "-c", f"import {script}"], cwd=Path(__file__).parent,
                          capture_output=True, text=True)
    check(f"{script}.py imports on its own", proc.returncode == 0, proc.stderr.strip()[-200:])

print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
