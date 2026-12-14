"""
The System list: one row per thing to change, add, remove, finish, pay for or decide, across
every system the owner runs. remind.py reads it every morning and sends Telegram reminders.

USER 2026-12-14 (chose "Move into Mapflow"): the list lives in Mapflow now, as tasks under
the projects of My projects (https://mapflow-crm.vercel.app/my-projects), through the
my-projects function (tools/my_projects/mapflow.py). The Notion table is kept as a backup
copy; its code stays here for move_from_notion.py and setup_board.py.

The words stay the list's own (P0-P3, You / Claude / Someone else, To do / Doing / Waiting /
Parked / Done); this module turns them into Mapflow's and back.
"""

import json
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
# Reuse the Notion client of the missions tool, the Telegram sender of the expiry watch and the
# Mapflow client of My projects. Appended (not inserted first), so this folder's own modules win.
sys.path.append(str(HERE.parent / "notion_missions"))
sys.path.append(str(HERE.parent / "expiry_watch"))
sys.path.append(str(HERE.parent / "my_projects"))
from mapflow import APP_URL, MapflowError, MyProjects  # noqa: E402,F401
from notion_api import Notion, NotionError, block, page_id_from, plain, rich_text  # noqa: E402,F401

CONFIG_PATH = HERE / "board.json"                       # gitignored: this machine's Notion ids
EXPIRY_CONFIG = HERE.parent / "expiry_watch" / "board.json"  # holds the Telegram chat id
MISSIONS_CONFIG = HERE.parent / "notion_missions" / "board.json"
STATE_DIR = ROOT / ".tmp" / "system_list"

P_ITEM = "Item"
P_SYSTEM = "System"
P_KIND = "Kind"
P_PRIORITY = "Priority"
P_WHO = "Who"
P_STATUS = "Status"
P_DUE = "Due"
P_REMIND = "Remind on"
P_WHY = "Why"
P_SOURCE = "Source"
P_PINGED = "Last reminder"

STATUSES = ["To do", "Doing", "Waiting", "Parked", "Done"]
CLOSED = {"Parked", "Done"}
KINDS = ["Fix", "Add", "Change", "Remove", "Finish & release", "Decide", "Pay / renew"]
PRIORITIES = ["P0", "P1", "P2", "P3"]
WHO = ["You", "Claude", "Someone else"]

STATUS_COLORS = {"To do": "gray", "Doing": "blue", "Waiting": "yellow", "Parked": "brown", "Done": "green"}
PRIORITY_COLORS = {"P0": "red", "P1": "orange", "P2": "yellow", "P3": "gray"}
WHO_COLORS = {"You": "purple", "Claude": "blue", "Someone else": "gray"}
KIND_COLORS = {"Fix": "red", "Add": "green", "Change": "blue", "Remove": "pink",
               "Finish & release": "purple", "Decide": "orange", "Pay / renew": "yellow"}

# --- The list's words <-> Mapflow's -------------------------------------------------------------

TO_PRIORITY = {"P0": "urgent", "P1": "high", "P2": "medium", "P3": "low"}
FROM_PRIORITY = {v: k for k, v in TO_PRIORITY.items()}
TO_WHO = {"You": "me", "Claude": "claude", "Someone else": "someone"}
FROM_WHO = {v: k for k, v in TO_WHO.items()}
TO_STATUS = {"To do": "not_started", "Doing": "in_progress", "Waiting": "waiting", "Parked": "not_started",
             "Done": "done"}

