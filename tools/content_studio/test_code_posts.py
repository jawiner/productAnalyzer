"""Offline checks for the studio that draws Mashtech and Castly posts in code (code_posts.py).

    python -X utf8 tools/content_studio/test_code_posts.py
"""
from __future__ import annotations

import json
import shutil
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import code_posts  # noqa: E402

passed = failed = 0


def check(label: str, ok: bool, got=None) -> None:
    global passed, failed
    if ok:
        passed += 1
    else:
        failed += 1
        print(f"FAIL {label}" + (f": {got!r}" if got is not None else ""))


def jpeg(width: int, height: int) -> bytes:
    """A minimal JPEG header with a frame (SOF0) of the given size: enough for jpeg_size()."""
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + b"\xff\xe0" + struct.pack(">H", 4) + b"\x00\x00" + sof + b"\xff\xd9"


TMP = Path(tempfile.mkdtemp(prefix="code-posts-test-"))
try:
    # ---- Which studios the PC offers
    switch = TMP / "switch.json"
    check("no switch file: LifeMaxer's studio only", code_posts.studios(switch) == ["reelkit"])
    switch.write_text('{"code_posts": true}', encoding="utf-8")
    check("switched on: both studios", code_posts.studios(switch) == ["reelkit", "code_posts"])
    switch.write_text("{not json", encoding="utf-8")
    check("a broken switch file counts as off", code_posts.studios(switch) == ["reelkit"])

    # ---- Jobs and formats
    job = {
        "video": {"id": "v-1", "version": 1},
        "idea": {"title": "Why a site must load fast", "hook_line": "שלוש שניות", "beats": [{"say": "a", "show": "b"}], "format": "carousel"},
        "brand": {"name": "Mashtech", "handle": "@mashtech_il", "studio": "code_posts", "language": "he", "voice": "Warm voice.", "format_notes": "Drawn in code."},
        "format": "carousel",
        "learnings": ["Open on the payoff"],
    }
    check("a Mashtech job is a post drawn in code", code_posts.is_code_post(job))
    check("a LifeMaxer job isn't", not code_posts.is_code_post({"brand": {"studio": "reelkit"}}))
    check("the job's format wins", code_posts.format_of(job) == "carousel")
    check("an unknown format falls back to a reel", code_posts.format_of({"format": "podcast", "idea": {}}) == "reel")

    # ---- Projects
    template = TMP / "template"
    template.mkdir()
    (template / "slides.html").write_text("<section class=slide></section>", encoding="utf-8")
    (template / "render_slides.mjs").write_text("// shooter", encoding="utf-8")
    root = TMP / "posts"
    project = code_posts.prepare(job, root=root, carousel=template)
    check("a carousel project starts from the template", (project / "slides.html").exists() and (project / "render_slides.mjs").exists(), project)
    check("in the brand's own folder", project.parent.name == "mashtech", project)
    check("with an out/ folder", (project / "out").is_dir())
    second = code_posts.prepare(job, root=root, carousel=template)
    check("the same title the same day gets its own folder", second != project and second.name.endswith("-2"), second.name)

    kit = TMP / "kit"
    for part in ("src/starter", "public/starter", "tools", "node_modules/remotion"):
        (kit / part).mkdir(parents=True)
    (kit / "package.json").write_text("{}", encoding="utf-8")
    (kit / "src/starter/film.json").write_text("{}", encoding="utf-8")
    reel_job = {**job, "format": "reel", "idea": {**job["idea"], "format": "reel", "title": "A reel"}}
    reel = code_posts.prepare(reel_job, root=root, kit=kit)
    check("a reel project copies the kit's starter", (reel / "src/starter/film.json").exists() and (reel / "package.json").exists())
    check("and links node_modules instead of copying it", (reel / "node_modules" / "remotion").exists())

    # A change request: the previous version's files move to backup/, the same folder is used.
    (project / "out" / "slides").mkdir()
    (project / "out" / "slides" / "01.jpg").write_bytes(jpeg(1080, 1350))
    (project / "out" / "caption.txt").write_text("old", encoding="utf-8")
    change = {**job, "video": {"id": "v-2", "version": 2, "change_request": "Bigger title"},
              "previous": {"project_dir": str(project), "version": 1, "caption": "old"}}
    again = code_posts.prepare(change, root=root, carousel=template)
    check("a change reuses the previous folder", again == project)
    check("and keeps the old slides in backup/v1", (project / "backup/v1/slides/01.jpg").exists() and not (project / "out/slides").exists())

    # ---- The brief
    kits = TMP / "kits.json"
    kits.write_text(json.dumps({"Mashtech": {"look": "Ink and mint.", "assets": ["C:/assets"], "end": "WhatsApp.", "never": ["LeadFlow"]}}), encoding="utf-8")
    real = code_posts.BRANDS_FILE
    code_posts.BRANDS_FILE = kits
    try:
        code_posts.write_brief(project, change)
    finally:
        code_posts.BRANDS_FILE = real
    brief = (project / "BRIEF.md").read_text(encoding="utf-8")
    check("the brief names the format", "Format: **carousel**" in brief)
    check("the video id (a retry finds its folder by it)", "Video id: v-2" in brief)
    check("the change request in full", "THIS IS A CHANGE REQUEST" in brief and "> Bigger title" in brief)
    check("the brand's look, pictures and ending", "Ink and mint." in brief and "`C:/assets`" in brief and "WhatsApp." in brief)
    check("the words it must never write", "## Never write" in brief and "- LeadFlow" in brief)
    check("what the numbers taught", "- Open on the payoff" in brief)

    # ---- The checks before upload
    shutil.rmtree(project / "out")
    (project / "out" / "slides").mkdir(parents=True)
    for n in range(1, 4):
        (project / "out" / "slides" / f"{n:02d}.jpg").write_bytes(jpeg(1080, 1350))
    (project / "out" / "caption.txt").write_text("שלוש שניות.\n\n#אתרים #עסקים #מהירות", encoding="utf-8")
    info, problems = code_posts.check(project, "carousel", "Mashtech", kit={"never": ["LeadFlow"]})
    check("three right-sized slides and a caption pass", problems == [] and info["slides"] == 3, problems)
    check("jpeg_size reads the frame header", code_posts.jpeg_size(project / "out/slides/01.jpg") == (1080, 1350))
    (project / "out" / "slides" / "04.jpg").write_bytes(jpeg(1080, 1080))
    _, problems = code_posts.check(project, "carousel", "Mashtech", kit={"never": []})
    check("a square slide is refused", any("04.jpg is 1080x1080" in p for p in problems), problems)
    (project / "out" / "slides" / "04.jpg").unlink()
    (project / "out" / "caption.txt").write_text("הפרויקט הראשון חינם!", encoding="utf-8")
    _, problems = code_posts.check(project, "carousel", "Castly", kit={"never": ["הפרויקט הראשון חינם"]})
    check("a caption with a banned phrase is refused", any("never says" in p for p in problems), problems)
    _, problems = code_posts.check(reel, "reel", "Mashtech", kit={"never": []})
    check("a reel without its files is refused", "out/final.mp4 is missing" in problems and any("caption" in p for p in problems), problems)
    fake = lambda path: {"width": 1080, "height": 1920, "audio": True, "duration": 28.4}  # noqa: E731
    for name in ("final.mp4", "review.mp4"):
        (reel / "out" / name).write_bytes(b"x")
    (reel / "out" / "caption.txt").write_text("שורה", encoding="utf-8")
    info, problems = code_posts.check(reel, "reel", "Mashtech", ffprobe=fake, kit={"never": []})
    check("a finished reel passes with its length", problems == [] and info["duration_s"] == 28.4, problems)
    silent = lambda path: {"width": 1080, "height": 1920, "audio": False, "duration": 28.4}  # noqa: E731
    _, problems = code_posts.check(reel, "reel", "Mashtech", ffprobe=silent, kit={"never": []})
    check("a reel with no sound is refused", "final.mp4 has no sound" in problems, problems)

    # ---- The real brand kits on this PC
    for name in ("Mashtech", "Castly"):
        k = code_posts.brand_kit(name)
        check(f"{name} has a kit with a look and an ending", bool(k.get("look")) and bool(k.get("end")), k)
    check("Castly never promises a free first project", "הפרויקט הראשון חינם" in code_posts.brand_kit("Castly").get("never", []))
finally:
    shutil.rmtree(TMP, ignore_errors=True)

print(f"{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
