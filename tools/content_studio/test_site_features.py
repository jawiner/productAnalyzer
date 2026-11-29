"""Offline checks of the Website features path (/site on the video bot). Calls no server and no Notion.

    python tools/content_studio/test_site_features.py

Uses ffmpeg (as the worker does) to make small test clips and shrink them under a limit.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import types
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import playbook  # noqa: E402
import site_features as sf  # noqa: E402
import study_prep  # noqa: E402

passed = failed = 0


def check(label: str, ok: bool, got=None) -> None:
    global passed, failed
    if ok:
        passed += 1
    else:
        failed += 1
        print(f"FAIL  {label}" + (f"  (got {got!r})" if got is not None else ""))


TMP = Path(tempfile.mkdtemp(prefix="site-features-test-"))
sf.SAVED = TMP / "site_pages"

# ---- Frames, subjects, the schema --------------------------------------------------------------

t = study_prep.even_frame_times(20.0)
check("even frames: 36 over a 20 s clip", len(t) == 36, len(t))
check("even frames: spread to the end", t[0] < 0.5 and t[-1] > 19.0, (t[0], t[-1]))
check("even frames: at least 0.5 s apart on a short clip", study_prep.even_frame_times(6.0)[1] - study_prep.even_frame_times(6.0)[0] >= 0.5)
check("even frames: a still has one", study_prep.even_frame_times(0) == [0.0])
check("frame names give their time", sf.frame_time("frames/t001250.png") == 12.5 and sf.frame_time("cover.jpg") is None)
keys = [k for k, *_ in sf.SUBJECTS]
check("schema subjects = the table's subjects", sf.SCHEMA["properties"]["subject"]["enum"] == keys)
check("subjects are unique and end with Other", len(set(keys)) == len(keys) and keys[-1] == "other")
import setup_site_features  # noqa: E402
columns = set(setup_site_features.database_schema())
written = set(sf.properties({"id": "x", "kind": "file"}, {"subject": "hero"}))
check("every column written is in the table", written <= columns, written - columns)
rules = sf.RULES.read_text(encoding="utf-8")
check("the rules cover every field", all(k in rules for k in sf.SCHEMA["required"]), [k for k in sf.SCHEMA["required"] if k not in rules])

# ---- How much of a clip fits -------------------------------------------------------------------

LIMIT = 5 * 1024 * 1024
p = sf.encode_plan(30, 886, 1920, LIMIT, True)
check("30 s phone clip: 720 wide, all of it", p["width"] == 720 and p["keep_s"] == 30 and p["height"] % 2 == 0, p)
p = sf.encode_plan(120, 886, 1920, LIMIT, True)
check("2 min: smaller picture, all of it", p["width"] == 360 and p["keep_s"] == 120, p)
p = sf.encode_plan(600, 1920, 1080, LIMIT, False)
check("10 min: fewer seconds, never mush", p["video_kbps"] == sf.MIN_VIDEO_KBPS and 150 < p["keep_s"] < 260 and p["height"] == 360, p)
p = sf.encode_plan(10, 640, 360, 50 * 1024 * 1024, True)
check("never upscaled, rate capped", p["height"] == 360 and p["video_kbps"] <= 2500, p)
check("short clip kept whole", sf.clip_range(40, 10, 20) == (0.0, 40))
check("long clip: the stretch Claude picked, a second each side", sf.clip_range(200, 30, 50) == (29.0, 51.0))
check("long clip: a nonsense range keeps it all", sf.clip_range(200, 50, 30) == (0.0, 200) and sf.clip_range(200, 0, 1) == (0.0, 200))

# ---- Notion columns and the page ---------------------------------------------------------------

answer = {
    "feature": "Menu that shrinks into a pill", "subject": "navigation", "other_subject": "ignored", "site_name": "Studio X",
    "site_url": "https://studiox.example", "seen_on": "phone", "summary": "s", "what_it_does": "It shrinks.",
    "how_its_built": "Probably CSS.", "build_steps": ["One", "Two", " "], "built_with": ["CSS", "CSS", "Magic"],
    "use_it_for": "Restaurants", "watch_out": "Phones", "tags": ["sticky", "Sticky", "a,b"], "cover_frame": "frames/t000500.png",
    "clip_start_s": 0, "clip_end_s": 0,
}
src = {"id": "s1", "kind": "file", "url": None, "note": "love this", "created_at": "2026-11-29T10:00:00Z"}
props = sf.properties(src, answer)
check("columns: name, subject, seen on", props[sf.P_NAME]["title"][0]["text"]["content"] == answer["feature"]
      and props[sf.P_SUBJECT]["select"]["name"] == "Navigation and menus" and props[sf.P_SEEN]["select"]["name"] == "Phone")
check("columns: other subject only for Other", props[sf.P_OTHER]["rich_text"] == [])
check("columns: known techniques once", props[sf.P_TECH]["multi_select"] == [{"name": "CSS"}], props[sf.P_TECH])
check("columns: tags once, no commas", [t["name"] for t in props[sf.P_TAGS]["multi_select"]] == ["sticky", "a b"], props[sf.P_TAGS])
check("columns: a file has no source link, the site link is kept", props[sf.P_SOURCE]["url"] is None and props[sf.P_SITE_LINK]["url"] == "https://studiox.example")
check("columns: sent date and note", props[sf.P_SENT]["date"]["start"] == "2026-11-29" and props[sf.P_NOTE]["rich_text"][0]["text"]["content"] == "love this")
odd = sf.properties({**src, "kind": "link", "url": "https://www.instagram.com/reel/C1/"},
                    {**answer, "subject": "weird", "site_url": "studiox dot com", "other_subject": "Maps"})
check("columns: an unknown subject is Other; a non-link isn't a link", odd[sf.P_SUBJECT]["select"]["name"] == "Other"
      and odd[sf.P_SITE_LINK]["url"] is None and odd[sf.P_SOURCE]["url"] == "https://www.instagram.com/reel/C1/")
blocks = sf.page_blocks(answer, "up-1", "")
check("page: the clip first", blocks[0]["type"] == "video" and blocks[0]["video"]["file_upload"]["id"] == "up-1")
check("page: steps numbered, blanks dropped", sum(b["type"] == "numbered_list_item" for b in blocks) == 2)
check("page: no clip, a note instead", sf.page_blocks(answer, None, "No video")[0]["type"] == "callout")

folder = TMP / "study"
folder.mkdir()
packet = {"kind": "video", "duration_s": 12.0, "size": [720, 1560], "frames": [{"t": 0.17, "file": "frames/t000017.png"}]}
sf.write_feature_md(folder, src, packet)
md = (folder / "FEATURE.md").read_text(encoding="utf-8")
check("FEATURE.md: note, frames, phone hint, subjects", "love this" in md and "frames/t000017.png" in md and "likely a phone" in md
      and "- navigation: Navigation and menus" in md)

# ---- The clip itself (ffmpeg) -------------------------------------------------------------------

if shutil.which("ffmpeg"):
    raw = TMP / "raw.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=720x1560:rate=60:duration=12",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=12", "-c:v", "libx264", "-crf", "8", "-c:a", "aac", "-shortest",
                    str(raw)], check=True, capture_output=True)
    small = sf.fit_video(raw, TMP / "small.mp4", 600_000, log=lambda m: None)
    info = sf._probe(small) if small else {}
    check("fit: under the limit", small is not None and small.stat().st_size <= 600_000, small and small.stat().st_size)
    check("fit: same shape, 30 fps at most, sound kept", info.get("height", 0) > info.get("width", 0) and info.get("fps", 99) <= 30.5
          and info.get("has_audio"), info)
    long = TMP / "long.mp4"
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=90",
                    "-c:v", "libx264", "-preset", "ultrafast", str(long)], check=True, capture_output=True)
    cut = sf.fit_video(long, TMP / "cut.mp4", LIMIT, 40, 50, log=lambda m: None)
    check("fit: a long recording keeps the picked stretch", cut is not None and 11 <= sf._probe(cut)["duration"] <= 12.5,
          cut and sf._probe(cut)["duration"])
    cover = sf.grab_cover(raw, 5.0, TMP / "cover.jpg")
    check("cover: a JPEG still", cover is not None and cover.read_bytes()[:2] == b"\xff\xd8")
else:
    print("(ffmpeg not found: clip checks skipped)")

# ---- save(): what the function hears --------------------------------------------------------------


class FakeEngine:
    def __init__(self):
        self.calls = []

    def call(self, action, **body):
        self.calls.append((action, body))
        return {"ok": True}


def ctx_with(engine):
    return types.SimpleNamespace(engine=engine, log=lambda m: None, claude="claude", child_env={})


real = {n: getattr(sf, n) for n in ("load_config", "run_claude", "_notion", "upload_limit", "upload_file", "fit_video", "grab_cover", "_probe")}
engine = FakeEngine()
sf.CONFIG = TMP / "missing.json"
sf.save(ctx_with(engine), {**src, "id": "s-setup"}, folder, packet, "x")
check("no table yet: fails once, says how to set it up", engine.calls and engine.calls[0][0] == "source_failed"
      and engine.calls[0][1]["retryable"] is False and "setup_site_features" in engine.calls[0][1]["error"], engine.calls)


class FakeNotion:
    pages = []

    def __init__(self):
        pass

    def create_page(self, body):
        if "cover" in body and FakeNotion.refuse_cover:
            raise FakeApi.NotionError("cover refused")
        FakeNotion.pages.append(body)
        return {"url": "https://www.notion.so/Menu-123"}


FakeNotion.refuse_cover = True
FakeApi = types.SimpleNamespace(Notion=FakeNotion, NotionError=type("NotionError", (RuntimeError,), {}), block=real["_notion"]().block)
uploads = []
sf.load_config = lambda: {"database_id": "db-1"}
sf.run_claude = lambda ctx, folder, label: answer
sf._notion = lambda: FakeApi
sf.upload_limit = lambda notion: LIMIT
sf.upload_file = lambda notion, path, kind: uploads.append(kind) or f"up-{len(uploads)}"
video = TMP / "in.mp4"
video.write_bytes(b"x")
sf.fit_video = lambda *a, **k: video
sf.grab_cover = lambda v, t, out: (out.write_bytes(b"\xff\xd8jpeg") and out)
sf._probe = lambda p: {"duration": 12.0}
engine = FakeEngine()
sf.save(ctx_with(engine), {**src, "id": "s-ok"}, folder, {**packet, "video_file": str(video)}, "x")
done = [b for a, b in engine.calls if a == "site_done"]
check("saved: clip and cover uploaded", uploads == ["video/mp4", "image/jpeg"], uploads)
check("saved: a refused cover still makes the page, without it", len(FakeNotion.pages) == 1 and "cover" not in FakeNotion.pages[0])
check("saved: site_done with the page, subject and name", done and done[0]["notion_url"] == "https://www.notion.so/Menu-123"
      and done[0]["subject"] == "Navigation and menus" and done[0]["title"] == answer["feature"], done)
check("saved: Claude's answer kept in the folder", json.loads((folder / "feature.json").read_text(encoding="utf-8"))["subject"] == "navigation")
engine = FakeEngine()
sf.save(ctx_with(engine), {**src, "id": "s-ok"}, folder, packet, "x")
check("a retry after the page was made reports the same page, no second one",
      [a for a, _ in engine.calls] == ["site_done"] and len(FakeNotion.pages) == 1, engine.calls)
for name, fn in real.items():
    setattr(sf, name, fn)

# ---- playbook.study_next sends /site sources here --------------------------------------------------

seen = {}
orig = (playbook.gather, playbook.site_features.save, playbook.media_turn.holder, playbook.STUDIES)
playbook.STUDIES = TMP / "studies"
playbook.media_turn.holder = lambda: None
playbook.gather = lambda ctx, source, folder: {"kind": "video", "frames": []}
playbook.site_features.save = lambda ctx, source, folder, packet, label: seen.update(source=source["id"])


class QueueEngine(FakeEngine):
    def call(self, action, **body):
        super().call(action, **body)
        if action == "claim_source":
            return {"source": {"id": "abc12345-site", "kind": "file", "purpose": "site", "file_name": "rec.mp4"}, "playbook": []}
        return {"ok": True}


engine = QueueEngine()
check("study_next: a /site source goes to site_features", playbook.study_next(ctx_with(engine)) and seen.get("source") == "abc12345-site")
check("study_next: no lessons reported for it", not [a for a, _ in engine.calls if a == "source_done"], engine.calls)
playbook.gather, playbook.site_features.save, playbook.media_turn.holder, playbook.STUDIES = orig

# The prep asks for even frames only for /site.
args_seen = []
orig_prep = playbook._run_prep
playbook._run_prep = lambda args, folder, offline: args_seen.append(args) or {"kind": "video"}
for purpose in ("site", "playbook"):
    playbook.gather(ctx_with(FakeEngine()), {"id": "x", "kind": "link", "url": "https://youtu.be/q", "purpose": purpose}, TMP)
playbook._run_prep = orig_prep
check("prep: --even for /site only", "--even" in args_seen[0] and "--even" not in args_seen[1], args_seen)

shutil.rmtree(TMP, ignore_errors=True)
print(f"site features: {passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