# Where each of the old Notion "systems" lives in My projects: a project's folder (as
# tools/my_projects/sync.py names it) or a project name. A system not listed here is a
# project of its own name ("Client sites", "Hosting" ...).
SYSTEM_TO_PROJECT = {
    "castly": "talentflow", "castly marketing": "talentflow", "castly mobile app": "talentflow",
    "lifemaxer": "saas/lifemaxer", "lifemaxer marketing": "saas/lifemaxer", "lifemaxing": "saas/lifemaxer",
    "mapflow": "saas/mapflow-crm", "mapflow crm": "saas/mapflow-crm", "evening planning agent": "saas/mapflow-crm",
    "ai receptionist": "saas/ai-receptionist",
    "mashtech": "mashtatech", "mashtech site": "mashtatech", "mashtech marketing": "mashtatech",
    "social media": "Content engine", "content engine": "Content engine", "social agent": "Content engine",
    "video playbook": "Content engine",
    "wat tools": ".", "wat workspace": ".", "wat framework": ".",
    "pizzamashta": "~/pizzamashta",
    "booking platform": "saas/booking-platform",
    "intake studio": "internal/intake-studio",
    "wakey": "saas/wakey",
    "cat projector store": "websites/cat-projector-store",
    "plumb / zakai": "saas/plumb", "plumb": "saas/plumb", "zakai": "saas/zakai",
    "maslul": "saas/maslul", "gallerymind": "saas/gallerymind",
}
PROJECT_NAMES_IN_MAP = {"Content engine"}   # the map's targets that are names, not folders


def is_folder_target(target: str) -> bool:
    return target in SYSTEM_TO_PROJECT.values() and target not in PROJECT_NAMES_IN_MAP


def _options(names: list[str], colors: dict[str, str]) -> dict:
    return {"options": [{"name": n, "color": colors.get(n, "default")} for n in names]}


def database_schema() -> dict:
    return {
        P_ITEM: {"title": {}},
        P_SYSTEM: {"select": {"options": []}},  # options appear as rows use them
        P_PRIORITY: {"select": _options(PRIORITIES, PRIORITY_COLORS)},
        P_STATUS: {"select": _options(STATUSES, STATUS_COLORS)},
        P_WHO: {"select": _options(WHO, WHO_COLORS)},
        P_KIND: {"select": _options(KINDS, KIND_COLORS)},
        P_DUE: {"date": {}},
        P_REMIND: {"date": {}},
        P_WHY: {"rich_text": {}},
        P_SOURCE: {"rich_text": {}},
        P_PINGED: {"date": {}},
    }


def load_config() -> dict:
    """The Notion backup's ids (board.json). Only the move and setup_board need them now."""
    if not CONFIG_PATH.exists():
        raise NotionError("The Notion System list isn't set up on this PC (tools/system_list/board.json).")
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def telegram_config() -> dict:
    """The expiry watch's config: the same bot writes to the same chat."""
    try:
        return json.loads(EXPIRY_CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


@dataclass
class Item:
    page_id: str | None       # the Mapflow task's id (a Notion page id for rows read from the backup)
    item: str
    system: str = ""          # the project's name
    kind: str = ""
    priority: str = ""
    who: str = ""
    status: str = ""
    due: date | None = None
    remind: date | None = None
    why: str = ""
    source: str = ""
    pinged: date | None = None
    folder: str = ""          # the project's PC folder, if it has one

    @property
    def open(self) -> bool:
        return self.status not in CLOSED

    @property
    def rank(self) -> int:
        return PRIORITIES.index(self.priority) if self.priority in PRIORITIES else len(PRIORITIES)


def _day(value) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10]) if value else None
    except ValueError:
        return None


def item_from_task(task: dict, project: dict | None) -> Item:
    """A Mapflow task as a row of the list."""
    if task.get("status") == "done":
        status = "Done"
    elif task.get("later"):
        status = "Parked"
    else:
        status = {"in_progress": "Doing", "waiting": "Waiting", "blocked": "Waiting"}.get(task.get("status"), "To do")
    project = project or {}
    return Item(
        page_id=task.get("id"),
        item=" ".join(str(task.get("title") or "").split()),
        system=project.get("name") or "",
        priority=FROM_PRIORITY.get(task.get("priority"), "P2"),
        who=FROM_WHO.get(task.get("who"), ""),
        status=status,
        due=_day(task.get("due_date")),
        remind=_day(task.get("remind_on")),
        why=task.get("description") or "",
        source=task.get("source") or "",
        pinged=_day(task.get("reminded_on")),
        folder=project.get("folder") or "",
    )


