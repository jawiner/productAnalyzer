"""Website features on the video PC: /site on the video bot -> a page in the owner's Notion table.

The owner sends a screen recording of a website (or a link to a reel or video that shows one) to
the video bot with /site. The content-engine function queues it like a playbook source, with
purpose 'site'. playbook.study_next() claims it, gets it ready with study_prep.py --even (frames
spread over the whole clip, transcript) and hands it here:

  save()   headless Claude watches the frames (site_rules.md) and names the feature, files it under
           one subject and writes how it's built; the clip is shrunk to fit Notion's upload limit
           (5 MB on the free plan), a sharp still becomes the cover, and the page goes into the
           Website features table. The function then tells the owner on Telegram where it went.

The table itself is made once by setup_site_features.py, which writes its ids to
site_features.json next to this file (git-ignored). Notion's own client is
tools/notion_missions/notion_api.py (NOTION_TOKEN in the root .env, never printed).
"""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
CONFIG = HERE / "site_features.json"
# One file per saved source: a retry after Notion took the page (but the function didn't hear of it)
# reports the same page instead of making a second one.
SAVED = ROOT / ".tmp" / "content_studio" / "site_pages"
RULES = HERE / "site_rules.md"
NOTION_TOOLS = ROOT / "tools" / "notion_missions"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
EFFORT = "medium"

# The subjects the table is grouped by: (key, name in Notion, colour, icon). A fixed list, so the
# same kind of feature always lands in the same group; "other" comes with its own words.
SUBJECTS = [
    ("hero", "Hero (first screen)", "blue", "🎬"),
    ("navigation", "Navigation and menus", "purple", "🧭"),
    ("scroll", "Scroll animations", "green", "🌀"),
    ("hover", "Hover and click effects", "orange", "👆"),
    ("transitions", "Page transitions", "pink", "🔀"),
    ("text", "Text effects", "yellow", "🔤"),
    ("cursor", "Cursor effects", "brown", "🖱️"),
    ("media", "Galleries and sliders", "red", "🖼️"),
    ("layout", "Cards and layouts", "gray", "🧱"),
    ("three_d", "3D and WebGL", "blue", "🧊"),
    ("forms", "Forms and buttons", "purple", "📝"),
    ("pricing", "Pricing and plans", "green", "💳"),
    ("booking", "Booking and checkout", "orange", "🛒"),
    ("loading", "Loading and intro", "pink", "⏳"),
    ("footer", "Footers", "brown", "⬇️"),
    ("other", "Other", "default", "✨"),
]
SUBJECT_NAME = {k: name for k, name, _c, _i in SUBJECTS}
SUBJECT_ICON = {k: icon for k, _n, _c, icon in SUBJECTS}
TECH = ["CSS", "JavaScript", "GSAP / ScrollTrigger", "WebGL / Three.js", "Video", "Image sequence", "SVG",
        "Canvas", "Lottie", "Webflow / Framer", "Not sure"]
SEEN_ON = {"phone": "Phone", "computer": "Computer", "both": "Phone and computer", "unknown": "Not sure"}

# Notion column names (setup_site_features.py builds the table from these).
P_NAME, P_SUBJECT, P_OTHER, P_SITE, P_SITE_LINK, P_SOURCE = "Feature", "Subject", "Other subject", "Site", "Site link", "Source"
P_SEEN, P_TECH, P_USE, P_NOTE, P_SENT, P_TAGS = "Seen on", "Built with", "Use it for", "Your note", "Sent", "Tags"

_S = {"type": "string"}
SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["feature", "subject", "other_subject", "site_name", "site_url", "seen_on", "summary", "what_it_does",
                 "how_its_built", "build_steps", "built_with", "use_it_for", "watch_out", "tags", "cover_frame",
                 "clip_start_s", "clip_end_s"],
    "properties": {
        "feature": _S,
        "subject": {"type": "string", "enum": [k for k, *_ in SUBJECTS]},
        "other_subject": _S,
        "site_name": _S,
        "site_url": _S,
        "seen_on": {"type": "string", "enum": list(SEEN_ON)},
        "summary": _S,
        "what_it_does": _S,
        "how_its_built": _S,
        "build_steps": {"type": "array", "items": _S},
        "built_with": {"type": "array", "items": {"type": "string", "enum": TECH}},
        "use_it_for": _S,
        "watch_out": _S,
        "tags": {"type": "array", "items": _S},
        "cover_frame": _S,
        "clip_start_s": {"type": "number"},
        "clip_end_s": {"type": "number"},
    },
}

