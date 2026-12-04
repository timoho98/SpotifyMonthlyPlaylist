"""Stage 0 go/no-go test: can a Spotify Development Mode app still read Liked
Songs and create and edit a public playlist?

Standard library only. Run on your PC (not the server):

    python spike/write_test.py

Before running:
  1. https://developer.spotify.com/dashboard -> Create app.
     Redirect URI: http://127.0.0.1:8888/callback   (exactly this; not "localhost")
     APIs used: Web API.
  2. Put the Client ID and Client secret in the project's .env file:
         SPOTIFY_CLIENT_ID=...
         SPOTIFY_CLIENT_SECRET=...
     Real environment variables override .env. If either is missing, the
     script asks for it.

The script opens your browser for the Spotify login, runs each check, prints
PASS/FAIL per step, and writes spike/spike_results.json. Tokens are never
written to the results file.
"""

import base64
import getpass
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

PORT = 8888
REDIRECT_URI = f"http://127.0.0.1:{PORT}/callback"
SCOPES = "user-library-read playlist-read-private playlist-modify-public playlist-modify-private"
API = "https://api.spotify.com/v1"
TOKEN_URL = "https://accounts.spotify.com/api/token"
RESULTS = Path(__file__).with_name("spike_results.json")
ENV_FILE = Path(__file__).resolve().parent.parent / ".env"