def task_from_item(item: dict, project: str, *, kind: str = "task") -> dict:
    """A normalise()d row as an item for the my-projects function's add. kind: task, idea or note."""
    if kind in ("idea", "note"):
        return {"project": project, "type": kind, "title": item["item"], "source": item.get("source") or None}
    status = item.get("status") or "To do"
    out = {
        "project": project,
        "type": "later" if status == "Parked" else "task",
        "title": item["item"],
        "priority": TO_PRIORITY.get(item.get("priority"), "medium"),
        "status": TO_STATUS.get(status, "not_started"),
        "who": TO_WHO.get(item.get("who") or ""),
        "description": item.get("why") or None,
        "source": item.get("source") or None,
    }
    for key, field in (("due", "due_date"), ("remind", "remind_on"), ("pinged", "reminded_on"),
                       ("completed", "completed_date")):
        if item.get(key):
            out[field] = item[key].isoformat()
    if item.get("import_key"):
        out["import_key"] = item["import_key"]
    return {k: v for k, v in out.items() if v is not None}


def same(a: str, b: str) -> bool:
    return " ".join((a or "").lower().split()) == " ".join((b or "").lower().split())


def resolve_project(system: str, projects: list[dict]) -> str:
    """What to send as "project" for a system or project name: the folder or name of a card
    that exists, else the name itself (Mapflow then makes a card of that name)."""
    wanted = " ".join((system or "").split()) or "Other"
    target = SYSTEM_TO_PROJECT.get(wanted.lower(), wanted)
    for p in projects:
        if p.get("folder") and p["folder"] in (target, wanted):
            return p["folder"]
    for candidate in (target, wanted):
        for p in projects:
            if same(p.get("name"), candidate):
                return p["name"]
    # A folder that isn't a card yet: a card of the typed name, never one called "talentflow".
    return wanted if is_folder_target(target) else target


def in_project(it: Item, wanted: str) -> bool:
    """Does the row belong to the project or old system name the owner typed?"""
    target = SYSTEM_TO_PROJECT.get(" ".join(wanted.lower().split()), wanted)
    return same(it.system, wanted) or same(it.system, target) or (bool(it.folder) and it.folder in (target, wanted))


class MapflowList:
    """The System list in Mapflow. `client` has MyProjects' methods (a fake one in the test)."""

    link = APP_URL

    def __init__(self, client=None):
        self.client = client if client is not None else MyProjects()
        self._projects: list[dict] | None = None

    def projects(self, refresh: bool = False) -> list[dict]:
        if self._projects is None or refresh:
            self._projects = self.client.list(all=False).get("projects") or []
        return self._projects

    def items(self, *, all: bool = False) -> list[Item]:  # noqa: A002
        data = self.client.list(all=all)
        self._projects = data.get("projects") or []
        by_id = {p["id"]: p for p in self._projects}
        return [it for it in (item_from_task(t, by_id.get(t.get("subject_id"))) for t in data.get("tasks") or [])
                if it.item]

    def add(self, raws: list[dict], *, kind: str = "task") -> list[dict]:
        """normalise()d rows -> results ({"status": "added" | "exists" | "error", "project": ...})."""
        projects = self.projects()
        payload = [task_from_item(r, resolve_project(r.get("system") or "", projects), kind=kind)
                   for r in raws if r.get("item")]
        results = self.client.add(payload) if payload else []
        if any(r.get("new_project") for r in results):
            self._projects = None
        return results

    def update(self, task_id: str, changes: dict) -> dict:
        return self.client.update(task_id, changes)

    def mark_reminded(self, ids: list[str]) -> int:
        ids = [i for i in ids if i]
        return self.client.mark_reminded(ids) if ids else 0


