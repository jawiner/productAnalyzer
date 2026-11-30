"""
Sends a "post kit" to the owner's Telegram: what to do, the video (for a reel) and/or the pictures
(one picture alone, 2-10 as an album), the caption on its own (press and hold -> Copy), and optional
alt text. For posts the owner publishes by hand (for example on Instagram), at the time they should
go out. Same bot and chat as the System list.

    python tools/telegram_post_kit/send_post_kit.py <kit.json> [--once] [--test] [--dry-run]

kit.json:
    {"slot": "2026-12-02T20:30", "headline": "...", "steps": ["...", ...],
     "video": "C:/.../reel.mp4",                     (optional; Telegram bots can upload up to 50 MB)
     "photos": ["C:/.../01.jpg", ...],               (optional; a reel's cover can go here as one picture)
     "caption": "...", "alt_title": "...", "alts": ["...", ...]}

--once     skip if this kit was already sent (marker file <kit>.sent next to the kit); for scheduled runs
--test     put "TEST" on top, don't write the marker
--dry-run  print what would be sent, send nothing

Scheduling: schedule_post_kit.ps1 registers a one-shot Windows task per kit (wakes the PC, and
runs as soon as possible if the PC was off at that time; a late kit says it is late).
The bot token sits in the request URL, so errors only ever show Telegram's description.
"""

import argparse
import html
import json
import mimetypes
import subprocess
import sys
import traceback
from datetime import datetime, timedelta
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "tools" / "expiry_watch"))
import telegram_send  # noqa: E402

LATE_AFTER = timedelta(minutes=30)
VIDEO_LIMIT = 50 * 1024 * 1024  # the Bot API's upload cap


def log(kit_path: Path, line: str) -> None:
    with open(kit_path.parent / "runner.log", "a", encoding="utf-8") as f:
        f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {kit_path.name}: {line}\n")


def send_album(token: str, chat_id: str, photos: list[Path]) -> list[dict]:
    """Up to 10 pictures as one album, in order."""
    if not 2 <= len(photos) <= 10:
        raise telegram_send.TelegramError(f"An album takes 2-10 pictures, this kit has {len(photos)}")
    media, files = [], {}
    for i, p in enumerate(photos):
        files[f"p{i}"] = (p.name, p.read_bytes(), "image/jpeg")
        media.append({"type": "photo", "media": f"attach://p{i}"})
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMediaGroup",
                          data={"chat_id": chat_id, "media": json.dumps(media)}, files=files, timeout=120)
    except requests.RequestException as exc:
        raise telegram_send.TelegramError(f"Can't reach Telegram ({type(exc).__name__})") from None
    data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if not data.get("ok"):
        raise telegram_send.TelegramError(f"Telegram refused the album ({r.status_code}): {data.get('description', 'no reason given')}")
    return data["result"]


def send_file(token: str, chat_id: str, method: str, field: str, path: Path, extra: dict | None = None) -> dict:
    """One file in one message (sendPhoto / sendVideo), uploaded as it is."""
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/{method}", data={"chat_id": chat_id, **(extra or {})},
                          files={field: (path.name, path.read_bytes(), mime)}, timeout=300)
    except requests.RequestException as exc:
        raise telegram_send.TelegramError(f"Can't reach Telegram ({type(exc).__name__})") from None
    data = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
    if not data.get("ok"):
        raise telegram_send.TelegramError(f"Telegram refused the {field} ({r.status_code}): {data.get('description', 'no reason given')}")
    return data["result"]


def video_info(path: Path) -> dict:
    """Width, height and whole seconds, so Telegram shows an upright preview before it loads."""
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                              "stream=width,height:format=duration", "-of", "json", str(path)],
                             capture_output=True, text=True, timeout=30).stdout
        j = json.loads(out)
        s = j["streams"][0]
        return {"width": s["width"], "height": s["height"], "duration": round(float(j["format"]["duration"]))}
    except Exception:  # no ffprobe or an odd file: Telegram works it out itself
        return {}


