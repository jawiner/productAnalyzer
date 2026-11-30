"""Content studio worker: makes the videos the owner approved on Telegram.

Runs on the video PC from Task Scheduler every 2 minutes, up to two videos at once (see setup_schedule.ps1):
  1. asks the content-engine function for the next approved idea (or change request)
  2. builds a Reelkit project for it (a copy of the template, or the previous version's
     project for a change), writes BRIEF.md
  3. runs Claude Code headless in that folder to script, voice, animate, render and check it
  4. uploads final.mp4 (posting), review.mp4 (Telegram) and cover.jpg, and reports back;
     the function sends the video to Telegram for approval.

Only the standard library. Config in tools/content_studio/.env (never committed):
  CONTENT_ENGINE_URL=https://<project>.supabase.co/functions/v1/content-engine
  CONTENT_WORKER_SECRET=<the content_worker_secret row>
  CONTENT_VIDEO_ROOT=C:/Users/97254/lifemaxing-independent/marketing/video/daily   (optional)

Usage:
  python worker.py --once        one pass (what the scheduled task runs)
  python worker.py --check       check the config and the connection, take no job
  python worker.py --check --name-bots   also name the bots Mashtech Leads / Studio / Inbox (once)
  python worker.py --playbook    only write the video playbook skill from the CRM

Each pass also keeps the video playbook in step (playbook.py): it writes the lessons the owner
added into ~/.claude/skills/video-playbook, and when no video is waiting it studies the next
marketing video, post or text the owner sent to learn from.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

import code_posts
import media_turn
import playbook
import proc_job

HERE = Path(__file__).resolve().parent
STATE = HERE.parent.parent / ".tmp" / "content_studio"
# Two videos can be made side by side (USER 2026-11-19: "make both videos side by side"): Claude's build
# (~25 min) barely uses the CPU, so the second video doesn't wait for the first. Each pass takes a free
# slot; a pass that finds both taken only does playbook work. Studies and remakes have their own lock.
VIDEO_SLOTS = [STATE / "worker.lock", STATE / "worker-2.lock"]
PLAYBOOK_LOCK = STATE / "playbook.lock"
LOG = STATE / "worker.log"
TEMPLATE = HERE / "template"
RULES = HERE / "rules.md"
DEFAULT_ROOT = Path("C:/Users/97254/lifemaxing-independent/marketing/video/daily")
MODEL = "claude-opus-5-5"
EFFORT = "high"
CLAUDE_TIMEOUT_S = 150 * 60
BASH_CAP_MS = 120 * 60 * 1000   # one Bash command's limit in the run: a render plus a wait for the other one
LOW_MEMORY_GB = 3.0   # a render starting with less swaps to disk (2026-11-19: 0.8 s a frame became 3-7 s)
# 2026-11-22: two videos started together with 1-2 GB free; the PC swapped so hard that `ls` took 10 min
# and trimming the voice took 124, and every run hit the time limit, three times each. So a video starts
# only with START_MIN_GB available, and a second one beside it only with SECOND_VIDEO_MIN_GB.
START_MIN_GB = 3.0
SECOND_VIDEO_MIN_GB = 8.0
MEMORY_WAIT_S = 30 * 60    # a claimed video waits this long for memory, then goes back to the queue
MEMORY_POLL_S = 60
MEMORY_NOTE = STATE / "memory-wait.json"   # when the "waiting for memory" lines were last logged / sent
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

RESULT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["status", "summary", "error", "playbook_used"],
    "properties": {
        "status": {"type": "string", "enum": ["done", "failed"]},
        "summary": {"type": "string"},
        "error": {"type": "string"},
        # The video-playbook lesson numbers this video applied (the CRM counts them per lesson).
        "playbook_used": {"type": "array", "items": {"type": "integer"}},
    },
}


# ---- Small helpers ---------------------------------------------------------------------------

def log(message: str) -> None:
    STATE.mkdir(parents=True, exist_ok=True)
    line = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {message}"
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    if sys.stdout and not sys.stdout.closed:
        try:
            print(line)
        except Exception:
            pass


def load_env() -> dict:
    env = {}
    path = HERE / ".env"
    if path.exists():
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    for key in ("CONTENT_ENGINE_URL", "CONTENT_WORKER_SECRET", "CONTENT_VIDEO_ROOT", "CLAUDE_BIN"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    return env


class Engine:
    """Calls to the content-engine function. The secret only travels in a header."""

    def __init__(self, url: str, secret: str):
        self.url, self.secret = url, secret

    def call(self, action: str, **body) -> dict:
        data = json.dumps({"action": action, **body}).encode()
        req = urllib.request.Request(self.url, data=data, method="POST", headers={
            "Content-Type": "application/json", "x-content-worker": self.secret,
        })
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise RuntimeError(f"content-engine {action}: HTTP {e.code} {detail}") from None

    def download(self, action: str, path: Path, **body) -> None:
        """An action that answers with a file (a video the owner sent on Telegram)."""
        data = json.dumps({"action": action, **body}).encode()
        req = urllib.request.Request(self.url, data=data, method="POST", headers={
            "Content-Type": "application/json", "x-content-worker": self.secret,
        })
        try:
            with urllib.request.urlopen(req, timeout=300) as r, path.open("wb") as f:
                shutil.copyfileobj(r, f)
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:300]
            raise RuntimeError(f"content-engine {action}: HTTP {e.code} {detail}") from None

    def progress(self, video_id: str, note: str) -> None:
        try:
            self.call("progress", video_id=video_id, note=note)
        except Exception as e:  # progress is best effort
            log(f"progress failed: {e}")


def put_file(url: str, path: Path, content_type: str) -> None:
    req = urllib.request.Request(url, data=path.read_bytes(), method="PUT", headers={
        "Content-Type": content_type, "x-upsert": "true",
    })
    with urllib.request.urlopen(req, timeout=300) as r:
        if r.status >= 300:
            raise RuntimeError(f"upload of {path.name} failed: HTTP {r.status}")


def pid_alive(pid: int) -> bool:
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True,
                             creationflags=NO_WINDOW).stdout
        return str(pid) in out
    except Exception:
        return False


def take(lock: Path) -> bool:
    """Take a lock file for this process. A lock whose process has ended is taken over."""
    STATE.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                pid = int(lock.read_text().strip() or 0)
                age = time.time() - lock.stat().st_mtime
            except (ValueError, OSError):
                pid, age = 0, 0.0
            # No pid yet = another pass created it a moment ago and is about to write it.
            if (pid and pid_alive(pid)) or (not pid and age < 30):
                return False
            try:
                lock.unlink()
            except FileNotFoundError:
                pass
            continue
        with os.fdopen(fd, "w") as f:
            f.write(str(os.getpid()))
        return True
    return False


def release(lock: Path) -> None:
    try:
        if lock.read_text().strip() == str(os.getpid()):
            lock.unlink()
    except (FileNotFoundError, ValueError, OSError):
        pass


def take_video_slot() -> Path | None:
    return next((slot for slot in VIDEO_SLOTS if take(slot)), None)


def held(lock: Path) -> bool:
    """A lock whose process is still running."""
    try:
        pid = int(lock.read_text().strip() or 0)
    except (OSError, ValueError):
        return False
    return pid != os.getpid() and pid_alive(pid)


def video_running(mine: Path | None = None) -> bool:
    """Another pass of this worker is making a video right now."""
    return any(held(slot) for slot in VIDEO_SLOTS if slot != mine)


def note_due(key: str, every_s: int) -> bool:
    """True at most once per `every_s` for `key`, across passes (each pass is a new process)."""
    try:
        seen = json.loads(MEMORY_NOTE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    if time.time() - float(seen.get(key) or 0) < every_s:
        return False
    seen[key] = time.time()
    try:
        STATE.mkdir(parents=True, exist_ok=True)
        MEMORY_NOTE.write_text(json.dumps(seen), encoding="utf-8")
    except OSError:
        pass
    return True


class MemoryShort(RuntimeError):
    pass


def wait_for_memory(engine: "Engine", video_id: str, title: str, *, sleep=time.sleep, clock=time.time,
                    free=None) -> int:
    """Waits until START_MIN_GB is available; answers the seconds waited. Raises MemoryShort after
    MEMORY_WAIT_S, so the job goes back to the queue instead of crawling for the whole time limit."""
    free = free or media_turn.free_gb
    start = clock()
    gb = free()
    if gb >= START_MIN_GB:
        return 0
    log(f"job {video_id}: only {gb:.1f} GB of memory free (needs {START_MIN_GB:.0f}); waiting up to "
        f"{MEMORY_WAIT_S // 60} min")
    if note_due(f"told:{video_id}", 6 * 3600):
        try:  # the owner's Telegram: what's slow and what to close
            engine.call("low_memory", video_id=video_id, free_gb=round(gb, 1))
        except Exception as e:  # noqa: BLE001 - a missed note mustn't stop the video
            log(f"low-memory note failed: {e}")
    while gb < START_MIN_GB:
        waited = clock() - start
        if waited >= MEMORY_WAIT_S:
            raise MemoryShort(
                f"Not started: the PC had only {gb:.1f} GB of memory free for {int(waited // 60)} minutes (a video "
                f"needs about {START_MIN_GB:.0f}). Close Docker Desktop and the Claude or VS Code windows you "
                "aren't using; the PC tries again by itself.")
        engine.progress(video_id, f"Waiting for memory: {gb:.1f} GB free, needs {START_MIN_GB:.0f} GB")
        sleep(MEMORY_POLL_S)
        gb = free()
    waited = int(clock() - start)
    log(f"job {video_id}: {gb:.1f} GB free after {waited // 60} min; starting")
    return waited


def sweep_project(project: Path) -> int:
    """Stops processes left over from a run in this folder that the job couldn't hold (the Microsoft Store
    `python` starts outside it): anything whose command line names the project folder."""
    if os.name != "nt":
        return 0
    paths = {str(project), str(project).replace("\\", "/")}
    script = ("$ps = Get-CimInstance Win32_Process | Where-Object { $c = $_.CommandLine; $c -and ("
              + " -or ".join(f"$c.Contains('{p}')" for p in paths) + ") -and $_.ProcessId -ne $PID }; "
              "$ps | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; "
              "($ps | Measure-Object).Count")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, text=True, timeout=120, creationflags=NO_WINDOW).stdout
        return int((out or "0").strip().splitlines()[-1] or 0)
    except (OSError, ValueError, subprocess.TimeoutExpired, IndexError):
        return 0


def find_claude(env: dict) -> str:
    override = env.get("CLAUDE_BIN")
    if override and Path(override).exists():
        return override
    found = shutil.which("claude")
    if found:
        return found
    candidates = sorted(Path.home().glob(".vscode/extensions/anthropic.claude-code-*/resources/native-binary/claude.exe"),
                        key=lambda p: p.stat().st_mtime, reverse=True)
    candidates += [Path.home() / ".local" / "bin" / "claude.exe"]
    for c in candidates:
        if c.exists():
            return str(c)
    raise RuntimeError("Can't find the claude CLI (not on PATH, not in the VS Code extension).")


def child_env() -> dict:
    """Subscription auth only, and git push disabled for the run."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CONTENT_WORKER_SECRET", "CLAUDECODE")
           and not k.startswith("CLAUDE_CODE_")}
    prefixes = ["https://", "http://", "git@", "ssh://", "git://", "file://"]
    env["GIT_CONFIG_COUNT"] = str(len(prefixes))
    for i, prefix in enumerate(prefixes):
        env[f"GIT_CONFIG_KEY_{i}"] = "url.push-disabled-by-content-studio://blocked/.pushInsteadOf"
        env[f"GIT_CONFIG_VALUE_{i}"] = prefix
    env["PYTHONUTF8"] = "1"
    # A full render takes ~15 min. With Bash's default 10-min cap it went to the background and the run
    # stopped to wait for it (2026-11-19). A slow render (40-60 min) plus its wait for the other video's
    # render passed the next cap of an hour and was killed, so a command may now run for two hours.
    env["BASH_MAX_TIMEOUT_MS"] = str(BASH_CAP_MS)
    return env


def slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:40].strip("-") or "video"


def ffprobe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=width,height,codec_type",
                          "-of", "json", str(path)], capture_output=True, text=True, creationflags=NO_WINDOW)
    data = json.loads(out.stdout or "{}")
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    audio = any(s.get("codec_type") == "audio" for s in data.get("streams", []))
    return {"duration": float(data.get("format", {}).get("duration") or 0), "width": video.get("width"),
            "height": video.get("height"), "audio": audio}


# ---- The project ----------------------------------------------------------------------------

def retry_folder(job: dict) -> Path | None:
    """A retry of a run that stopped goes back to the folder that run used: a claim after the first, or the
    owner's "Try again" (which starts the count again), as long as the folder's brief is this video's.
    (2026-11-22: "Try again" made a new -2 folder and redid the script, voice and stills from scratch.)"""
    video = job["video"]
    folder = video.get("project_dir")
    if not folder:
        return None
    brief = Path(folder) / "BRIEF.md"
    try:
        mine = f"Video id: {video['id']}" in brief.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    if mine or int(video.get("attempts") or 1) > 1:
        return Path(folder)
    return None


SESSIONS = Path.home() / ".claude" / "projects"


def last_session(project: Path, sessions: Path | None = None) -> str | None:
    """The Claude session of the last run in this folder: from its JSON result in out/claude-run.log, or,
    when the run was stopped before it could answer (the time limit), from Claude's own session files."""
    log_file = project / "out" / "claude-run.log"
    if log_file.exists():
        for line in log_file.read_text(encoding="utf-8", errors="replace").splitlines()[::-1]:
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(data, dict) and data.get("session_id"):
                return str(data["session_id"])
    # Claude Code keeps each folder's sessions in ~/.claude/projects/<the path with every other character as ->.
    folder = (sessions or SESSIONS) / re.sub(r"[^A-Za-z0-9]", "-", str(project))
    try:
        newest = max(folder.glob("*.jsonl"), key=lambda p: p.stat().st_mtime)
    except (ValueError, OSError):
        return None
    return newest.stem if re.fullmatch(r"[0-9a-f-]{36}", newest.stem) else None