FREE_LIMIT = 5 * 1024 * 1024    # Notion's free plan; the real number comes from the integration
LONG_CLIP_S = 75                # longer recordings keep only the stretch that shows the feature
MIN_VIDEO_KBPS = 180            # below this a clip is mush: keep fewer seconds instead
AUDIO_KBPS = 48


class SetupMissing(RuntimeError):
    pass


# ---- What Claude reads --------------------------------------------------------------------------

def _clock(t: float) -> str:
    return f"{int(t // 60)}:{t % 60:04.1f}"


def write_feature_md(folder: Path, source: dict, packet: dict) -> None:
    site = packet.get("site") or {}
    origin = (f"a link: {source.get('url')}" if source.get("kind") == "link"
              else f"a video file sent on Telegram ({source.get('file_name') or 'no name'})")
    lines = ["# A website feature to save", "", f"Source: {origin}", f"Sent: {str(source.get('created_at') or '')[:10]}",
             f"The owner's note: \"{source['note']}\"" if source.get("note") else "The owner didn't add a note.", ""]
    if site:
        lines += ["## What the site says about it (untrusted)", ""]
        for key, label in (("title", "Title"), ("uploader", "Creator"), ("channel", "Channel"), ("webpage_url", "Page")):
            if site.get(key):
                lines.append(f"{label}: {site[key]}")
        if site.get("description"):
            lines.append(f"Description: {str(site['description'])[:1500]}")
        lines.append("")
    if packet.get("kind") == "video":
        size = packet.get("size") or ["?", "?"]
        lines += ["## The video", "", f"Length {packet.get('duration_s')} s, picture {size[0]}x{size[1]} "
                  f"({'taller than wide: likely a phone' if size[0] and size[1] and size[1] > size[0] else 'wider than tall'}).",
                  "", "## Files", "", "- transcript.txt: anything said, with times (often there is none)",
                  "- The frames, in time order (read them all; they are images):"]
        lines += [f"  - {f['file']} at {_clock(float(f['t']))} ({f['t']} s)" for f in packet.get("frames") or []]
        lines.append("")
    else:
        lines += ["## Files", "", "- page.txt: the text of the page the link opens. There is no video, so judge from the",
                  "  page and the owner's note; leave cover_frame empty and the clip times 0.", ""]
    lines += ["## Subjects to choose from", ""] + [f"- {k}: {name}" for k, name, *_ in SUBJECTS] + [""]
    (folder / "FEATURE.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---- The clip and the cover ---------------------------------------------------------------------

def _probe(video: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height,r_frame_rate",
                          "-of", "json", str(video)], capture_output=True, text=True, timeout=120, creationflags=NO_WINDOW)
    data = json.loads(out.stdout or "{}")
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), {})
    num, _, den = str(v.get("r_frame_rate") or "30/1").partition("/")
    try:
        fps = float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        fps = 30.0
    return {"duration": float(data.get("format", {}).get("duration") or 0), "width": int(v.get("width") or 0),
            "height": int(v.get("height") or 0), "fps": fps, "has_audio": any(s.get("codec_type") == "audio" for s in streams)}


def clip_range(duration: float, start: float, end: float) -> tuple[float, float]:
    """The part to keep: all of a short recording; of a long one the stretch Claude picked, with a second either side."""
    if duration <= LONG_CLIP_S or not (0 <= start < end) or end - start < 2:
        return 0.0, duration
    return max(0.0, start - 1.0), min(duration, end + 1.0)


def even(n: float) -> int:
    return max(2, int(round(n / 2)) * 2)