def build(kit: dict, test: bool, now: datetime) -> tuple[str, str, str | None]:
    slot = datetime.fromisoformat(kit["slot"])
    top = []
    if test:
        top.append("🧪 <b>TEST</b>: this is what you'll get at the time. Don't post from this one.")
    elif now - slot > LATE_AFTER:
        top.append(f"⏰ <b>Late</b>: this was due {slot:%a %d %b, %H:%M}. Post it now, or tell Claude a new time.")
    steps = "\n".join(f"{i}. {s}" for i, s in enumerate(kit["steps"], 1))
    head = "\n\n".join(top + [f"📌 <b>{html.escape(kit['headline'], quote=False)}</b>", steps])
    alts = None
    if kit.get("alts"):
        alts = f"<b>{html.escape(kit.get('alt_title', 'Alt text (optional)'), quote=False)}</b>\n" + "\n".join(
            f"{i}. {html.escape(a, quote=False)}" for i, a in enumerate(kit["alts"], 1))
    return head, kit["caption"], alts


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("kit")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--test", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    kit_path = Path(a.kit).resolve()
    marker = kit_path.with_suffix(".sent")
    if a.once and marker.exists():
        log(kit_path, "already sent, skipped")
        return 0
    kit = json.loads(kit_path.read_text(encoding="utf-8"))
    photos = [Path(p) for p in kit.get("photos", [])]
    video = Path(kit["video"]) if kit.get("video") else None
    missing = [str(p) for p in photos + ([video] if video else []) if not p.exists()]
    if missing:
        raise SystemExit(f"Missing files: {missing}")
    if not photos and not video:
        raise SystemExit("The kit has no video and no pictures")
    if len(photos) > 10:
        raise SystemExit(f"An album takes up to 10 pictures, this kit has {len(photos)}")
    if video and video.stat().st_size > VIDEO_LIMIT:
        raise SystemExit(f"{video.name} is {video.stat().st_size / 2**20:.1f} MB; a bot can send up to 50 MB")
    head, caption, alts = build(kit, a.test, datetime.now())
    if a.dry_run:
        print(head, *(["\n\n[video]", video.name] if video else []),
              *(["\n\n[pictures]", *[p.name for p in photos]] if photos else []),
              "\n\n[caption]\n" + caption, "\n\n" + (alts or ""))
        return 0
    cfg = json.loads((ROOT / "tools" / "expiry_watch" / "board.json").read_text(encoding="utf-8"))
    token, chat_id = telegram_send.credentials(cfg)
    sent = []
    try:
        telegram_send.call(token, "sendMessage", {"chat_id": chat_id, "text": head, "parse_mode": "HTML",
                                                  "disable_web_page_preview": True})
        if video:
            v = send_file(token, chat_id, "sendVideo", "video", video,
                          {**video_info(video), "supports_streaming": "true"})["video"]
            sent.append(f"video {v['width']}x{v['height']} {v['duration']} s {v.get('file_size', 0) / 2**20:.1f} MB")
        if len(photos) == 1:
            m = [send_file(token, chat_id, "sendPhoto", "photo", photos[0])]
        else:
            m = send_album(token, chat_id, photos) if photos else []
        if m:
            biggest = [max(x["photo"], key=lambda s: s["width"] * s["height"]) for x in m]
            sizes = sorted({f"{s['width']}x{s['height']}" for s in biggest})
            sent.append(f"{len(m)} picture{'s' if len(m) > 1 else ''} at {', '.join(sizes)}")
        # The caption alone and as plain text, so press and hold -> Copy takes exactly it.
        telegram_send.call(token, "sendMessage", {"chat_id": chat_id, "text": caption})
        if alts:
            telegram_send.call(token, "sendMessage", {"chat_id": chat_id, "text": alts, "parse_mode": "HTML"})
    except telegram_send.TelegramError as exc:
        log(kit_path, f"FAILED: {exc}")
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    if not a.test:
        marker.write_text(datetime.now().isoformat(timespec="seconds"), encoding="utf-8")
    log(kit_path, f"sent{' (test)' if a.test else ''}: {'; '.join(sent)}")
    print(f"sent{' (test)' if a.test else ''}: text, {'; '.join(sent)}, caption{', alt text' if alts else ''}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:  # scheduled runs have no console: keep the reason in the log
        kit_arg = next((x for x in sys.argv[1:] if not x.startswith("--")), None)
        if kit_arg:
            log(Path(kit_arg).resolve(), "CRASHED: " + traceback.format_exc(limit=3).replace("\n", " | "))
        raise