def unfinished(project: Path) -> bool:
    """The render is there but the deliverables aren't: the run stopped before its checks and exports."""
    out = project / "out"
    return (out / "video.mp4").exists() and not ((out / "final.mp4").exists() and (out / "review.mp4").exists())


def continue_prompt(reason: str) -> str:
    return ("This is the same video job, and the last run stopped before the video was finished"
            + (f" ({reason.strip()[:400]})" if reason.strip() else "") + ". Everything it made is still in this "
            "folder. Pick up where it stopped: look at out/ and finish the remaining steps; don't redo work that "
            "is done and checked (a finished out/video.mp4 still needs its lint, frame review and voice check). "
            "Run every command in the foreground and wait for it (Bash timeout up to 3600000 ms); never end your "
            "turn while a command is still running. Answer done only when all four deliverables are in out/ and "
            "pass their checks.")


def resume_note(project: Path) -> str:
    """The owner's instruction for the next retry (out/RESUME_NOTE.md), used once, e.g. "ship the render you
    have, don't render again" (USER 2026-11-19). Renamed after it's read so later retries don't repeat it."""
    note = project / "out" / "RESUME_NOTE.md"
    if not note.exists():
        return ""
    text = note.read_text(encoding="utf-8").strip()
    note.replace(note.with_name("RESUME_NOTE.used.md"))
    return f"\n\nThe owner's instruction for this run (it wins over the usual steps where they differ):\n{text}" if text else ""


def prepare_project(job: dict, root: Path) -> Path:
    video, idea = job["video"], job["idea"]
    again = retry_folder(job)
    if again:
        return again
    previous = job.get("previous") or {}
    prev_dir = Path(previous["project_dir"]) if previous.get("project_dir") else None
    if video.get("version", 1) > 1 and prev_dir and prev_dir.exists():
        project = prev_dir
        # Keep what the last version delivered, then work on the same project.
        keep = project / "backup" / f"v{previous.get('version', video['version'] - 1)}"
        keep.mkdir(parents=True, exist_ok=True)
        # claude-run.log too: a retry of this version must resume its own session, not the last version's.
        for name in ("final.mp4", "review.mp4", "cover.jpg", "caption.txt", "claude-run.log"):
            src = project / "out" / name
            if src.exists():
                shutil.copy2(src, keep / name)
                src.unlink()
        return project
    project = root / f"{dt.date.today():%Y-%m-%d}-{slug(idea['title'])}"
    n = 2
    while project.exists():
        project = root / f"{dt.date.today():%Y-%m-%d}-{slug(idea['title'])}-{n}"
        n += 1
    shutil.copytree(TEMPLATE, project)
    cfg = project / "reelkit.json"
    data = json.loads(cfg.read_text(encoding="utf-8"))
    data["name"] = project.name
    cfg.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return project


