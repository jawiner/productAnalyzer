"""
Offline test of the System list: a fake Mapflow (the my-projects function's rules), a fake
Notion for the move, fake Telegram. Touches nothing real, sends nothing.

    python tools/system_list/test_offline.py
"""

import sys
from datetime import date, timedelta

import item as item_cli
import move_from_notion as move
import remind
from todo_table import (Item, MapflowList, changes_for, in_project, item_from_task, new_row, normalise,
                        parse_item, resolve_project, task_from_item)

passed = failed = 0


def check(label: str, condition: bool, got=None) -> None:
    global passed, failed
    if condition:
        passed += 1
    else:
        failed += 1
        print(f"FAIL  {label}" + (f"  (got {got!r})" if got is not None else ""))


TODAY = date(2026, 11, 29)  # a Sunday


class FakeMapflow:
    """The my-projects function's list / add / update, with its rules: a project by folder,
    then name, else a new one; no doubles (same key, or same open title in the project);
    "later" has no date; done gets a completed date."""

    def __init__(self, projects=None):
        self.projects = [dict(p) for p in (projects or [])]
        self.tasks: list[dict] = []
        self.notes: list[dict] = []
        self.writes = 0
        self.today = TODAY
        self.n = 0

    def _id(self, prefix):
        self.n += 1
        return f"{prefix}{self.n:04d}-0000-0000-0000-000000000000"[:36]

    def list(self, all=False, notes=False):
        tasks = [dict(t) for t in self.tasks if all or t["status"] != "done"]
        return {"projects": [dict(p) for p in self.projects], "tasks": tasks,
                "notes": [dict(n) for n in self.notes] if notes else [], "today": self.today.isoformat()}

    def _project(self, ref):
        for p in self.projects:
            if p.get("folder") == ref:
                return p, False
        for p in self.projects:
            if p["name"].lower() == ref.lower():
                return p, False
        p = {"id": self._id("s"), "name": ref, "folder": None}
        self.projects.append(p)
        return p, True

    def add(self, items):
        out = []
        for it in items:
            title = " ".join(str(it.get("title") or "").split())
            if not it.get("project"):
                out.append({"status": "error", "error": "say which project"})
                continue
            if not title:
                out.append({"status": "error", "error": "the item has no words"})
                continue
            p, created = self._project(it["project"])
            kind = it.get("type", "task")
            if kind in ("idea", "note"):
                if any(n["subject_id"] == p["id"] and n["kind"] == kind and n["body"].lower() == title.lower()
                       for n in self.notes):
                    out.append({"status": "exists", "project": p["name"]})
                    continue
                self.notes.append({"id": self._id("n"), "subject_id": p["id"], "kind": kind, "body": title})
                self.writes += 1
                out.append({"status": "added", "type": kind, "project": p["name"], "new_project": created})
                continue
            key = it.get("import_key")
            if (key and any(t.get("import_key") == key for t in self.tasks)) or any(
                    t["subject_id"] == p["id"] and t["status"] != "done" and t["title"].lower() == title.lower()
                    for t in self.tasks):
                out.append({"status": "exists", "project": p["name"]})
                continue
            status = it.get("status", "not_started")
            later = kind == "later" and status != "done"
            task = {"id": self._id("t"), "title": title, "description": it.get("description"),
                    "status": status, "priority": it.get("priority", "medium"), "later": later,
                    "due_date": None if later else it.get("due_date"), "remind_on": it.get("remind_on"),
                    "reminded_on": it.get("reminded_on"), "who": it.get("who"), "source": it.get("source"),
                    "subject_id": p["id"], "import_key": key,
                    "completed_date": (it.get("completed_date") or self.today.isoformat()) if status == "done" else None}
            self.tasks.append(task)
            self.writes += 1
            out.append({"status": "added", "id": task["id"], "project": p["name"], "new_project": created})
        return out

    def update(self, task_id, changes):
        task = next(t for t in self.tasks if t["id"] == task_id)
        ch = dict(changes)
        if ch.get("later") is True:
            ch["due_date"] = None
        elif ch.get("due_date"):
            ch["later"] = False
        if "status" in ch:
            ch["completed_date"] = self.today.isoformat() if ch["status"] == "done" else None
            if ch["status"] == "done":
                ch["later"] = False
        task.update(ch)
        self.writes += 1
        return dict(task)

    def mark_reminded(self, ids):
        hit = [t for t in self.tasks if t["id"] in ids]
        for t in hit:
            t["reminded_on"] = self.today.isoformat()
        self.writes += 1
        return len(hit)

    # test helper: a row as item.py would add it
    def seed(self, store, pinged=None, **raw):
        row = normalise(raw)
        row["pinged"] = pinged
        res = store.add([row])
        return res[0].get("id") or next(t["id"] for t in self.tasks if t["title"] == row["item"])