def load_env(path=ENV_FILE):
    """Minimal .env reader: KEY=VALUE lines, # comments, optional quotes.
    Values already set in the real environment win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        os.environ.setdefault(key, val)

results = {"run_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "steps": []}


def record(step, ok, status=None, detail=None):
    results["steps"].append({"step": step, "ok": ok, "status": status, "detail": detail})
    mark = "PASS" if ok else "FAIL"
    print(f"[{mark}] {step}" + (f"  (HTTP {status})" if status else "") + (f"\n       {detail}" if detail and not ok else ""))


def http(method, url, token=None, body=None, form=None, basic=None):
    headers = {}
    data = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if basic:
        headers["Authorization"] = "Basic " + base64.b64encode(basic.encode()).decode()
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    if form is not None:
        data = urllib.parse.urlencode(form).encode()
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw.strip() else None)
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw.decode(errors="replace")[:500]


def try_paths(step, method, token, candidates):
    """candidates: list of (url, body). Returns (status, json, url_used)."""
    last = None
    for url, body in candidates:
        status, js = http(method, url, token=token, body=body)
        path = url.replace(API, "")
        if 200 <= status < 300:
            record(f"{step} via {method} {path.split('?')[0]}", True, status)
            return status, js, url
        last = (status, js, path)
        record(f"{step} via {method} {path.split('?')[0]}", False, status, js)
    return last[0], last[1], None


def get_code(client_id):
    state = secrets.token_urlsafe(16)
    box = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if not self.path.startswith("/callback"):
                self.send_response(404); self.end_headers(); return
            box["code"] = q.get("code", [None])[0]
            box["error"] = q.get("error", [None])[0]
            box["state"] = q.get("state", [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"Got it. You can close this tab and go back to the terminal.")

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", PORT), Handler)
    t = threading.Thread(target=srv.handle_request, daemon=True)
    t.start()
    url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode({
        "client_id": client_id, "response_type": "code", "redirect_uri": REDIRECT_URI,
        "scope": SCOPES, "state": state, "show_dialog": "true",
    })
    print("\nOpening browser for Spotify login. If it does not open, visit:\n" + url + "\n")
    webbrowser.open(url)
    t.join(timeout=300)
    srv.server_close()
    if box.get("state") != state:
        sys.exit("Login failed: state mismatch or no callback within 5 minutes.")
    if box.get("error") or not box.get("code"):
        sys.exit(f"Login failed: {box.get('error')}")
    return box["code"]


def main():
    load_env()
    cid =os.environ.get("SPOTIFY_CLIENT_ID") or input("Client ID: ").strip()
    csec = os.environ.get("SPOTIFY_CLIENT_SECRET") or getpass.getpass("Client secret (hidden): ").strip()
    basic = f"{cid}:{csec}"

    # 1. Login + token exchange
    code = get_code(cid)
    status, tok = http("POST", TOKEN_URL, form={"grant_type": "authorization_code", "code": code,
                                               "redirect_uri": REDIRECT_URI}, basic=basic)
    ok = status == 200 and "access_token" in tok
    record("token exchange (authorization code)", ok, status,
           None if ok else tok)
    if not ok:
        return
    access, refresh = tok["access_token"], tok.get("refresh_token")
    results["granted_scopes"] = tok.get("scope")
    record("refresh token received", bool(refresh))

    # 2. Who am I
    status, me = http("GET", f"{API}/me", token=access)
    record("GET /me", status == 200, status, None if status == 200 else me)
    if status == 200:
        results["account"] = {"id": me.get("id"), "product": me.get("product"), "country": me.get("country")}
        print(f"       account={me.get('id')} product={me.get('product')}")

    # 3. Liked Songs
    status, liked = http("GET", f"{API}/me/tracks?limit=5", token=access)
    items = (liked or {}).get("items", []) if isinstance(liked, dict) else []
    ok = status == 200 and len(items) > 0 and "added_at" in items[0]
    record("read Liked Songs with added_at", ok, status, None if ok else liked)
    if not ok:
        return
    uris = [it["track"]["uri"] for it in items if it.get("track")]
    results["liked_sample"] = [{"added_at": it["added_at"], "name": it["track"]["name"]} for it in items]
    total = liked.get("total")
    results["liked_total"] = total
    print(f"       {total} liked songs; newest liked at {items[0]['added_at']}")

    # 4. Create public playlist
    name = "Write test " + time.strftime("%Y-%m-%d %H:%M")
    body = {"name": name, "public": True, "description": "Temporary test playlist from SpotifyMonthlyPlaylist spike."}
    status, pl, _ = try_paths("create playlist", "POST", access, [
        (f"{API}/me/playlists", body),
        (f"{API}/users/{results.get('account', {}).get('id')}/playlists", body),
    ])
    if not (pl and isinstance(pl, dict) and pl.get("id")):
        print("\nNO-GO: cannot create a playlist.")
        return
    pid = pl["id"]
    results["test_playlist"] = {"id": pid, "url": pl.get("external_urls", {}).get("spotify")}

    # 5. Public flag honoured?
    status, got = http("GET", f"{API}/playlists/{pid}?fields=public,name", token=access)
    record("public flag honoured on create", status == 200 and got.get("public") is True, status,
           got if status == 200 else got)

    # 6. Add items
    add = uris[:3]
    try_paths("add songs", "POST", access, [
        (f"{API}/playlists/{pid}/items", {"uris": add}),
        (f"{API}/playlists/{pid}/tracks", {"uris": add}),
    ])

    # 7. Read playlist items
    status, pitems, _ = try_paths("read playlist songs", "GET", access, [
        (f"{API}/playlists/{pid}/items?limit=50", None),
        (f"{API}/playlists/{pid}/tracks?limit=50", None),
    ])
    if isinstance(pitems, dict):
        results["items_after_add"] = len(pitems.get("items", []))

    # 8. Replace all items (full mirror uses this)
    try_paths("replace songs (PUT)", "PUT", access, [
        (f"{API}/playlists/{pid}/items", {"uris": uris[:2]}),
        (f"{API}/playlists/{pid}/tracks", {"uris": uris[:2]}),
    ])

    # 9. Remove one item
    try_paths("remove a song (DELETE)", "DELETE", access, [
        (f"{API}/playlists/{pid}/items", {"items": [{"uri": uris[0]}]}),
        (f"{API}/playlists/{pid}/tracks", {"tracks": [{"uri": uris[0]}]}),
    ])

    # 10. Refresh token, then use the new access token
    status, rt = http("POST", TOKEN_URL, form={"grant_type": "refresh_token", "refresh_token": refresh}, basic=basic)
    ok = status == 200 and "access_token" in rt
    record("refresh access token", ok, status, None if ok else rt)
    if ok:
        rotated = bool(rt.get("refresh_token")) and rt.get("refresh_token") != refresh
        results["refresh_token_rotated"] = rotated
        print(f"       new refresh token issued on refresh: {rotated}")
        status, _ = http("GET", f"{API}/me", token=rt["access_token"])
        record("GET /me with refreshed token", status == 200, status)

    # 11. Cleanup
    print(f"\nTest playlist: {results['test_playlist']['url']}")
    ans = input("Open it in Spotify to look, then press Enter to delete it (or type k to keep): ").strip().lower()
    if ans != "k":
        try_paths("delete test playlist", "DELETE", access, [
            (f"{API}/me/library?uris=" + urllib.parse.quote(f"spotify:playlist:{pid}"), None),
            (f"{API}/playlists/{pid}/followers", None),
        ])


if __name__ == "__main__":
    try:
        main()
    finally:
        RESULTS.write_text(json.dumps(results, indent=2), encoding="utf-8")
        fails = [s["step"] for s in results["steps"] if not s["ok"]]
        print(f"\nResults written to {RESULTS}")
        print("Steps with a FAIL line:", len(fails))
