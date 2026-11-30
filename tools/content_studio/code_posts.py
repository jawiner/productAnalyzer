"""The video PC's studio for brands drawn in code (Mashtech, Castly).

USER 2026-11-30 ("start phase 2"): the PC makes three formats for these brands' ideas: carousels,
reels with music (no voice) and voiced reels. The idea comes approved from Telegram with its format;
this module prepares the project folder, writes BRIEF.md, checks what the run delivered and says what
to upload. worker.py runs Claude with rules_code_posts.md and does the uploading.

    carousel     4-6 slides as HTML in the brand's look, shot at 1080x1350 (templates/carousel)
    reel         the code-drawn reel kit's starter film (internal/code-drawn-product-reels), music only
    voiced_reel  the same film with a Gemini voice (kit_voice.py loads the key; free tier = 10 a day)

Whether the PC takes these jobs at all is studio_switch.json ({"code_posts": true}); until it says so,
the PC claims LifeMaxer's videos only.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import shutil
import struct
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent / ".tmp" / "content_studio" / "posts"
KIT = Path("C:/Users/97254/wat-framework/internal/code-drawn-product-reels")
CAROUSEL_TEMPLATE = HERE / "templates" / "carousel"
RULES = HERE / "rules_code_posts.md"
BRANDS_FILE = HERE / "code_posts_brands.json"
SWITCH = HERE / "studio_switch.json"
FORMATS = ("carousel", "reel", "voiced_reel")
# What a reel project copies from the kit (node_modules is linked, not copied: it's hundreds of MB).
KIT_PARTS = ("package.json", "package-lock.json", "remotion.config.ts", "tsconfig.json", "src", "public", "tools")
SLIDE_SIZE = (1080, 1350)


def studios(switch: Path = SWITCH) -> list[str]:
    """The studios this PC offers when it claims a job."""
    try:
        on = bool(json.loads(switch.read_text(encoding="utf-8")).get("code_posts"))
    except (OSError, ValueError):
        on = False
    return ["reelkit", "code_posts"] if on else ["reelkit"]


def is_code_post(job: dict) -> bool:
    return (job.get("brand") or {}).get("studio") == "code_posts"


def format_of(job: dict) -> str:
    fmt = job.get("format") or (job.get("idea") or {}).get("format")
    return fmt if fmt in FORMATS else "reel"


def brand_kit(name: str, path: Path | None = None) -> dict:
    try:
        kits = json.loads((path or BRANDS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return kits.get(name) or {}


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")
    return s[:40] or "post"


def _link(dst: Path, src: Path) -> None:
    """A directory junction (no admin rights needed on Windows)."""
    subprocess.run(["cmd", "/c", "mklink", "/J", str(dst), str(src)], check=True, capture_output=True)


def prepare(job: dict, root: Path = ROOT, kit: Path = KIT, carousel: Path = CAROUSEL_TEMPLATE) -> Path:
    """A fresh project for the job's format, or the previous version's for a change request."""
    video, idea, brand = job["video"], job["idea"], job["brand"]
    previous = job.get("previous") or {}
    prev_dir = Path(previous["project_dir"]) if previous.get("project_dir") else None
    if video.get("version", 1) > 1 and prev_dir and prev_dir.exists():
        keep = prev_dir / "backup" / f"v{previous.get('version', video['version'] - 1)}"
        keep.mkdir(parents=True, exist_ok=True)
        out = prev_dir / "out"
        if out.exists():
            for item in out.iterdir():
                if item.name == "claude-run.log" or item.is_file() or item.name == "slides":
                    target = keep / item.name
                    if target.exists():
                        shutil.rmtree(target) if target.is_dir() else target.unlink()
                    shutil.move(str(item), str(target))
        return prev_dir
    base = root / _slug(brand.get("name"))
    base.mkdir(parents=True, exist_ok=True)
    stem = f"{dt.date.today():%Y-%m-%d}-{_slug(idea.get('title'))}"
    project, n = base / stem, 2
    while project.exists():
        project, n = base / f"{stem}-{n}", n + 1
    fmt = format_of(job)
    if fmt == "carousel":
        shutil.copytree(carousel, project)
    else:
        project.mkdir(parents=True)
        for part in KIT_PARTS:
            src = kit / part
            if src.is_dir():
                shutil.copytree(src, project / part)
            elif src.exists():
                shutil.copy2(src, project / part)
        _link(project / "node_modules", kit / "node_modules")
    (project / "out").mkdir(exist_ok=True)
    return project


def write_brief(project: Path, job: dict) -> None:
    video, idea, brand = job["video"], job["idea"], job["brand"]
    fmt = format_of(job)
    kit = brand_kit(brand.get("name", ""))
    previous = job.get("previous") or {}
    names = {"carousel": "a CAROUSEL (4-6 slides)", "reel": "a REEL WITH MUSIC, NO VOICE", "voiced_reel": "a VOICED REEL"}
    parts = [
        f"# Post brief: {idea['title']}",
        "",
        f"Brand: **{brand['name']}** {brand.get('handle') or ''}  ",
        f"Format: **{fmt}**: make {names[fmt]}.  ",
        f"Language: {'Hebrew' if brand.get('language') == 'he' else 'English'}  ",
        f"Version: {video.get('version', 1)}  ",
        f"Video id: {video['id']}",
        "",
    ]
    if video.get("change_request"):
        parts += [
            "## THIS IS A CHANGE REQUEST",
            "",
            "The owner saw the previous version and asked for this change. Edit the existing project in this",
            "folder and change only what they asked (a redesign when they ask for one). The previous files are",
            "in `backup/`. The owner's words, in full:",
            "",
            *[f"> {line}" for line in str(video["change_request"]).splitlines()],
            "",
            f"Previous caption:\n\n```\n{previous.get('caption') or ''}\n```",
            "",
        ]
    parts += [
        "## The idea the owner approved",
        "",
        "```json",
        json.dumps({k: idea.get(k) for k in ("title", "pillar", "hook_line", "on_screen_hook", "concept", "beats", "facts", "caption_seed", "why")},
                   ensure_ascii=False, indent=2),
        "```",
        "",
    ]
    if idea.get("owner_text"):
        parts += [
            "## The owner wrote this idea themselves",
            "",
            "Where the write-up above differs from their words, follow their words, within the brand's rules.",
            "",
            *[f"> {line}" for line in str(idea["owner_text"]).splitlines()],
            "",
        ]
    parts += [
        "## The brand (voice, rules, off-limits)",
        "",
        brand.get("voice") or "",
        "",
        "## How it looks",
        "",
        kit.get("look") or brand.get("format_notes") or "",
        "",
        brand.get("format_notes") or "",
        "",
    ]
    if kit.get("assets"):
        parts += ["Real pictures and screens you may use (read only; copy what you use into this folder):", ""]
        parts += [f"- `{p}`" for p in kit["assets"]] + [""]
    if kit.get("examples"):
        parts += ["Finished posts in this look, to match (read only):", ""] + [f"- `{p}`" for p in kit["examples"]] + [""]
    if kit.get("end"):
        parts += ["## The ending", "", kit["end"], ""]
    if kit.get("never"):
        parts += ["## Never write (the check refuses the post)", ""] + [f"- {w}" for w in kit["never"]] + [""]
    if job.get("learnings"):
        parts += ["## What the numbers taught us (apply it)", ""] + [f"- {t}" for t in job["learnings"]] + [""]
    (project / "BRIEF.md").write_text("\n".join(parts), encoding="utf-8")


def jpeg_size(path: Path) -> tuple[int, int] | None:
    """Width and height from a JPEG's frame header (no image library needed)."""
    data = path.read_bytes()
    if data[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        length = struct.unpack(">H", data[i + 2:i + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2):
            height, width = struct.unpack(">HH", data[i + 5:i + 9])
            return width, height
        i += 2 + length
    return None


def slides(project: Path) -> list[Path]:
    return sorted((project / "out" / "slides").glob("*.jpg"))


def check(project: Path, fmt: str, brand_name: str, ffprobe=None, kit: dict | None = None) -> tuple[dict, list[str]]:
    """What the run delivered, and what's wrong with it (an empty list = ready to upload)."""
    out = project / "out"
    problems: list[str] = []
    info: dict = {}
    if fmt == "carousel":
        files = slides(project)
        if not 2 <= len(files) <= 10:
            problems.append(f"out/slides/ has {len(files)} slides (2 to 10 wanted)")
        for f in files:
            size = jpeg_size(f)
            if size != SLIDE_SIZE:
                problems.append(f"{f.name} is {size[0]}x{size[1] if size else '?'} not 1080x1350" if size else f"{f.name} isn't a JPEG")
            elif f.stat().st_size > 8 * 1024 * 1024:
                problems.append(f"{f.name} is over 8 MB")
        info["slides"] = len(files)
    else:
        for name in ("final.mp4", "review.mp4"):
            if not (out / name).exists():
                problems.append(f"out/{name} is missing")
        if (out / "final.mp4").exists() and ffprobe:
            meta = ffprobe(out / "final.mp4")
            if (meta.get("width"), meta.get("height")) != (1080, 1920):
                problems.append(f"final.mp4 is {meta.get('width')}x{meta.get('height')}, not 1080x1920")
            if not meta.get("audio"):
                problems.append("final.mp4 has no sound")
            if not 5 <= meta.get("duration", 0) <= 90:
                problems.append(f"final.mp4 is {meta.get('duration', 0):.1f} s long")
            info["duration_s"] = round(meta.get("duration", 0), 2)
    caption = (out / "caption.txt").read_text(encoding="utf-8").strip() if (out / "caption.txt").exists() else ""
    if not caption:
        problems.append("out/caption.txt is missing or empty")
    for word in (kit if kit is not None else brand_kit(brand_name)).get("never", []):
        if word and word.lower() in caption.lower():
            problems.append(f'the caption says "{word}", which this brand never says')
    info["caption"] = caption
    return info, problems
