"""Tests the YouTube upload + main orchestration against a local mock server (no internet needed)."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ["NO_PROXY"] = "127.0.0.1,localhost"
os.environ["no_proxy"] = "127.0.0.1,localhost"
os.environ["TTS_PROVIDER"] = "test"
os.environ["VISUALS_PROVIDER"] = "test"

STATE = {"puts": 0, "init_body": None, "token_form": None}


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def _send(self, code, obj=None, headers=None):
        data = json.dumps(obj or {}).encode()
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):  # noqa: N802
        body = self._body()
        if self.path.startswith("/token"):
            STATE["token_form"] = body.decode()
            return self._send(200, {"access_token": "tok-123", "expires_in": 3600})
        if self.path.startswith("/upload"):
            STATE["init_body"] = json.loads(body)
            assert self.headers["Authorization"] == "Bearer tok-123"
            port = self.server.server_address[1]
            return self._send(200, {}, {"Location": f"http://127.0.0.1:{port}/session/1"})
        self._send(404)

    def do_PUT(self):  # noqa: N802
        body = self._body()
        STATE["puts"] += 1
        if "bytes */" in (self.headers.get("Content-Range") or ""):
            return self._send(308)  # nothing received yet
        if STATE["puts"] == 1:
            return self._send(503, {"error": "transient"})  # simulate a hiccup
        STATE["received"] = len(body)
        self._send(200, {"id": "vid_TEST123", "status": {"privacyStatus": "public"}})


def main():
    srv = HTTPServer(("127.0.0.1", 0), Mock)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    from autopilot import config, history, main as main_mod, script as script_mod, youtube

    youtube.TOKEN_URL = f"http://127.0.0.1:{port}/token"
    youtube.UPLOAD_URL = f"http://127.0.0.1:{port}/upload"

    with tempfile.TemporaryDirectory() as tmp:
        os.environ.update(
            {
                "YT_CLIENT_ID": "cid", "YT_CLIENT_SECRET": "sec", "YT_REFRESH_TOKEN": "rt",
                "OUT_DIR": os.path.join(tmp, "out"), "WORK_DIR": os.path.join(tmp, "work"),
                "HISTORY_PATH": os.path.join(tmp, "history.json"),
            }
        )
        history.PATH = Path(os.environ["HISTORY_PATH"])

        # replace the network-dependent stages with fixed content
        sys.path.insert(0, str(ROOT / "tests"))
        from smoke_test import SCRIPT

        s0 = config.load()
        fixed = script_mod.validate(SCRIPT, s0, strict=False)
        script_mod.wiki_context = lambda *a, **k: "ctx"
        script_mod.make_script = lambda *a, **k: fixed
        main_mod.topics.pick_topic = lambda s, recent: {"topic": "Octopus hearts", "angle": "", "search_term": "Octopus"}

        rc = main_mod.main([])
        assert rc == 0, rc
        assert STATE["puts"] >= 3, STATE  # failed PUT -> status check -> successful PUT
        assert STATE["received"] > 10_000
        init = STATE["init_body"]
        assert init["snippet"]["title"].endswith("#Shorts")
        assert init["status"]["privacyStatus"] == "public"
        assert init["status"]["selfDeclaredMadeForKids"] is False
        assert "refresh_token=rt" in STATE["token_form"]
        h = history.load()
        assert h["videos"][-1]["video_id"] == "vid_TEST123" and h["videos"][-1]["topic"] == "Octopus hearts"
        assert os.path.exists(os.path.join(tmp, "out", "metadata.json"))
        print("upload + orchestration OK (resumed after simulated failure)")

        # scheduled retry run must be a no-op once today's video exists
        os.environ["GITHUB_EVENT_NAME"] = "schedule"
        before = STATE["puts"]
        assert main_mod.main([]) == 0
        assert STATE["puts"] == before, "second scheduled run should not upload again"
        print("videos-per-day guard OK")

        # dry run never uploads
        os.environ["GITHUB_EVENT_NAME"] = "workflow_dispatch"
        assert main_mod.main(["--dry-run"]) == 0
        assert STATE["puts"] == before
        print("dry run OK")
    srv.shutdown()
    print("ALL MOCK TESTS PASSED")


if __name__ == "__main__":
    main()