def changes_for(*, status: str | None = None, priority: str | None = None, who: str | None = None,
                due: date | None = None, remind: date | None = None, rename: str | None = None) -> dict:
    """item.py update's flags as a change for Mapflow."""
    out: dict = {}
    if status:
        if status == "Parked":
            out["later"] = True
        else:
            out["status"] = TO_STATUS[status]
            out["later"] = False
    if priority:
        out["priority"] = TO_PRIORITY[priority]
    if who:
        out["who"] = TO_WHO[who]
    if due:
        out["due_date"] = due.isoformat()
    if remind:
        out["remind_on"] = remind.isoformat()
    if rename and rename.strip():
        out["title"] = " ".join(rename.split())
    return out


# --- The Notion backup (read by move_from_notion.py) --------------------------------------------

def _select(prop: dict | None) -> str:
    return ((prop or {}).get("select") or {}).get("name", "")


def _text(prop: dict | None) -> str:
    return plain((prop or {}).get("rich_text")).strip()


def _date(prop: dict | None) -> date | None:
    start = ((prop or {}).get("date") or {}).get("start")
    try:
        return date.fromisoformat(start[:10]) if start else None
    except ValueError:
        return None


def parse_item(page: dict) -> Item:
    p = page.get("properties", {})
    return Item(
        page_id=page["id"],
        item=plain((p.get(P_ITEM) or {}).get("title")).strip(),
        system=_select(p.get(P_SYSTEM)),
        kind=_select(p.get(P_KIND)),
        priority=_select(p.get(P_PRIORITY)),
        who=_select(p.get(P_WHO)),
        status=_select(p.get(P_STATUS)) or "To do",
        due=_date(p.get(P_DUE)),
        remind=_date(p.get(P_REMIND)),
        why=_text(p.get(P_WHY)),
        source=_text(p.get(P_SOURCE)),
        pinged=_date(p.get(P_PINGED)),
    )


def date_prop(d: date | None) -> dict:
    return {"date": {"start": d.isoformat()} if d else None}


def select_prop(name: str) -> dict:
    return {"select": {"name": name} if name else None}


def text_prop(text: str) -> dict:
    return {"rich_text": rich_text(text)}


def normalise(raw: dict) -> dict:
    """Cleans one item from a seed file or the command line into the list's words."""
    who = (raw.get("who") or "").strip()
    who = {"waiting": "Someone else", "third party": "Someone else", "someone": "Someone else",
           "owner": "You", "me": "You", "claude": "Claude"}.get(who.lower(), who)
    status = (raw.get("status") or "To do").strip()
    if status not in STATUSES:
        status = "Waiting" if status.lower().startswith("wait") else "To do"
    kind = (raw.get("kind") or "").strip()
    priority = (raw.get("priority") or "").strip().upper()[:2]

    return {
        "item": " ".join(str(raw.get("item") or "").split()),
        "system": " ".join(str(raw.get("system") or "Other").split()),
        "kind": kind if kind in KINDS else "",
        "priority": priority if priority in PRIORITIES else "P2",
        "who": who if who in WHO else "",
        "status": status,
        "due": _day(raw.get("due")),
        "remind": _day(raw.get("remind")),
        "why": " ".join(str(raw.get("why") or "").split()),
        "source": " ".join(str(raw.get("source") or "").split()),
    }


def new_row(item: dict) -> dict:
    """Notion properties for a new row, from a normalise()d item (the backup's shape)."""
    props = {
        P_ITEM: {"title": rich_text(item["item"])},
        P_SYSTEM: select_prop(item["system"]),
        P_PRIORITY: select_prop(item["priority"]),
        P_STATUS: select_prop(item["status"]),
    }
    if item.get("kind"):
        props[P_KIND] = select_prop(item["kind"])
    if item.get("who"):
        props[P_WHO] = select_prop(item["who"])
    if item.get("due"):
        props[P_DUE] = date_prop(item["due"])
    if item.get("remind"):
        props[P_REMIND] = date_prop(item["remind"])
    if item.get("why"):
        props[P_WHY] = text_prop(item["why"])
    if item.get("source"):
        props[P_SOURCE] = text_prop(item["source"])
    return props


def read_all(notion, db_id: str) -> list[Item]:
    """Every row of the Notion backup."""
    return [it for it in map(parse_item, notion.query_database(db_id)) if it.item]