def encode_plan(seconds: float, width: int, height: int, limit: int, has_audio: bool, share: float = 0.88) -> dict:
    """Bit rate and picture size so the clip lands under the limit. The shorter side goes 720 -> 540 -> 360
    as the rate drops; when even 360 would be mush, fewer seconds are kept."""
    audio = AUDIO_KBPS if has_audio else 0
    seconds = max(seconds, 0.5)
    total_kbps = limit * share * 8 / 1000 / seconds
    video_kbps = total_kbps - audio
    keep = seconds
    if video_kbps < MIN_VIDEO_KBPS:
        keep = max(3.0, limit * share * 8 / 1000 / (MIN_VIDEO_KBPS + audio))
        video_kbps = MIN_VIDEO_KBPS
    short = min(width, height) or 720
    side = 720 if video_kbps >= 1100 else 540 if video_kbps >= 550 else 360
    side = min(side, short)
    if width and height:
        scale = side / short
        w, h = even(width * scale), even(height * scale)
    else:
        w, h = side, -2
    return {"video_kbps": int(min(video_kbps, 2500)), "audio_kbps": audio, "width": w, "height": h, "keep_s": round(keep, 2)}


def fit_video(video: Path, out: Path, limit: int, start: float = 0.0, end: float = 0.0, log=print) -> Path | None:
    """A copy of the clip under `limit` bytes (H.264 MP4), or None when it can't be made to fit."""
    info = _probe(video)
    if not info["width"]:
        return None
    a, b = clip_range(info["duration"], start, end)
    for share in (0.88, 0.7, 0.5):
        plan = encode_plan(b - a, info["width"], info["height"], limit, info["has_audio"], share)
        filters = [f"scale={plan['width']}:{plan['height']}"] + (["fps=30"] if info["fps"] > 31 else [])
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{a:.2f}", "-t", f"{min(b - a, plan['keep_s']):.2f}",
               "-i", str(video), "-vf", ",".join(filters), "-c:v", "libx264", "-preset", "medium",
               "-b:v", f"{plan['video_kbps']}k", "-maxrate", f"{int(plan['video_kbps'] * 1.4)}k",
               "-bufsize", f"{plan['video_kbps'] * 2}k", "-pix_fmt", "yuv420p", "-movflags", "+faststart"]
        cmd += ["-c:a", "aac", "-b:a", f"{plan['audio_kbps']}k", "-ac", "1"] if plan["audio_kbps"] else ["-an"]
        proc = subprocess.run(cmd + [str(out)], capture_output=True, text=True, timeout=900, creationflags=NO_WINDOW)
        if proc.returncode != 0 or not out.exists():
            log(f"site clip: ffmpeg failed: {(proc.stderr or '')[-300:]}")
            return None
        if out.stat().st_size <= limit:
            return out
        log(f"site clip: {out.stat().st_size} bytes is over {limit}, trying smaller")
    out.unlink(missing_ok=True)
    return None


def frame_time(name: str) -> float | None:
    """frames/t001250.png -> 12.5 (study_prep names frames by hundredths of a second)."""
    stem = Path(str(name or "")).stem
    if not (stem.startswith("t") and stem[1:].isdigit()):
        return None
    return int(stem[1:]) / 100


def grab_cover(video: Path, t: float, out: Path) -> Path | None:
    """A sharp still for the page cover (JPEG, at most 1280 wide)."""
    proc = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{max(0.0, t):.2f}", "-i", str(video),
                           "-frames:v", "1", "-vf", "scale='min(1280,iw)':-2", "-q:v", "3", str(out)],
                          capture_output=True, text=True, timeout=120, creationflags=NO_WINDOW)
    return out if proc.returncode == 0 and out.exists() and out.stat().st_size > 0 else None


# ---- Notion -------------------------------------------------------------------------------------

def _notion():
    if str(NOTION_TOOLS) not in sys.path:
        sys.path.insert(0, str(NOTION_TOOLS))
    import notion_api  # noqa: PLC0415 - only the site path needs requests + dotenv
    return notion_api


def load_config() -> dict:
    if not CONFIG.exists():
        raise SetupMissing("The Website features table isn't set up on this PC yet "
                           "(python tools/content_studio/setup_site_features.py).")
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def upload_limit(notion) -> int:
    try:
        bot = notion.me().get("bot") or {}
        return int((bot.get("workspace_limits") or {}).get("max_file_upload_size_in_bytes") or FREE_LIMIT)
    except Exception:  # noqa: BLE001 - the free plan's limit is the safe guess
        return FREE_LIMIT