def task_of(fake, tid):
    return next(t for t in fake.tasks if t["id"] == tid)


def item(**kw) -> Item:
    base = dict(page_id="x", item="Do the thing", system="Shop site", priority="P2", status="To do")
    base.update(kw)
    return Item(**base)


# --- ping rules -------------------------------------------------------------------
r = remind.ping_reason
check("no dates, no ping", r(item(), TODAY) is None)
check("remind today pings", r(item(remind=TODAY), TODAY) == "remind")
check("remind in the past, never pinged, pings", r(item(remind=TODAY - timedelta(days=3)), TODAY) == "remind")
check("remind already pinged on that date doesn't", r(item(remind=TODAY, pinged=TODAY), TODAY) is None)
check("remind in the future doesn't", r(item(remind=TODAY + timedelta(days=1)), TODAY) is None)
check("snoozed past the last ping pings again",
      r(item(remind=TODAY, pinged=TODAY - timedelta(days=5)), TODAY) == "remind")
check("Done never pings", r(item(remind=TODAY, status="Done"), TODAY) is None)
check("Parked never pings", r(item(due=TODAY, status="Parked"), TODAY) is None)
check("Waiting still pings", r(item(remind=TODAY, status="Waiting"), TODAY) == "remind")
due = TODAY + timedelta(days=7)
check("due in 7 days pings", r(item(due=due), TODAY) == "due")
check("due in 8 days doesn't", r(item(due=TODAY + timedelta(days=8)), TODAY) is None)
check("due in 5 days, pinged at 7, doesn't",
      r(item(due=TODAY + timedelta(days=5), pinged=TODAY - timedelta(days=2)), TODAY) is None)
check("due tomorrow, pinged a week before, pings",
      r(item(due=TODAY + timedelta(days=1), pinged=TODAY - timedelta(days=6)), TODAY) == "due")
check("due tomorrow, pinged today, doesn't", r(item(due=TODAY + timedelta(days=1), pinged=TODAY), TODAY) is None)
check("overdue, never pinged, pings once", r(item(due=TODAY - timedelta(days=3)), TODAY) == "overdue")
check("overdue, pinged after the day before, doesn't",
      r(item(due=TODAY - timedelta(days=3), pinged=TODAY - timedelta(days=2)), TODAY) is None)

# --- normalise ----------------------------------------------------------------------
n = normalise({"item": "  Turn   on billing ", "system": "Blog", "who": "Waiting", "priority": "p1 soon",
               "status": "waiting on Meta", "kind": "Pay / renew", "due": "2026-12-24", "remind": "bad"})
check("spaces squeezed", n["item"] == "Turn on billing", n["item"])
check("Waiting → Someone else", n["who"] == "Someone else", n["who"])
check("priority read from 'p1 soon'", n["priority"] == "P1", n["priority"])
check("status 'waiting on Meta' → Waiting", n["status"] == "Waiting", n["status"])
check("due parsed", n["due"] == date(2026, 12, 24))
check("bad date dropped", n["remind"] is None)
n2 = normalise({"item": "x", "kind": "Whatever", "priority": "", "who": "claude"})
check("unknown kind dropped", n2["kind"] == "")
check("missing priority → P2", n2["priority"] == "P2")
check("missing system → Other", n2["system"] == "Other")
check("claude → Claude", n2["who"] == "Claude")

# --- the list's words <-> Mapflow's ---------------------------------------------------
proj = {"id": "s1", "name": "Castly", "folder": "talentflow"}
t = item_from_task({"id": "t1", "title": " Renew  Apple ", "priority": "urgent", "who": "me", "status": "blocked",
                    "due_date": "2026-12-01", "remind_on": "2026-11-30", "reminded_on": "2026-11-29",
                    "description": "why", "source": "System list", "later": False}, proj)
