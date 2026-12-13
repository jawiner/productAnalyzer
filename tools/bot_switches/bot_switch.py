"""
Asks Mapflow whether one of the PC's scheduled Telegram checks may send: the Bots page
(https://mapflow-crm.vercel.app/bots) can switch each one off, or the whole Reminders bot.
The System list, the renewal check and Email Watch ask before a scheduled run (--if-due);
a run started by hand always sends.

    import bot_switch
    if args.if_due and not bot_switch.allowed("reminders.system_list", log):
        return 0      # skipped without marking the day done: switching it back on catches up

It goes through the content engine's worker path with the video PC's key
(tools/content_studio/.env: CONTENT_ENGINE_URL, CONTENT_WORKER_SECRET). The key only travels in a
header and is never printed. Each question is also the PC's check-in: the page shows when it last asked.

Fails open: no key file, no internet, an old content engine or any other error = allowed, so a
reminder is never lost to a hiccup.

    python tools/bot_switches/bot_switch.py reminders.system_list    # prints on / off / couldn't ask
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent.parent / "content_studio" / ".env"
KEYS = ("CONTENT_ENGINE_URL", "CONTENT_WORKER_SECRET")


def _settings() -> dict:
    env: dict = {}
    try:
        for raw in ENV_FILE.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                if k.strip() in KEYS:
                    env[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    for k in KEYS:
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


def ask(key: str, timeout: float = 20) -> bool | None:
    """True or False from Mapflow; None when it couldn't be asked."""
    env = _settings()
    if not all(env.get(k) for k in KEYS):
        return None
    req = urllib.request.Request(
        env["CONTENT_ENGINE_URL"], method="POST",
        data=json.dumps({"action": "bot_switch", "key": key}).encode(),
        headers={"Content-Type": "application/json", "x-content-worker": env["CONTENT_WORKER_SECRET"]},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            answer = json.loads(r.read() or b"{}")
    except Exception:  # noqa: BLE001 - any failure means "couldn't ask", never a crash
        return None
    on = answer.get("on") if isinstance(answer, dict) else None
    return on if isinstance(on, bool) else None


def allowed(key: str, log=None) -> bool:
    """False only when Mapflow answered that it's switched off."""
    on = ask(key)
    if on is False:
        if log:
            log(f"Switched off on Mapflow's Bots page ({key}): nothing sent. The next scheduled run asks again.")
        return False
    if on is None and log:
        log(f"Couldn't ask Mapflow's Bots page about {key}, so it runs as usual.")
    return True


if __name__ == "__main__":
    if len(sys.argv) != 2:
        print(__doc__)
        sys.exit(2)
    result = ask(sys.argv[1])
    print({True: "on", False: "off", None: "couldn't ask"}[result])
