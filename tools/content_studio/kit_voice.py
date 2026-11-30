"""Run one of a code-drawn reel's voice tools with the Gemini key from the WAT root .env.

The key is read into this process's environment only: it is never printed, logged or written into the
project (so a reel project never holds a secret). Usage, from the reel's project folder:

    <speech python> -X utf8 C:/Users/97254/wat-framework/tools/content_studio/kit_voice.py \
        tools/reelkit_gemini_voiceover.py --project voice/post

The free Gemini tier allows 10 voice requests a day, shared with LifeMaxer's videos: when the tool
says the quota is used up, the run reports that instead of retrying.
"""
from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
WANTED = ("GEMINI_API_KEY", "GOOGLE_API_KEY")


def load_keys(path: Path = ENV_FILE) -> int:
    """Copies the Gemini keys from .env into the environment (only those, and never over a set one)."""
    loaded = 0
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0
    for line in lines:
        name, sep, value = line.strip().partition("=")
        name = name.strip().removeprefix("export ").strip()
        if not sep or name not in WANTED or os.environ.get(name):
            continue
        os.environ[name] = value.strip().strip('"').strip("'")
        loaded += 1
    return loaded


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("usage: kit_voice.py <tool.py> [its arguments]")
    load_keys()
    tool = sys.argv[1]
    sys.argv = [tool, *sys.argv[2:]]
    runpy.run_path(tool, run_name="__main__")


if __name__ == "__main__":
    main()
