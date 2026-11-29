"""
Builds the Website features table in Notion, once: a page with a short how-to and the table, next
to the System list (inside the Claude Missions page, the one the integration can write to). Its ids
go to tools/content_studio/site_features.json (git-ignored), which site_features.py reads.

    python tools/content_studio/setup_site_features.py             # once
    python tools/content_studio/setup_site_features.py <page link> # somewhere else
    python tools/content_studio/setup_site_features.py --check     # is it there, what's the upload limit

The gallery view grouped by subject is added afterwards (by a session, through the Notion app or
connector): the table works without it.
"""

import argparse
import json
import sys

import site_features as sf

HOW_TO = [
    "Send a screen recording of a website (or a link to a reel that shows one) to the video bot "
    "with /site in the caption. Add a few words if you like: /site love this menu.",
    "Sent one without /site? Tap “It's a website feature” under the bot's reply, before the PC starts on it.",
    "The video PC watches it, names the feature, picks its subject and saves the clip here with how it's "
    "built and how to build it. Telegram tells you when it's in, with a link.",
    "Change anything you like: the subject, the name, your note. Move a page into another subject by changing Subject.",
    "Keep this page inside Claude Missions: that is where the PC is allowed to write.",
]


def database_schema() -> dict:
    return {
        sf.P_NAME: {"title": {}},
        sf.P_SUBJECT: {"select": {"options": [{"name": name, "color": color} for _k, name, color, _i in sf.SUBJECTS]}},
        sf.P_SITE: {"rich_text": {}},
        sf.P_SEEN: {"select": {"options": [{"name": n, "color": c} for n, c in zip(sf.SEEN_ON.values(), ("blue", "green", "purple", "gray"))]}},
        sf.P_TECH: {"multi_select": {"options": [{"name": n} for n in sf.TECH]}},
        sf.P_USE: {"rich_text": {}},
        sf.P_TAGS: {"multi_select": {}},
        sf.P_NOTE: {"rich_text": {}},
        sf.P_SENT: {"date": {}},
        sf.P_SITE_LINK: {"url": {}},
        sf.P_SOURCE: {"url": {}},
        sf.P_OTHER: {"rich_text": {}},
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("page", nargs="?", help="Link (or id) of a Notion page shared with the integration")
    parser.add_argument("--force", action="store_true", help="Build a new table even if one exists")
    parser.add_argument("--check", action="store_true", help="Only check the table and the upload limit")
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    api = sf._notion()
    notion = api.Notion()
    if args.check:
        cfg = sf.load_config()
        db = notion.get_database(cfg["database_id"])
        missing = [n for n in database_schema() if n not in db.get("properties", {})]
        print(f"Website features: {cfg.get('page_url')}")
        print(f"columns missing: {', '.join(missing) or 'none'}")
        print(f"upload limit: {sf.upload_limit(notion) / 1024 / 1024:.1f} MB")
        return

    if sf.CONFIG.exists() and not args.force:
        sys.exit(f"The Website features table already exists ({sf.CONFIG}). Use --force to build another one.")
    if args.page:
        parent_id = api.page_id_from(args.page)
    else:
        missions = sf.ROOT / "tools" / "notion_missions" / "board.json"
        if not missions.exists():
            sys.exit("Give the link of a Notion page that is shared with the integration.")
        parent_id = json.loads(missions.read_text(encoding="utf-8"))["parent_page_id"]

    page = notion.create_page({
        "parent": {"type": "page_id", "page_id": parent_id},
        "icon": {"type": "emoji", "emoji": "🌐"},
        "properties": {"title": {"title": api.rich_text("Website features")}},
    })
    notion.append(page["id"], [
        api.block("callout", "How this library works", icon={"type": "emoji", "emoji": "🌐"}, color="gray_background"),
        *[api.block("bulleted_list_item", line) for line in HOW_TO],
    ])
    try:
        db = notion.create_database({
            "parent": {"type": "page_id", "page_id": page["id"]},
            "is_inline": True,
            "title": api.rich_text("Website features"),
            "properties": database_schema(),
        })
    except api.NotionError:
        notion._call("PATCH", f"/pages/{page['id']}", {"in_trash": True})   # no half-made page left behind
        raise
    cfg = {"page_id": page["id"], "page_url": page.get("url", ""), "database_id": db["id"], "database_url": db.get("url", "")}
    try:
        cfg["data_source_id"] = notion.data_source_id(db["id"])
    except (api.NotionError, KeyError, IndexError):
        pass
    sf.CONFIG.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    print(f"Website features created: {cfg['page_url'] or cfg['page_id']}")
    print(f"upload limit: {sf.upload_limit(notion) / 1024 / 1024:.1f} MB")


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError) as exc:
        sys.exit(str(exc))