check("task → row: words", (t.item, t.system, t.folder) == ("Renew Apple", "Castly", "talentflow"), t)
check("task → row: P0, You, Waiting", (t.priority, t.who, t.status) == ("P0", "You", "Waiting"), t)
check("task → row: dates", (t.due, t.remind, t.pinged) == (date(2026, 12, 1), date(2026, 11, 30), date(2026, 11, 29)))
check("later task is Parked", item_from_task({"title": "x", "later": True, "status": "not_started"}, proj).status == "Parked")
check("done wins over later", item_from_task({"title": "x", "later": True, "status": "done"}, proj).status == "Done")
check("in_progress → Doing", item_from_task({"title": "x", "status": "in_progress"}, None).status == "Doing")
check("no who → empty", item_from_task({"title": "x", "priority": "low"}, None).who == "" and
      item_from_task({"title": "x", "priority": "low"}, None).priority == "P3")
row = normalise({"item": "Look at logo", "system": "Blog", "priority": "P3", "who": "Someone else", "status": "Parked",
                 "due": "2026-12-24", "why": "old"})
row["pinged"] = date(2026, 11, 1)
row["import_key"] = "notion:abc"
sent = task_from_item(row, "Blog")
check("row → task: later", sent["type"] == "later" and sent["status"] == "not_started", sent)
check("row → task: low, someone", (sent["priority"], sent["who"]) == ("low", "someone"), sent)
check("row → task: why is the description", sent["description"] == "old")
check("row → task: last reminder kept", sent["reminded_on"] == "2026-11-01")
check("row → task: key kept", sent["import_key"] == "notion:abc")
check("row → task: no who left out", "who" not in task_from_item(normalise({"item": "x"}), "P"))
idea = task_from_item(normalise({"item": "Sunrise mode"}), "WAKEY", kind="idea")
check("idea → an idea item", (idea["project"], idea["type"], idea["title"]) == ("WAKEY", "idea", "Sunrise mode"), idea)

check("update: Parked → later", changes_for(status="Parked") == {"later": True})
check("update: Done", changes_for(status="Done") == {"status": "done", "later": False})
check("update: Doing", changes_for(status="Doing") == {"status": "in_progress", "later": False})
check("update: the rest", changes_for(priority="P0", who="Claude", due=date(2026, 12, 2), remind=date(2026, 12, 1),
                                      rename="  New  words ")
      == {"priority": "urgent", "who": "claude", "due_date": "2026-12-02", "remind_on": "2026-12-01", "title": "New words"})
check("update: nothing", changes_for() == {})

# --- which project ------------------------------------------------------------------------
projects = [{"id": "s1", "name": "Castly", "folder": "talentflow"}, {"id": "s2", "name": "Lifemaxing", "folder": "saas/lifemaxer"},
            {"id": "s3", "name": "Content engine", "folder": None}, {"id": "s4", "name": "WAT framework", "folder": "."}]
check("old system → its folder", resolve_project("Castly marketing", projects) == "talentflow")
check("old system, other case", resolve_project("lifemaxer MARKETING", projects) == "saas/lifemaxer")
check("project name as is", resolve_project("castly", projects) == "talentflow")
check("folder as is", resolve_project("saas/lifemaxer", projects) == "saas/lifemaxer")
check("system → named project", resolve_project("Social media", projects) == "Content engine")
check("WAT tools → the root", resolve_project("WAT tools", projects) == ".")
check("unknown system → its own name", resolve_project("Client sites", projects) == "Client sites")
check("folder not synced yet → the typed name, not the folder",
      resolve_project("Castly marketing", []) == "Castly marketing")
check("empty → Other", resolve_project("", []) == "Other")
it = Item(page_id="t", item="x", system="Castly", folder="talentflow")
check("in_project: name", in_project(it, "castly"))
check("in_project: old system", in_project(it, "Castly mobile app"))
check("in_project: folder", in_project(it, "talentflow"))
check("in_project: not another", not in_project(it, "WAKEY"))

