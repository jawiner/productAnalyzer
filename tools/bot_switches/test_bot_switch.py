"""
Offline checks for bot_switch.py against a stand-in content engine on localhost.

    python tools/bot_switches/test_bot_switch.py
"""

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bot_switch  # noqa: E402

SEEN = []
ANSWER = {"status": 200, "body": b'{"on": true}'}


class Engine(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        SEEN.append({"secret": self.headers.get("x-content-worker"), "body": json.loads(body)})
        self.send_response(ANSWER["status"])
        self.end_headers()
        self.wfile.write(ANSWER["body"])

    def log_message(self, *args):
        pass


def main() -> int:
    server = HTTPServer(("127.0.0.1", 0), Engine)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    bot_switch.ENV_FILE = Path(__file__).with_name("no-such.env")  # never the real key file
    results = []

    def check(name, ok):
        results.append(ok)
        print(("PASS " if ok else "FAIL ") + name)

    os.environ.pop("CONTENT_ENGINE_URL", None)
    os.environ.pop("CONTENT_WORKER_SECRET", None)
    check("no settings: couldn't ask, and it still runs", bot_switch.ask("reminders.system_list") is None
          and bot_switch.allowed("reminders.system_list") is True)

    os.environ["CONTENT_ENGINE_URL"] = f"http://127.0.0.1:{server.server_port}/"
    os.environ["CONTENT_WORKER_SECRET"] = "test-secret"
    check("on", bot_switch.ask("reminders.system_list") is True)
    check("asks with the worker header, the action and the key",
          SEEN[-1] == {"secret": "test-secret", "body": {"action": "bot_switch", "key": "reminders.system_list"}})

    ANSWER["body"] = b'{"on": false}'
    logged = []
    check("off: not allowed", bot_switch.allowed("reminders.expiry_watch", logged.append) is False)
    check("off: says why in the log", len(logged) == 1 and "Bots page" in logged[0] and "reminders.expiry_watch" in logged[0])

    for status, body, name in [(400, b'{"error":"Unknown action"}', "an older content engine (400)"),
                               (500, b"oops", "a server error"),
                               (200, b"not json", "an answer that isn't JSON"),
                               (200, b'{"on": "no"}', "an answer without true/false")]:
        ANSWER.update(status=status, body=body)
        logged = []
        check(f"{name}: runs as usual", bot_switch.ask("reminders.email_watch") is None
              and bot_switch.allowed("reminders.email_watch", logged.append) is True and "Couldn't ask" in logged[0])

    os.environ["CONTENT_ENGINE_URL"] = "http://127.0.0.1:9/"  # nothing listens there
    check("no connection: runs as usual", bot_switch.allowed("reminders.email_watch") is True)

    server.shutdown()
    print(f"passed: {sum(results)}  failed: {len(results) - sum(results)}")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
