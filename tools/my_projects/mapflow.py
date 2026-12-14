"""
Talks to Mapflow's my-projects function from this PC: the project sync (sync.py) and the
System list (tools/system_list) use it.

The address and key are the content studio's (tools/content_studio/.env):
  CONTENT_ENGINE_URL     .../functions/v1/content-engine  (my-projects sits next to it)
  CONTENT_WORKER_SECRET  this PC's key, sent as the x-content-worker header; never printed
Optional: MY_PROJECTS_URL to point somewhere else.

Only the standard library.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WAT = HERE.parent.parent
ENV_PATH = WAT / "tools" / "content_studio" / ".env"
APP_URL = "https://mapflow-crm.vercel.app/my-projects"
BATCH = 500          # the function takes at most this many items in one call


class MapflowError(Exception):
    pass


def load_env() -> dict:
    env: dict[str, str] = {}
    if ENV_PATH.exists():
        for raw in ENV_PATH.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                env[key.strip()] = value.strip().strip('"').strip("'")
    for key in ("CONTENT_ENGINE_URL", "CONTENT_WORKER_SECRET", "MY_PROJECTS_URL"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    return env


def endpoint(env: dict) -> str | None:
    if env.get("MY_PROJECTS_URL"):
        return env["MY_PROJECTS_URL"]
    url = env.get("CONTENT_ENGINE_URL", "").rstrip("/")
    return url[: -len("content-engine")] + "my-projects" if url.endswith("/content-engine") else None


def _safe(text: str) -> str:
    """A server message for a log line: first line, nothing token-shaped."""
    first = (str(text).strip().splitlines() or [""])[0][:300]
    return re.sub(r"[A-Za-z0-9_\-]{32,}", "[hidden]", first)


class MyProjects:
    """The my-projects function: sync, add, list, update."""

    def __init__(self, url: str | None = None, secret: str | None = None, timeout: int = 90):
        if url is None or secret is None:
            env = load_env()
            url = url or endpoint(env)
            secret = secret or env.get("CONTENT_WORKER_SECRET")
        if not url or not secret:
            raise MapflowError("Mapflow isn't connected on this PC: CONTENT_ENGINE_URL / CONTENT_WORKER_SECRET "
                               "are missing from tools/content_studio/.env (run tools/content_studio/connect_worker.py once).")
        self._url = url
        self._secret = secret
        self._timeout = timeout

    def call(self, action: str, **payload) -> dict:
        body = json.dumps({"action": action, **payload}).encode("utf-8")
        req = urllib.request.Request(self._url, data=body, method="POST", headers={
            "Content-Type": "application/json", "x-content-worker": self._secret,
        })
        for attempt in range(3):
            try:
                with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                    return json.loads(resp.read().decode("utf-8") or "{}")
            except urllib.error.HTTPError as e:
                raw = e.read().decode("utf-8", errors="replace")
                try:
                    message = json.loads(raw).get("error") or raw
                except ValueError:
                    message = raw
                if e.code < 500 or attempt == 2:
                    raise MapflowError(f"Mapflow answered {e.code}: {_safe(message)}") from None
            except (urllib.error.URLError, TimeoutError) as e:
                if attempt == 2:
                    raise MapflowError(f"Couldn't reach Mapflow ({type(e).__name__}).") from None
            time.sleep(4 * (attempt + 1))
        raise MapflowError("Couldn't reach Mapflow.")

    # --- the four actions ---------------------------------------------------------------

    def sync(self, folders: list[dict]) -> dict:
        return self.call("sync", folders=folders)

    def add(self, items: list[dict]) -> list[dict]:
        """One result per item, in order: {"status": "added" | "exists" | "error", ...}."""
        results: list[dict] = []
        for i in range(0, len(items), BATCH):
            results += self.call("add", items=items[i:i + BATCH]).get("results", [])
        return results

    def list(self, *, all: bool = False, notes: bool = False) -> dict:  # noqa: A002 - the API's word
        return self.call("list", all=all, notes=notes)

    def update(self, task_id: str, changes: dict) -> dict:
        return self.call("update", id=task_id, changes=changes).get("task") or {}

    def mark_reminded(self, ids: list[str]) -> int:
        done = 0
        for i in range(0, len(ids), BATCH):
            done += int(self.call("update", reminded=ids[i:i + BATCH]).get("updated", 0))
        return done