# --- add / seed / ideas skip doubles ------------------------------------------------------
fake = FakeMapflow([{"id": "s1", "name": "Castly", "folder": "talentflow"}])
store = MapflowList(fake)
quiet = lambda *_: None  # noqa: E731
added, skipped = item_cli.add_items(store, [
    {"system": "Castly marketing", "item": "Post the reel", "priority": "P1"},
    {"system": "castly", "item": "post  the REEL"},                 # same, other words' case
    {"system": "Blog", "item": "Post the reel"},                    # other project: new
    {"system": "Castly", "item": ""},                               # empty: ignored
], say=quiet)
check("two added", added == 2, added)
check("one skipped as a double", skipped == 1, skipped)
check("old system landed under Castly", sum(1 for t in fake.tasks if t["subject_id"] == "s1") == 1)
check("unknown name made a project", any(p["name"] == "Blog" for p in fake.projects))
check("source says where it came from", fake.tasks[0]["source"] == "System list")
added2, skipped2 = item_cli.add_items(store, [{"system": "Castly", "item": "Post the reel"}], say=quiet)
check("second seed adds nothing", (added2, skipped2) == (0, 1), (added2, skipped2))
item_cli.add_items(store, [{"system": "Castly", "item": "Dark mode for actors"}], kind="idea", say=quiet)
item_cli.add_items(store, [{"system": "Castly", "item": "dark mode for actors"}], kind="idea", say=quiet)
check("idea saved once, as an idea", len(fake.notes) == 1 and fake.notes[0]["kind"] == "idea", fake.notes)
item_cli.add_items(store, [{"system": "Castly", "item": "Ship it later", "status": "Parked", "due": "2026-12-24"}], say=quiet)
later_task = next(t for t in fake.tasks if t["title"] == "Ship it later")
check("--later: saved for later without a date", later_task["later"] and later_task["due_date"] is None, later_task)
rows = store.items()
check("rows read back with project names", {r.system for r in rows} == {"Castly", "Blog"}, {r.system for r in rows})
check("find_open matches one", len(item_cli.find_open(rows, "reel", "Castly marketing")) == 1)
check("find_open without project matches two", len(item_cli.find_open(rows, "reel", None)) == 2)
check("later rows aren't open", not item_cli.find_open(rows, "ship it", None))

# --- a full run: first run sends the summary, marks pings, no second message that day --------------
fake = FakeMapflow()
store = MapflowList(fake)
urgent = fake.seed(store, item="Fix the broken checkout button", system="Cafe site", priority="P0", who="Claude")
billing = fake.seed(store, item="Renew the map plan <before> searches stop & fail", system="Sales tool",
                    priority="P1", who="You", due=(TODAY + timedelta(days=6)).isoformat())
later = fake.seed(store, item="Look at the old logo", system="Blog", priority="P3")
nudged = fake.seed(store, item="Call the first new customer", system="Shop site", priority="P1", who="You",
                   remind=TODAY.isoformat())
done = fake.seed(store, item="Already finished", system="Shop site", priority="P0", status="Done")
late = fake.seed(store, item="Pay the domain", system="Studio site", priority="P1", who="You",
                 due=(TODAY - timedelta(days=2)).isoformat())
parked = fake.seed(store, item="Someday maybe", system="Shop site", priority="P0", status="Parked",
                   remind=TODAY.isoformat())

sent: list[str] = []
state: dict = {}
res = remind.run(store, state, TODAY, send=sent.append, say=quiet)
check("one message on the first run", len(sent) == 1, len(sent))
msg = sent[0]
check("it is the weekly summary", res["summary"] and msg.startswith("🗂"), msg[:40])
check("open count excludes Done and later", "5 open items across 5 projects" in msg, msg.split("\n")[1])
check("only-you count", "3 only you can do" in msg, msg.split("\n")[1])
check("urgent section has the P0", "Fix the broken checkout button" in msg)
check("Done rows are left out", "Already finished" not in msg)
check("later rows are left out", "Someday maybe" not in msg)
check("apostrophes stay plain", "&#x27;" not in msg)
check("HTML is escaped", "&lt;before&gt;" in msg and "&amp; fail" in msg and "<before>" not in msg)
check("overdue section", "⚠️ <b>Overdue</b>" in msg and "overdue since" in msg)
check("coming due section", "Coming due" in msg and "Renew the map plan" in msg)
check("today's reminder in the summary", "Call the first new customer" in msg)
check("P3 not listed by name", "Look at the old logo" not in msg)
check("counts per project", "📊" in msg and "Shop site 1" in msg, msg.split("📊")[-1][:80])
check("link to My projects at the end", 'href="https://mapflow-crm.vercel.app/my-projects"' in msg)
pinged = {t["id"] for t in fake.tasks if t["reminded_on"]}
check("pinged tasks marked (remind, due in 6 days, overdue)", pinged == {billing, nudged, late}, pinged)
check("summary week saved", state.get("summary_week") == remind.week_id(TODAY))

res2 = remind.run(store, state, TODAY, send=sent.append, say=quiet)
check("second run the same day sends nothing", len(sent) == 1 and not res2["sent"], len(sent))

