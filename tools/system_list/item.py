"""
Keep the System list current from a terminal or a Claude session. The list lives in Mapflow's
My projects (https://mapflow-crm.vercel.app/my-projects): each row is a task under a project.

    python tools/system_list/item.py add "WAKEY" "Fix the snooze on iPhone" --priority P1 --who You
            [--kind Fix] [--due 2026-12-24] [--remind 2026-12-01] [--why "..."] [--source "..."]
            [--later]                        # saved for later: no date, not on the reminders
    python tools/system_list/item.py add "WAKEY" "A sunrise light mode" --idea     # an idea, not a task
    python tools/system_list/item.py add "WAKEY" "Vercel project: wakey-alarm" --note
    python tools/system_list/item.py seed .tmp/system_list/seed.json   # many at once (a JSON list)
    python tools/system_list/item.py done "snooze" [--system "WAKEY"]
    python tools/system_list/item.py update "snooze" [--system "WAKEY"] [--status Waiting]
            [--remind 2026-12-01] [--due ...] [--priority P0] [--who Claude] [--rename "new item text"]
    python tools/system_list/item.py list [--system "WAKEY"] [--all]

The first word is the project: its name ("Castly"), its folder ("saas/wakey") or one of the old
Notion systems ("Castly marketing" goes under Castly). A name that isn't a project yet makes one.
add and seed skip a row that is already there (same project and same words).
done and update change a row only when the words match exactly one open row.
"""

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from todo_table import (PRIORITIES, STATUSES, WHO, MapflowError, MapflowList, changes_for, in_project,
                        normalise)


def add_items(store, raws: list[dict], *, kind: str = "task", say=print) -> tuple[int, int]:
    rows = [normalise(r) for r in raws]
    rows = [r for r in rows if r["item"]]
    for r in rows:
        if not r["source"]:
            r["source"] = "System list"
    results = store.add(rows, kind=kind)
    added = sum(1 for r in results if r.get("status") == "added")
    skipped = sum(1 for r in results if r.get("status") == "exists")
    errors = [r for r in results if r.get("status") == "error"]
    where = sorted({r.get("project") for r in results if r.get("project")})
    word = {"idea": "idea(s)", "note": "note(s)"}.get(kind, "row(s)")
    say(f"Added {added} {word}" + (f" to {', '.join(where)}" if where and added else "")
        + (f", skipped {skipped} already there" if skipped else "") + ".")
    for e in errors:
        say(f"  Not added: {e.get('error')}")
    return added, skipped


def find_open(items, words: str, system: str | None):
    words = words.lower()
    return [it for it in items if it.open and words in it.item.lower()
            and (not system or in_project(it, system))]


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Add, finish or list rows on the System list (Mapflow's My projects).")
    sub = parser.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("add")
    a.add_argument("system", help="the project: its name, its folder or an old system name")
    a.add_argument("item")
    for flag in ("kind", "priority", "who", "status", "due", "remind", "why", "source"):
        a.add_argument(f"--{flag}")
    what = a.add_mutually_exclusive_group()
    what.add_argument("--later", action="store_true", help="save it for later (no date, no reminders)")
    what.add_argument("--idea", action="store_true", help="an idea for the project, not a task")
    what.add_argument("--note", action="store_true", help="a note for the project (logins kept where, who to call...)")

    s = sub.add_parser("seed")
    s.add_argument("file")

    for name in ("done", "update"):
        u = sub.add_parser(name)
        u.add_argument("words")
        u.add_argument("--system", help="the project, to tell rows with the same words apart")
        if name == "update":
            u.add_argument("--status", choices=STATUSES)
            u.add_argument("--priority", choices=PRIORITIES)
            u.add_argument("--who", choices=WHO)
            u.add_argument("--remind", type=date.fromisoformat)
            u.add_argument("--due", type=date.fromisoformat)
            u.add_argument("--rename", help="Replace the row's item text")

    lst = sub.add_parser("list")
    lst.add_argument("--system")
    lst.add_argument("--all", action="store_true", help="Include Done and Parked rows")
    args = parser.parse_args()

    store = MapflowList()

    if args.cmd == "add":
        raw = {k: getattr(args, k) for k in ("system", "item", "kind", "priority", "who", "status", "due",
                                              "remind", "why", "source")}
        if args.later:
            raw["status"] = "Parked"
        kind = "idea" if args.idea else "note" if args.note else "task"
        add_items(store, [raw], kind=kind)
        return 0
    if args.cmd == "seed":
        raws = json.loads(Path(args.file).read_text(encoding="utf-8"))
        add_items(store, raws)
        return 0

    items = store.items(all=args.cmd == "list" and args.all)
    if args.cmd == "list":
        rows = [it for it in items if (args.all or it.open) and (not args.system or in_project(it, args.system))]
        for it in sorted(rows, key=lambda it: (it.system, it.rank, it.item)):
            due = f"  due {it.due}" if it.due else ""
            print(f"{it.priority or '--'}  {it.status:<8} {it.system}: {it.item}{due}")
        print(f"{len(rows)} row(s).")
        return 0

    matches = find_open(items, args.words, args.system)
    if len(matches) != 1:
        print(f"{len(matches)} open rows match, so nothing was changed." if matches else
              "No open row matches those words.")
        for it in matches[:15]:
            print(f"  {it.system}: {it.item}")
        return 1
    it = matches[0]
    if args.cmd == "done":
        changes = changes_for(status="Done")
    else:
        changes = changes_for(status=args.status, priority=args.priority, who=args.who, due=args.due,
                              remind=args.remind, rename=args.rename)
    if not changes:
        print("Nothing to change: give --status, --priority, --who, --remind, --due or --rename.")
        return 1
    store.update(it.page_id, changes)
    print(f"Updated: {it.system}: {args.rename.strip() if getattr(args, 'rename', None) else it.item}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except MapflowError as exc:
        sys.exit(str(exc))