def write_brief(project: Path, job: dict) -> None:
    video, idea, brand = job["video"], job["idea"], job["brand"]
    previous = job.get("previous") or {}
    parts = [
        f"# Video brief: {idea['title']}",
        "",
        f"Brand: **{brand['name']}** {brand.get('handle') or ''}  ",
        f"Version: {video.get('version', 1)}  ",
        f"Video id: {video['id']}",
        "",
    ]
    if video.get("change_request"):
        parts += [
            "## THIS IS A CHANGE REQUEST",
            "",
            "The owner watched the previous version and asked for this change. Edit the existing project in this",
            "folder. For a small change, change only what they asked for and keep everything else as it was (use",
            "`reelkit render --allow <frames>` if the change is local). When they ask for a redesign or a new story,",
            "rebuild what they ask for (script, voice, scenes) in this project, reusing its components, Steppy and",
            "the app cards. The previous files are in `backup/`. The owner's words, in full:",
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
        # An idea the owner wrote themselves (Content page or /idea): the JSON above is Claude's write-up of it.
        parts += [
            "## The owner wrote this idea themselves",
            "",
            "Their words are below. The idea above is a write-up of them; where the two differ, follow the owner's",
            "words (lines they wrote to be said are said as written), within the brand's rules.",
            "",
            *[f"> {line}" for line in str(idea["owner_text"]).splitlines()],
            "",
        ]
    parts += [
        "## The brand (voice, rules, off-limits)",
        "",
        brand.get("voice") or "",
        "",
    ]
    if job.get("learnings"):
        parts += ["## What the numbers taught us (apply it)", ""] + [f"- {t}" for t in job["learnings"]] + [""]
    if idea.get("source_id"):
        parts += remake_brief(project, idea, job.get("reference") or {})
    (project / "BRIEF.md").write_text("\n".join(parts), encoding="utf-8")


def remake_brief(project: Path, idea: dict, ref: dict) -> list[str]:
    """A remake: the owner liked an ad and approved our version of it. Its format goes in the brief,
    and its frames into reference/remake/ so the run can match layout, text size and rhythm."""
    frames = playbook.reference_frames(idea["source_id"])
    target = project / "reference" / "remake"
    if frames and not target.exists():
        target.mkdir(parents=True, exist_ok=True)
        for f in frames:
            shutil.copy2(f, target / f.name)
    bp = idea.get("blueprint") or {}
    lines = [
        "## THIS IS A REMAKE",
        "",
        "The owner liked an ad and approved our version of it (the idea above). Build it in the reference's",
        "FORMAT: its beat order and timing, its kind of hook, its text style and size, its rhythm of cuts. Each",
        "beat's `mirrors` says which of their beats it takes the job of. Keep it ours: never their words, footage,",
        "music, logo, product, characters or people. The brand's rules and the hard rules still win.",
        "",
        f"Reference: {ref.get('title') or ''} {ref.get('url') or ''}".rstrip(),
        f"How it's made: {ref.get('craft_notes')}" if ref.get("craft_notes") else None,
        f"The format: {bp.get('format') or ''}",
        f"Its hook: {bp.get('hook') or ''}",
        "",
        "Their beats:",
    ]
    for b in bp.get("their_beats") or []:
        text = f" Text: {b.get('text_on_screen')}." if b.get("text_on_screen") else ""
        lines.append(f"- {b.get('start_s')}-{b.get('end_s')} s, {b.get('job')}: {b.get('visual')}.{text} Audio: {b.get('audio')}")
    keeps = bp.get("keep") or []
    if keeps:
        video = playbook.reference_video(idea["source_id"])
        lines += ["", "KEEP AS IS (the owner asked): these stretches of the reference go into our video exactly as they are,",
                  "with their own sound, where the reference has them (usually first); our beats follow them. Credit the",
                  "original creator in caption.txt (\"🎥 Clip: @handle\" or \"Clip via <site>\").", ""]
        for n, k in enumerate(keeps, 1):
            clip_path = target / f"keep-{n}.mp4"
            ok = clip_path.exists() or (video is not None and playbook.cut_clip(video, float(k["start_s"]), float(k["end_s"]), clip_path))
            lines.append(f"- `reference/remake/keep-{n}.mp4`: {k['start_s']}-{k['end_s']} s, {k.get('what')}"
                         + ("" if ok else " (MISSING: the reference video is no longer on this PC; fail the job and say so)"))
    ai_clips = sorted((playbook.AI_FOOTAGE / str(idea.get("id") or "")).glob("*.mp4")) if idea.get("id") else []
    if ai_clips:
        ai_dir = target / "ai"
        ai_dir.mkdir(parents=True, exist_ok=True)
        for f in ai_clips:
            if not (ai_dir / f.name).exists():
                shutil.copy2(f, ai_dir / f.name)
        lines += ["", "AI FOOTAGE (made with the owner's credits; use it, never regenerate it): the presenter shots are in",
                  "`reference/remake/ai/`. Use their picture AND their own voice for the presenter's lines: don't record",
                  "those lines with Gemini, and time captions to a faster-whisper transcript of the clip's audio. Cut away",
                  "from the presenter to the app, Steppy and the cards where the beats say, with the presenter's voice",
                  "carrying on underneath. Lines the clip doesn't contain get the usual Gemini voice.", ""]
        lines += [f"- `reference/remake/ai/{f.name}`" for f in ai_clips]
    lines += ["", f"Frames of the reference: `reference/remake/` ({len(frames)} stills, named by time: t000150.png = 1.5 s). "
              "Look at them before you plan." if frames else "(The reference's frames are no longer on this PC; work from the beats.)", ""]
    return [l for l in lines if l is not None]


def collect(proc: subprocess.Popen, job: proc_job.Job, timeout_s: int, *, poll_s: int = 30) -> tuple[str, str, bool]:
    """Waits for Claude's answer: (stdout, stderr, timed_out).

    Something the run started can keep Claude's output open after Claude itself has finished; waiting for
    the output to close would then wait out the whole time limit and lose a finished video. So once
    Claude's process has ended, the job's leftovers are stopped and the answer read right away."""
    deadline = time.time() + timeout_s
    while True:
        try:
            out, err = proc.communicate(timeout=max(1, min(poll_s, deadline - time.time())))
            return out or "", err or "", False
        except subprocess.TimeoutExpired:
            if proc.poll() is not None:
                job.kill()  # Claude is done; a leftover holds its output open
                continue
            if time.time() < deadline:
                continue
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW)
        job.kill()  # first, so nothing holds the output open while it's read
        try:
            out, err = proc.communicate(timeout=60)
        except subprocess.TimeoutExpired:
            out, err = "", ""
        return out or "", err or "", True