# Monday: nothing new is due → silence. Snooze one to Tuesday → a reminder on Tuesday only.
monday = TODAY + timedelta(days=1)
remind.run(store, state, monday, send=sent.append, say=quiet)
check("Monday: nothing to say, nothing sent", len(sent) == 1, len(sent))
fake.update(later, {"remind_on": (TODAY + timedelta(days=2)).isoformat()})
fake.today = TODAY + timedelta(days=2)
remind.run(store, state, TODAY + timedelta(days=2), send=sent.append, say=quiet)
check("Tuesday: one reminder message", len(sent) == 2 and sent[-1].startswith("⏰"), sent[-1][:30])
check("…with the snoozed row in it", "Look at the old logo" in sent[-1])
check("…and not the summary", "📊" not in sent[-1])
check("…pointing at My projects", "Open My projects" in sent[-1] and "Remind me on" in sent[-1])

# The billing row: due in 6 days was pinged on Sunday; the day before its due date it pings again.
day_before = TODAY + timedelta(days=5)
fake.today = day_before
remind.run(store, state, day_before, send=sent.append, say=quiet)
check("day before due: reminder", "Renew the map plan" in sent[-1] and sent[-1].startswith("⏰"))

# Next Sunday: a new summary even if nothing is due; a ticked-off task is gone from it.
fake.update(urgent, changes_for(status="Done"))
check("done gets a completed date", task_of(fake, urgent)["completed_date"] is not None)
remind.run(store, state, TODAY + timedelta(days=7), send=sent.append, say=quiet)
check("next Sunday: a new summary", sent[-1].startswith("🗂"))
check("finished P0 gone from it", "Fix the broken checkout button" not in sent[-1])

# A failed send marks nothing, so the next run tries again.
fake2 = FakeMapflow()
store2 = MapflowList(fake2)
row_id = fake2.seed(store2, item="Try again", system="Shop site", remind=TODAY.isoformat())


def broken(_text):
    raise remind.telegram_send.TelegramError("Can't reach Telegram (ConnectionError)")


state2: dict = {}
try:
    remind.run(store2, state2, TODAY, send=broken, say=quiet)
except remind.telegram_send.TelegramError:
    pass
check("failed send: row not marked", task_of(fake2, row_id)["reminded_on"] is None)
check("failed send: summary week not saved", "summary_week" not in state2)

# A dry run sends and changes nothing.
fake3 = FakeMapflow()
store3 = MapflowList(fake3)
fake3.seed(store3, item="Dry", system="Shop site", remind=TODAY.isoformat())
writes = fake3.writes
said: list[str] = []
remind.run(store3, {}, TODAY, send=None, dry_run=True, say=said.append)
check("dry run: shows the message", said and "would send" in said[0])
check("dry run: no writes", fake3.writes == writes)

# Long lists are cut with "+N more".
fake4 = FakeMapflow()
store4 = MapflowList(fake4)
for i in range(20):
    fake4.seed(store4, item=f"Urgent thing {i}", system=f"S{i % 3}", priority="P0")
out: list[str] = []
remind.run(store4, {}, TODAY, send=out.append, say=quiet)
check("section capped", "…and 12 more in the list" in out[0], out[0][-200:])
check("message fits one Telegram message", len(out[0]) < 3900, len(out[0]))

# --- the move from Notion -------------------------------------------------------------------


class FakeNotion:
    def __init__(self):
        self.pages = []

    def add(self, edited="2026-11-20T10:00:00.000Z", pinged=None, **raw):
        props = new_row(normalise(raw))
        page = {"id": f"page-{len(self.pages) + 1}", "last_edited_time": edited, "properties": {}}
        for name, value in props.items():
            if "title" in value:
                page["properties"][name] = {"title": [{"plain_text": t["text"]["content"]} for t in value["title"]]}
            elif "rich_text" in value:
                page["properties"][name] = {"rich_text": [{"plain_text": t["text"]["content"]} for t in value["rich_text"]]}
            else:
                page["properties"][name] = value
        if pinged:
            page["properties"]["Last reminder"] = {"date": {"start": pinged}}
        self.pages.append(page)

    def query_database(self, db_id):
        return list(self.pages)


notion = FakeNotion()
notion.add(item="Renew Apple developer", system="Castly", priority="P1", who="You", kind="Pay / renew",
           due="2026-12-20", pinged="2026-12-13")