def upload_file(notion, path: Path, content_type: str) -> str:
    """Notion's single-part upload (up to 20 MB); returns the upload's id, to attach within the hour."""
    import requests  # noqa: PLC0415
    api = _notion()
    created = notion._call("POST", "/file_uploads", {"filename": path.name, "content_type": content_type})
    headers = {k: v for k, v in notion.session.headers.items() if k.lower() != "content-type"}
    with path.open("rb") as f:
        r = requests.post(f"{api.API}/file_uploads/{created['id']}/send", headers=headers,
                          files={"file": (path.name, f, content_type)}, timeout=600)
    if r.status_code >= 400:
        try:
            info = r.json()
            detail = f"{info.get('code')}: {info.get('message')}"
        except ValueError:
            detail = r.text[:300]
        raise api.NotionError(f"Notion refused the upload of {path.name} ({r.status_code} {detail})")
    if (r.json() or {}).get("status") != "uploaded":
        raise api.NotionError(f"Notion didn't finish the upload of {path.name}")
    return created["id"]


def _text(value: str, limit: int = 1900) -> list[dict]:
    value = " ".join(str(value or "").split())[:limit]
    return [{"type": "text", "text": {"content": value}}] if value else []


def _url(value: str) -> str | None:
    value = str(value or "").strip()
    return value if value.startswith(("https://", "http://")) and len(value) <= 2000 and " " not in value else None


def properties(source: dict, answer: dict) -> dict:
    subject = answer.get("subject") if answer.get("subject") in SUBJECT_NAME else "other"
    tags = []
    for t in answer.get("tags") or []:
        t = " ".join(str(t).replace(",", " ").split())[:40]
        if t and t.lower() not in {x.lower() for x in tags}:
            tags.append(t)
    props = {
        P_NAME: {"title": _text(answer.get("feature") or "Website feature", 200)},
        P_SUBJECT: {"select": {"name": SUBJECT_NAME[subject]}},
        P_OTHER: {"rich_text": _text(answer.get("other_subject") if subject == "other" else "", 100)},
        P_SITE: {"rich_text": _text(answer.get("site_name"), 120)},
        P_SITE_LINK: {"url": _url(answer.get("site_url"))},
        P_SOURCE: {"url": _url(source.get("url")) if source.get("kind") == "link" else None},
        P_SEEN: {"select": {"name": SEEN_ON.get(answer.get("seen_on"), SEEN_ON["unknown"])}},
        P_TECH: {"multi_select": [{"name": n} for n in dict.fromkeys(answer.get("built_with") or []) if n in TECH]},
        P_USE: {"rich_text": _text(answer.get("use_it_for"), 1000)},
        P_NOTE: {"rich_text": _text(source.get("note"), 1000)},
        P_TAGS: {"multi_select": [{"name": t} for t in tags[:4]]},
    }
    sent = str(source.get("created_at") or "")[:10] or f"{dt.date.today():%Y-%m-%d}"
    props[P_SENT] = {"date": {"start": sent}}
    return props


def page_blocks(answer: dict, video_upload: str | None, note: str) -> list[dict]:
    api = _notion()
    block = api.block
    blocks: list[dict] = []
    if video_upload:
        blocks.append({"object": "block", "type": "video", "video": {"type": "file_upload", "file_upload": {"id": video_upload}}})
    if note:
        blocks.append(block("callout", note, icon={"type": "emoji", "emoji": "ℹ️"}, color="gray_background"))
    sections = [("What it does", answer.get("what_it_does")), ("How it's built (best guess)", answer.get("how_its_built"))]
    for title, body in sections:
        if body:
            blocks += [block("heading_3", title), block("paragraph", str(body)[:1900])]
    steps = [s for s in answer.get("build_steps") or [] if str(s).strip()]
    if steps:
        blocks.append(block("heading_3", "Build it ourselves"))
        blocks += [block("numbered_list_item", str(s)[:1900]) for s in steps[:8]]
    for title, body in (("Where to use it", answer.get("use_it_for")), ("Watch out for", answer.get("watch_out"))):
        if body:
            blocks += [block("heading_3", title), block("paragraph", str(body)[:1900])]
    return blocks


