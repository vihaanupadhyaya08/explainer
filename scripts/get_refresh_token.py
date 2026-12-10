#!/usr/bin/env python3
"""One-time helper: get a YouTube refresh token (needs a computer with a browser).

Phone-only? Use the Google OAuth Playground instead (see README, "Option B").

Usage:
    pip install requests
    python scripts/get_refresh_token.py
You will be asked for your OAuth *Desktop app* Client ID and Client Secret.
"""
import http.server
import os
import secrets
import threading
import urllib.parse
import webbrowser

import requests

SCOPE = "https://www.googleapis.com/auth/youtube.upload"
PORT = 8085
REDIRECT = f"http://127.0.0.1:{PORT}/"


def main() -> None:
    client_id = os.environ.get("YT_CLIENT_ID") or input("Client ID: ").strip()
    client_secret = os.environ.get("YT_CLIENT_SECRET") or input("Client secret: ").strip()
    state = secrets.token_urlsafe(16)
    result: dict = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state", [""])[0] == state and "code" in q:
                result["code"] = q["code"][0]
                msg = "Authorised. You can close this tab and go back to the terminal."
            else:
                result["error"] = q.get("error", ["unknown"])[0]
                msg = "Authorisation failed: " + result["error"]
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(msg.encode())

        def log_message(self, *a):  # silence
            pass

    server = http.server.HTTPServer(("127.0.0.1", PORT), Handler)
    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "response_type": "code",
        "scope": SCOPE,
        "access_type": "offline",
        "prompt": "consent",
        "state": state,
    })
    print("\nOpen this URL in your browser (it should open automatically):\n\n" + url + "\n")
    print("If Google says 'app not verified': click Advanced -> Go to <app> (unsafe). That is expected for your own app.\n")
    try:
        webbrowser.open(url)
    except Exception:  # noqa: BLE001
        pass
    t = threading.Thread(target=server.handle_request)
    t.start()
    t.join(timeout=300)
    if "code" not in result:
        raise SystemExit("No authorisation received: " + result.get("error", "timed out"))

    r = requests.post("https://oauth2.googleapis.com/token", data={
        "code": result["code"],
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": REDIRECT,
        "grant_type": "authorization_code",
    }, timeout=30)
    data = r.json()
    if "refresh_token" not in data:
        raise SystemExit("No refresh token returned: " + str(data))
    print("\nSUCCESS. Save these as GitHub repository secrets:\n")
    print("YT_CLIENT_ID      =", client_id)
    print("YT_CLIENT_SECRET  =", client_secret)
    print("YT_REFRESH_TOKEN  =", data["refresh_token"])


if __name__ == "__main__":
    main()