notion.add(item="Post the reel", system="Castly marketing", priority="P2")
notion.add(item="Old idea", system="LifeMaxer", status="Parked", due="2026-12-01", why="maybe")
notion.add(item="Shipped it", system="Mapflow CRM", status="Done", edited="2026-11-02T08:00:00.000Z")
notion.add(item="Claim the listings", system="SEO & listings", who="Someone else")
notion.add(item="", system="Castly")
rows = move.rows_from_notion(notion, "db")
check("move: empty rows dropped", len(rows) == 5, len(rows))
check("move: key from the page", rows[0]["import_key"] == "notion:page-1")
check("move: source keeps system and kind", rows[0]["source"] == "System list · Castly · Pay / renew", rows[0]["source"])
check("move: last reminder kept", rows[0]["pinged"] == date(2026, 12, 13))
check("move: parked due date kept in words", rows[2]["why"] == "maybe (Was due 2026-12-01.)", rows[2]["why"])
check("move: done date from the last edit", rows[3]["completed"] == date(2026, 11, 2))
synced = [{"id": "s1", "name": "Castly", "folder": "talentflow"},
          {"id": "s2", "name": "Lifemaxing", "folder": "saas/lifemaxer"},
          {"id": "s3", "name": "Mapflow", "folder": "saas/mapflow-crm"}]
items, missing = move.plan(rows, synced)
check("move: nothing missing once synced", missing == [], missing)
check("move: both Castly systems under Castly", [i["project"] for i in items[:2]] == ["talentflow", "talentflow"])
check("move: LifeMaxer by its folder", items[2]["project"] == "saas/lifemaxer" and items[2]["type"] == "later")
check("move: done row stays done", items[3]["status"] == "done" and items[3]["completed_date"] == "2026-11-02")
check("move: own project for the rest", items[4]["project"] == "SEO & listings" and items[4]["who"] == "someone")
_, missing2 = move.plan(rows, [])
check("move: says which folders aren't synced", missing2 == ["saas/lifemaxer", "saas/mapflow-crm", "talentflow"], missing2)
fake5 = FakeMapflow(synced)
store5 = MapflowList(fake5)
first = move.send(store5, items)
again = move.send(store5, items)
check("move: all added the first time", [r["status"] for r in first].count("added") == 5, first)
check("move: running it again adds nothing", [r["status"] for r in again].count("exists") == 5, again)
moved = {t["title"]: t for t in fake5.tasks}
check("move: rows land under the synced projects",
      moved["Post the reel"]["subject_id"] == "s1" and moved["Old idea"]["subject_id"] == "s2", moved)
check("move: done row kept done with its date", moved["Shipped it"]["status"] == "done"
      and moved["Shipped it"]["completed_date"] == "2026-11-02")
check("move: last reminder carried", moved["Renew Apple developer"]["reminded_on"] == "2026-12-13")
check("move: a new project for an unmapped system", any(p["name"] == "SEO & listings" for p in fake5.projects))


class FakePage:
    def __init__(self, children):
        self.blocks = list(children)
        self.appended = []

    def children(self, page):
        return list(self.blocks)

    def append(self, page, blocks, after=None):
        self.appended.append((blocks, after))
        self.blocks.insert(1 if after else 0, blocks[0])
        return blocks


page = FakePage([{"id": "b1", "type": "paragraph", "paragraph": {"rich_text": [{"plain_text": "Intro"}]}}])
check("backup note: added once", move.mark_backup(page, "p") is True and len(page.appended) == 1)
check("backup note: right after the first block", page.appended[0][1] == "b1")
page.blocks[1] = {"id": "b2", "type": "callout",
                  "callout": {"rich_text": [{"plain_text": page.appended[0][0][0]["callout"]["rich_text"][0]["text"]["content"]}]}}
check("backup note: not added twice", move.mark_backup(page, "p") is False and len(page.appended) == 1)

# parse_item on a page with nothing but a title.
bare = parse_item({"id": "z", "properties": {"Item": {"title": [{"plain_text": "Bare"}]}}})
check("bare row defaults to To do and open", bare.status == "To do" and bare.open)

# Each script must import on its own in a fresh Python (the scheduled task runs remind.py alone).
import subprocess  # noqa: E402
from pathlib import Path  # noqa: E402

for script in ("remind", "item", "setup_board", "move_from_notion"):
    proc = subprocess.run([sys.executable, "-c", f"import {script}"], cwd=Path(__file__).parent,
                          capture_output=True, text=True)
    check(f"{script}.py imports on its own", proc.returncode == 0, proc.stderr.strip()[-200:])

print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