def clean_up_run(project: Path, job: proc_job.Job) -> None:
    """After a run, finished or stopped: nothing it started may keep running and holding memory."""
    left = job.kill()
    job.close()
    # A render started from Claude's Git Bash through the Store `python media_turn.py` isn't in the job
    # (that python starts outside it) or in claude.exe's tree (2026-11-19): stop it through the turn it holds.
    other = media_turn.holder()
    try:
        mine = other and other.get("pid") and Path(str(other.get("project", ""))).resolve() == project.resolve()
    except OSError:
        mine = False
    if mine:
        subprocess.run(["taskkill", "/PID", str(other["pid"]), "/T", "/F"], capture_output=True, creationflags=NO_WINDOW)
        left += 1
    swept = sweep_project(project)
    if left or swept:
        log(f"stopped what the run left running: {left} in its job, {swept} more by folder name")


def run_claude(project: Path, env: dict, engine: Engine, video_id: str, *, resume: str | None = None,
               prompt: str | None = None, timeout_s: int = CLAUDE_TIMEOUT_S, rules: Path = RULES,
               extra_dirs: list[str] | None = None) -> tuple[dict | None, str]:
    prompt = prompt or ("Make the video described in BRIEF.md in this folder, following the rules you were given. "
                        "Work unattended: nobody can answer questions. When the four deliverables are in out/ and "
                        "pass their checks, answer with status done; if you can't make it work, answer failed with "
                        "the reason.")
    cmd = [find_claude(env), "-p", prompt, *(["--resume", resume] if resume else []),
           "--output-format", "json",
           "--model", MODEL,
           "--effort", EFFORT,
           "--permission-mode", "auto",
           "--permission-prompts", "none",
           "--strict-mcp-config",
           "--append-system-prompt-file", str(rules),
           "--json-schema", json.dumps(RESULT_SCHEMA),
           "--name", f"Content studio: {project.name}"[:80],
           "--disallowedTools", "AskUserQuestion", "WebFetch", "WebSearch",
           "--add-dir", str(Path.home() / ".claude" / "skills"), str(HERE), *(extra_dirs or [])]
    log(f"claude {'resumes ' + resume if resume else 'starts'} in {project}")
    proc = subprocess.Popen(cmd, cwd=str(project), env=child_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    # Everything the run starts (renders, voice tools, Chrome) joins this job, so the end of the run can stop
    # all of it, whatever started it (2026-11-22: leftovers of a timed-out run starved the retry of memory).
    job = proc_job.Job()
    if not job.add(proc):
        log("note: couldn't put the run in a job; leftovers are stopped by folder name only")
    started = time.time()
    stop = threading.Event()

    def beat():
        while not stop.wait(120):
            minutes = int((time.time() - started) / 60)
            engine.progress(video_id, f"Claude is making it ({minutes} min)")

    def memory_watch():
        # USER 2026-11-19: tell me before a render when memory is short. The turn's lock holds the memory
        # free when this project's render took it; one note per run is enough.
        seen = None
        while not stop.wait(15):
            info = media_turn.holder() or {}
            if not str(info.get("label", "")).startswith("reelkit render") or info.get("since") == seen:
                continue
            try:
                if Path(str(info.get("project", ""))).resolve() != project.resolve():
                    continue
            except OSError:
                continue
            seen = info.get("since")
            free = float(info.get("free_gb") or 0)
            if 0 < free < LOW_MEMORY_GB:
                log(f"job {video_id}: render starts with {free:.1f} GB free; telling the owner")
                try:
                    engine.call("low_memory", video_id=video_id, free_gb=free)
                except Exception as e:  # noqa: BLE001 - a missed note mustn't stop the video
                    log(f"low-memory note failed: {e}")
                return

    threading.Thread(target=beat, daemon=True).start()
    threading.Thread(target=memory_watch, daemon=True).start()
    out, err, timed_out = collect(proc, job, timeout_s)
    if timed_out:
        stop.set()
        clean_up_run(project, job)
        (project / "out").mkdir(exist_ok=True)  # replaces an older run's log, so a retry starts fresh
        (project / "out" / "claude-run.log").write_text(((out or "") + (err or ""))[-200_000:], encoding="utf-8")
        return {"_timeout": True}, (out or "") + (err or "")
    stop.set()
    clean_up_run(project, job)
    raw = (out or "") + ("\n[stderr]\n" + err if err else "")
    (project / "out").mkdir(exist_ok=True)
    (project / "out" / "claude-run.log").write_text(raw[-200_000:], encoding="utf-8")
    for line in (out or "").strip().splitlines()[::-1] or [""]:
        try:
            return json.loads(line), raw
        except json.JSONDecodeError:
            continue
    return None, raw


def outcome(result: dict | None) -> dict:
    if not result:
        return {"status": "failed", "error": "Claude ended without a result.", "summary": ""}
    if result.get("_timeout"):
        return {"status": "failed", "error": f"Claude ran out of time ({CLAUDE_TIMEOUT_S // 60} min).", "summary": ""}
    structured = result.get("structured_output") or {}
    if isinstance(structured, dict) and structured.get("status"):
        return structured
    text = str(result.get("result") or "")
    if result.get("is_error"):
        return {"status": "failed", "error": text[:500] or "Claude stopped with an error.", "summary": ""}
    return {"status": "done" if "done" in text.lower() else "failed", "summary": text[:1000], "error": "" if "done" in text.lower() else text[:500]}


def check_deliverables(project: Path) -> tuple[dict, list[str]]:
    out = project / "out"
    problems = []
    for name in ("final.mp4", "review.mp4", "caption.txt"):
        if not (out / name).exists():
            problems.append(f"out/{name} is missing")
    info = {}
    if (out / "final.mp4").exists():
        info = ffprobe(out / "final.mp4")
        if (info.get("width"), info.get("height")) != (1080, 1920):
            problems.append(f"final.mp4 is {info.get('width')}x{info.get('height')}, not 1080x1920")
        if not info.get("audio"):
            problems.append("final.mp4 has no sound")
        if not 5 <= info.get("duration", 0) <= 90:
            problems.append(f"final.mp4 is {info.get('duration', 0):.1f} s long")
    caption = (out / "caption.txt").read_text(encoding="utf-8").strip() if (out / "caption.txt").exists() else ""
    if (out / "caption.txt").exists() and not caption:
        problems.append("caption.txt is empty")
    if re.search(r"lifemaxing", caption, re.I):
        problems.append('the caption says "Lifemaxing" (the brand is LifeMaxer)')
    return {"duration_s": round(info.get("duration", 0), 2), "caption": caption}, problems


# ---- One pass -----------------------------------------------------------------------------

def playbook_ctx(env: dict, engine: Engine) -> playbook.Ctx:
    return playbook.Ctx(engine, log, find_claude(env), child_env())


def playbook_work(env: dict, engine: Engine) -> None:
    """No video to make: a remake the owner asked for first, then the next thing to learn from."""
    try:
        if playbook.remake_next(playbook_ctx(env, engine)):
            return
    except Exception as e:  # e.g. the function is older than this worker; videos still work
        log(f"remake skipped: {e}")
    try:
        studied = playbook.study_next(playbook_ctx(env, engine))
    except Exception as e:
        log(f"playbook study skipped: {e}")
        studied = False
    if studied:
        # A /remake link has just been studied: its remake can go now, in the same pass.
        try:
            playbook.remake_next(playbook_ctx(env, engine))
        except Exception as e:
            log(f"remake skipped: {e}")
        try:
            playbook.sync_playbook(playbook_ctx(env, engine))
        except Exception as e:
            log(f"playbook sync failed: {e}")


def run_once(env: dict) -> int:
    engine = Engine(env["CONTENT_ENGINE_URL"], env["CONTENT_WORKER_SECRET"])
    try:
        playbook.sync_playbook(playbook_ctx(env, engine))
    except Exception as e:  # the skill catches up on the next pass
        log(f"playbook sync failed: {e}")
    slot = take_video_slot()
    if slot:
        try:
            # A second video beside a running one only when the PC has plenty of memory (2026-11-22).
            busy = video_running(slot)
            gb = media_turn.free_gb() if busy else None
            if busy and gb < SECOND_VIDEO_MIN_GB:
                if note_due("second-video", 3600):
                    log(f"a video is being made and only {gb:.1f} GB is free (a second needs "
                        f"{SECOND_VIDEO_MIN_GB:.0f}); the next one waits its turn")
                return 0  # and no study beside it either: it would take the memory the video needs
            job = engine.call("claim", studios=code_posts.studios()).get("job")
            if job:
                return make_video(env, engine, job)
        finally:
            release(slot)
    elif media_turn.free_gb() < SECOND_VIDEO_MIN_GB:
        return 0  # both slots busy and memory short: a study now would slow the videos down
    # Both slots are making videos, or there's nothing to make: learn from what the owner sent,
    # when the PC has room for it (a study runs Claude and speech recognition too).
    if media_turn.free_gb() < START_MIN_GB:
        if note_due("study-memory", 3 * 3600):
            log(f"studies wait: only {media_turn.free_gb():.1f} GB of memory free (needs {START_MIN_GB:.0f})")
        return 0
    if take(PLAYBOOK_LOCK):
        try:
            playbook_work(env, engine)
        finally:
            release(PLAYBOOK_LOCK)
    return 0


def make_video(env: dict, engine: Engine, job: dict) -> int:
    if code_posts.is_code_post(job):
        return make_code_post(env, engine, job)
    video = job["video"]
    log(f"job {video['id']} v{video.get('version', 1)}: {job['idea']['title']}")
    root = Path(env.get("CONTENT_VIDEO_ROOT") or DEFAULT_ROOT)
    root.mkdir(parents=True, exist_ok=True)
    project = None
    try:
        # Memory first: a run that starts starved crawls for the whole time limit and fails anyway.
        # The wait counts against the run's time, so a claim stays under the function's 3-hour limit.
        waited = wait_for_memory(engine, video["id"], job["idea"]["title"])
        budget = CLAUDE_TIMEOUT_S - waited
        again = retry_folder(job)
        project = prepare_project(job, root)
        write_brief(project, job)
        started = time.time()
        if again:
            # A retry: carry on in the last run's folder (and its Claude session) instead of starting over.
            session = last_session(project)
            engine.progress(video["id"], "Picking up the last run")
            result, raw = run_claude(project, env, engine, video["id"], resume=session, timeout_s=budget,
                                     prompt=continue_prompt(video.get("error") or "") + resume_note(project))
        else:
            engine.progress(video["id"], "Starting")
            result, raw = run_claude(project, env, engine, video["id"], timeout_s=budget)
        res = outcome(result)
        left = budget - int(time.time() - started)
        session = (result or {}).get("session_id")
        if res.get("status") != "done" and session and unfinished(project) and left >= 20 * 60:
            # It stopped with the render made but not checked or exported: one more go in the same session.
            log(f"job {video['id']}: the run stopped before the exports; resuming it once")
            engine.progress(video["id"], "Finishing the checks and exports")
            result, raw = run_claude(project, env, engine, video["id"], resume=session,
                                     prompt=continue_prompt(res.get("error") or ""), timeout_s=left)
            res = outcome(result)
        if res.get("status") != "done":
            raise RuntimeError(res.get("error") or "Claude didn't finish the video.")
        meta, problems = check_deliverables(project)
        if problems:
            raise RuntimeError("; ".join(problems))
        engine.progress(video["id"], "Uploading")
        urls = engine.call("upload_urls", video_id=video["id"])
        put_file(urls["final.mp4"]["url"], project / "out" / "final.mp4", "video/mp4")
        put_file(urls["review.mp4"]["url"], project / "out" / "review.mp4", "video/mp4")
        has_cover = (project / "out" / "cover.jpg").exists()
        if has_cover:
            put_file(urls["cover.jpg"]["url"], project / "out" / "cover.jpg", "image/jpeg")
        used = sorted({int(n) for n in (res.get("playbook_used") or []) if str(n).lstrip("-").isdigit() and int(n) > 0})
        engine.call("done", video_id=video["id"], caption=meta["caption"], duration_s=meta["duration_s"],
                    project_dir=str(project), has_cover=has_cover,
                    report={"summary": res.get("summary", "")[:2000], "playbook_used": used})
        log(f"job {video['id']} done ({meta['duration_s']} s)")
    except Exception as e:
        message = str(e)[:900]
        log(f"job {video['id']} failed: {message}\n{traceback.format_exc()[-1500:]}")
        try:
            engine.call("failed", video_id=video["id"], error=message, project_dir=str(project) if project else None)
        except Exception as e2:
            log(f"couldn't report the failure: {e2}")
        return 1
    return 0


def make_code_post(env: dict, engine: Engine, job: dict) -> int:
    """A Mashtech or Castly post drawn in code: a carousel, a reel with music or a voiced reel
    (USER 2026-11-30). Same run, retry and reporting as a LifeMaxer video; its own rules and checks."""
    video, idea, brand = job["video"], job["idea"], job["brand"]
    fmt = code_posts.format_of(job)
    log(f"job {video['id']} v{video.get('version', 1)}: {brand.get('name')} {fmt}: {idea['title']}")
    project = None
    try:
        waited = wait_for_memory(engine, video["id"], idea["title"])
        budget = CLAUDE_TIMEOUT_S - waited
        again = retry_folder(job)
        project = again or code_posts.prepare(job)
        code_posts.write_brief(project, job)
        kit = code_posts.brand_kit(brand.get("name", ""))
        dirs = [str(code_posts.KIT), *[d for d in (kit.get("assets") or []) + (kit.get("examples") or []) if Path(d).exists()]]
        dirs = [str(Path(d).parent) if Path(d).is_file() else d for d in dirs]
        prompt = ("Make the post described in BRIEF.md in this folder, in the format it names, following the rules you "
                  "were given. Work unattended: nobody can answer questions. When the deliverables are in out/ and you "
                  "have checked them, answer with status done; if you can't make it work, answer failed with the reason.")
        engine.progress(video["id"], "Picking up the last run" if again else "Starting")
        if again:
            result, raw = run_claude(project, env, engine, video["id"], resume=last_session(project), timeout_s=budget,
                                     prompt=continue_prompt(video.get("error") or "") + resume_note(project),
                                     rules=code_posts.RULES, extra_dirs=dirs)
        else:
            result, raw = run_claude(project, env, engine, video["id"], timeout_s=budget, prompt=prompt,
                                     rules=code_posts.RULES, extra_dirs=dirs)
        res = outcome(result)
        if res.get("status") != "done":
            raise RuntimeError(res.get("error") or "Claude didn't finish the post.")
        meta, problems = code_posts.check(project, fmt, brand.get("name", ""), ffprobe=ffprobe)
        if problems:
            raise RuntimeError("; ".join(problems))
        engine.progress(video["id"], "Uploading")
        used = sorted({int(n) for n in (res.get("playbook_used") or []) if str(n).lstrip("-").isdigit() and int(n) > 0})
        report = {"summary": res.get("summary", "")[:2000], "playbook_used": used, "format": fmt}
        if fmt == "carousel":
            files = code_posts.slides(project)
            urls = engine.call("upload_urls", video_id=video["id"], slides=len(files))
            for i, f in enumerate(files, start=1):
                put_file(urls[f"{i}.jpg"]["url"], f, "image/jpeg")
            engine.call("done", video_id=video["id"], caption=meta["caption"], slides=len(files),
                        project_dir=str(project), report=report)
            log(f"job {video['id']} done ({len(files)} slides)")
        else:
            urls = engine.call("upload_urls", video_id=video["id"])
            put_file(urls["final.mp4"]["url"], project / "out" / "final.mp4", "video/mp4")
            put_file(urls["review.mp4"]["url"], project / "out" / "review.mp4", "video/mp4")
            has_cover = (project / "out" / "cover.jpg").exists()
            if has_cover:
                put_file(urls["cover.jpg"]["url"], project / "out" / "cover.jpg", "image/jpeg")
            engine.call("done", video_id=video["id"], caption=meta["caption"], duration_s=meta.get("duration_s"),
                        project_dir=str(project), has_cover=has_cover, report=report)
            log(f"job {video['id']} done ({meta.get('duration_s')} s)")
    except Exception as e:
        message = str(e)[:900]
        log(f"job {video['id']} failed: {message}\n{traceback.format_exc()[-1500:]}")
        # The day's free voice is used up: no automatic retry today; the owner gets Try again / Drop.
        quota = "VOICE_QUOTA" in message
        try:
            engine.call("failed", video_id=video["id"], error=message.replace("VOICE_QUOTA:", "").strip() if quota else message,
                        project_dir=str(project) if project else None, **({"retryable": False} if quota else {}))
        except Exception as e2:
            log(f"couldn't report the failure: {e2}")
        return 1
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--name-bots", action="store_true", help="with --check: give the bots the names the owner picked")
    ap.add_argument("--playbook", action="store_true")
    args = ap.parse_args()
    env = load_env()
    missing = [k for k in ("CONTENT_ENGINE_URL", "CONTENT_WORKER_SECRET") if not env.get(k)]
    if missing:
        log(f"missing in tools/content_studio/.env: {', '.join(missing)}")
        return 2
    if args.check:
        engine = Engine(env["CONTENT_ENGINE_URL"], env["CONTENT_WORKER_SECRET"])
        try:
            engine.call("progress", video_id="00000000-0000-0000-0000-000000000000", note="check")
        except RuntimeError as e:
            # A made-up video id answers 404 only after the secret was accepted.
            ok = "HTTP 404" in str(e)
            log("connection OK (the function accepted the worker key)" if ok else f"connection FAILED: {e}")
            if not ok:
                return 1
        log(f"claude: {find_claude(env)}")
        log(f"template: {'OK' if (TEMPLATE / 'reelkit.json').exists() else 'MISSING'}")
        log(f"speech venv (study): {'OK' if playbook.SPEECH_PY.exists() else 'MISSING'}")
        # The video bot: the function points its webhook at itself (the token never leaves it).
        try:
            bot = engine.call("bot_setup")
            if not bot.get("configured"):
                log("video bot: not set up (no CONTENT_BOT_TOKEN secret); content goes through the lead bot")
            elif bot.get("username"):
                log(f"video bot: @{bot['username']}, webhook {'OK' if bot.get('ok') else 'NOT set'}"
                    + (f", last error: {bot['last_error']}" if bot.get("last_error") else ""))
            else:
                log(f"video bot: {bot.get('error') or 'not reachable'}")
            # The Inbox bot (what the owner sends; USER 2026-11-30 "two chats").
            inbox = bot.get("inbox") or {}
            if not inbox.get("configured"):
                log("inbox bot: not set up (no INBOX_BOT_TOKEN secret); what you send goes to the video bot")
            elif inbox.get("username"):
                log(f"inbox bot: @{inbox['username']}, webhook {'OK' if inbox.get('ok') else 'NOT set'}"
                    + (f", last error: {inbox['last_error']}" if inbox.get("last_error") else ""))
            else:
                log(f"inbox bot: {inbox.get('error') or 'not reachable'}")
        except Exception as e:  # noqa: BLE001
            log(f"video bot check failed: {e}")
        if args.name_bots:
            # Once, on request: Mashtech Leads / Mashtech Studio / Mashtech Inbox (the tokens stay in the function).
            try:
                for name, result in engine.call("name_bots").items():
                    log(f"bot name ({name}): {result}")
            except Exception as e:  # noqa: BLE001
                log(f"naming the bots failed: {e}")
        return 0
    if args.playbook:
        playbook.sync_playbook(playbook_ctx(env, Engine(env["CONTENT_ENGINE_URL"], env["CONTENT_WORKER_SECRET"])))
        log(f"playbook: {playbook.SKILL_DIR / 'SKILL.md'}")
        return 0
    return run_once(env)


if __name__ == "__main__":
    sys.exit(main())