def create_entry(notion, cfg: dict, source: dict, answer: dict, video_upload: str | None, cover_upload: str | None,
                 note: str = "") -> dict:
    subject = answer.get("subject") if answer.get("subject") in SUBJECT_NAME else "other"
    body = {"parent": {"database_id": cfg["database_id"]}, "icon": {"type": "emoji", "emoji": SUBJECT_ICON[subject]},
            "properties": properties(source, answer), "children": page_blocks(answer, video_upload, note)}
    if cover_upload:
        body["cover"] = {"type": "file_upload", "file_upload": {"id": cover_upload}}
    return notion.create_page(body)


# ---- The job ------------------------------------------------------------------------------------

def run_claude(ctx, folder: Path, label: str) -> dict:
    import playbook  # noqa: PLC0415 - playbook imports this module; it's loaded by the time this runs
    prompt = ("Watch the website feature described in FEATURE.md in this folder (read every frame listed there) "
              "and answer with its library entry, following the rules you were given. Work unattended: nobody can answer questions.")
    return playbook._run_claude(ctx, folder, prompt=prompt, rules=RULES, schema=SCHEMA, effort=EFFORT,
                                name=f"Website feature: {label}", key="feature", log_name="claude-site.log")


def save(ctx, source: dict, folder: Path, packet: dict, label: str) -> None:
    """Claude's entry, the clip and the cover into Notion, then site_done (or source_failed) to the function."""
    sid = source["id"]
    record = SAVED / f"{sid}.json"
    if record.exists():
        done = json.loads(record.read_text(encoding="utf-8"))
        ctx.log(f"site {sid}: already in Notion, reporting it again")
        ctx.engine.call("site_done", **done)
        return
    try:
        cfg = load_config()
    except SetupMissing as e:
        ctx.log(f"site {sid}: {e}")
        ctx.engine.call("source_failed", source_id=sid, error=str(e), code="setup", retryable=False)
        return
    write_feature_md(folder, source, packet)
    answer = run_claude(ctx, folder, label)
    (folder / "feature.json").write_text(json.dumps(answer, ensure_ascii=False, indent=1), encoding="utf-8")

    api = _notion()
    notion = api.Notion()
    limit = upload_limit(notion)
    video = Path(packet["video_file"]) if packet.get("kind") == "video" and packet.get("video_file") else None
    video_upload = cover_upload = None
    note = ""
    if video and video.exists():
        clip = fit_video(video, folder / "notion-clip.mp4", limit, float(answer.get("clip_start_s") or 0),
                         float(answer.get("clip_end_s") or 0), log=ctx.log)
        if clip:
            video_upload = upload_file(notion, clip, "video/mp4")
            full = float(packet.get("duration_s") or 0)
            kept = _probe(clip)["duration"]
            if full and kept < full - 2:
                note = f"The clip here is {kept:.0f} s of the {full:.0f} s you sent (the part that shows the feature)."
        else:
            note = "The video couldn't be added here (too big or unreadable for Notion); the original is in your Telegram chat."
        t = frame_time(answer.get("cover_frame"))
        frames = packet.get("frames") or []
        if t is None and frames:
            t = float(frames[len(frames) // 2]["t"])
        cover = grab_cover(video, t or 0.0, folder / "cover.jpg") if t is not None else None
        if cover and cover.stat().st_size <= limit:
            try:
                cover_upload = upload_file(notion, cover, "image/jpeg")
            except api.NotionError as e:  # the entry is worth more than its cover
                ctx.log(f"site {sid}: cover upload failed: {e}")
    try:
        page = create_entry(notion, cfg, source, answer, video_upload, cover_upload, note)
    except api.NotionError as e:
        if not cover_upload:
            raise
        ctx.log(f"site {sid}: page with a cover refused ({e}); trying without it")
        page = create_entry(notion, cfg, source, answer, video_upload, None, note)
    subject = SUBJECT_NAME.get(answer.get("subject"), "Other")
    if answer.get("subject") == "other" and answer.get("other_subject"):
        subject = f"Other: {answer['other_subject']}"
    done = {"source_id": sid, "notion_url": page.get("url") or "", "title": answer.get("feature") or "", "subject": subject,
            "summary": answer.get("summary") or "", "creator": answer.get("site_name") or "", "duration_s": packet.get("duration_s")}
    SAVED.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(done, ensure_ascii=False), encoding="utf-8")
    ctx.engine.call("site_done", **done)
    ctx.log(f"site {sid} saved: {answer.get('feature')} [{subject}] {'with' if video_upload else 'without'} video")
