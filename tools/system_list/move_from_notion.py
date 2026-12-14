"""
One-time move of the System list from Notion into Mapflow's My projects (USER 2026-12-14,
chose "Move into Mapflow": each row becomes a task under its project, reminders keep coming,
Notion stays as a backup copy).

Every row is sent, Done ones too (they land in the project's Done list), with the key
"notion:<page id>", so running it again adds nothing twice. Parked rows are saved for later.
The old system's name and the row's kind go in the task's source ("System list · Castly
marketing · Decide"). Run tools/my_projects/sync.py first, so the projects that have a folder
on the PC (Castly, LifeMaxer, Mapflow ...) are there to receive their rows.

    python tools/system_list/move_from_notion.py --dry-run   # what would go where; changes nothing
    python tools/system_list/move_from_notion.py             # move, then mark the Notion page as a backup
"""

import argparse
import sys
from collections import Counter, defaultdict
from datetime import date

from todo_table import (APP_URL, SYSTEM_TO_PROJECT, MapflowList, Notion, block, is_folder_target, load_config, plain,
                        parse_item, resolve_project, task_from_item)

MOVED_NOTE = ("Moved to Mapflow on {day}: the list now lives in My projects ({url}), one task per row "
              "under its project. This table is a backup copy and isn't updated any more.")


def rows_from_notion(notion, db_id: str) -> list[dict]:
    rows = []
    for page in notion.query_database(db_id):
        it = parse_item(page)
        if not it.item:
            continue
        edited = (page.get("last_edited_time") or "")[:10]
        why = it.why
        if it.status == "Parked" and it.due:
            why = (why + " " if why else "") + f"(Was due {it.due.isoformat()}.)"
        rows.append({
            "item": " ".join(it.item.split()), "system": it.system or "Other", "kind": it.kind,
            "priority": it.priority or "P2", "who": it.who, "status": it.status or "To do",
            "due": it.due, "remind": it.remind, "why": why, "pinged": it.pinged,
            "completed": date.fromisoformat(edited) if it.status == "Done" and edited else None,
            "source": " · ".join(x for x in ("System list", it.system, it.kind) if x)[:200],
            "import_key": f"notion:{page['id']}",
        })
    return rows


def plan(rows: list[dict], projects: list[dict]) -> tuple[list[dict], list[str]]:
    """The add items, and the folders a row was meant for that aren't a project yet."""
    folders = {p.get("folder") for p in projects if p.get("folder")}
    missing = set()
    for r in rows:
        target = SYSTEM_TO_PROJECT.get(r["system"].lower())
        if target and is_folder_target(target) and target not in folders:
            missing.add(target)
    items = [task_from_item(r, resolve_project(r["system"], projects)) for r in rows]
    return items, sorted(missing)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Move the System list from Notion into Mapflow.")
    parser.add_argument("--dry-run", action="store_true", help="show what would go where; change nothing")
    args = parser.parse_args()

    cfg = load_config()
    notion = Notion()
    rows = rows_from_notion(notion, cfg["database_id"])
    store = MapflowList()
    projects = store.projects()
    items, missing = plan(rows, projects)
    names = {p.get("folder"): p.get("name") for p in projects if p.get("folder")}

    per_project: dict[str, Counter] = defaultdict(Counter)
    for it in items:
        label = names.get(it["project"], it["project"])
        per_project[label]["done" if it["status"] == "done" else "later" if it["type"] == "later" else "open"] += 1
    print(f"{len(rows)} Notion rows -> {len(per_project)} projects:")
    for label, c in sorted(per_project.items(), key=lambda kv: -sum(kv[1].values())):
        print(f"  {label:<24} {c['open']:3} open  {c['later']:3} later  {c['done']:3} done")
    if missing:
        print("These folders aren't projects in Mapflow yet (run tools/my_projects/sync.py first): "
              + ", ".join(missing))
        return 1
    if args.dry_run:
        print("Dry run: nothing was moved.")
        return 0

    results = send(store, items)
    status = Counter(r.get("status") for r in results)
    print(f"Moved: {status.get('added', 0)} added, {status.get('exists', 0)} already there, "
          f"{status.get('error', 0)} not added.")
    for r, it in zip(results, items):
        if r.get("status") == "error":
            print(f"  not added ({r.get('error')}): {it['title'][:80]}")
    # The backup note only once every row is in Mapflow.
    if len(results) != len(items) or status.get("added", 0) + status.get("exists", 0) != len(items):
        return 1

    page = cfg.get("page_id")
    if page:
        mark_backup(notion, page)
    return 0


def send(store, items: list[dict]) -> list[dict]:
    """The items are already in the function's shape: straight to the client."""
    return store.client.add(items) if items else []


def mark_backup(notion, page: str) -> bool:
    """Puts the "moved to Mapflow" note at the top of the Notion page, once."""
    children = notion.children(page) or []
    if any("Moved to Mapflow" in plain(((c.get(c.get("type"), {}) or {}).get("rich_text")) or [])
           for c in children):
        print("The Notion page already says it's a backup copy.")
        return False
    note = MOVED_NOTE.format(day=date.today().isoformat(), url=APP_URL)
    first = children[0].get("id") if children else None
    notion.append(page, [block("callout", note, icon={"type": "emoji", "emoji": "📦"}, color="yellow_background")],
                  after=first)
    print("The Notion page now says it's a backup copy.")
    return True


if __name__ == "__main__":
    sys.exit(main())
