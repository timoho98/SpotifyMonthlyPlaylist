"""Follow-up to check_items_and_visibility.py. In that run,
PUT /v1/playlists/{id} {"public": false} answered HTTP 200, but reading the
playlist straight back still said public=true. The playlist list's song count
was also stale (0 instead of 2), so Spotify may just be slow to show writes.

This script tells "slow" apart from "ignored", and also checks the
default-for-new setting, which needs POST /me/playlists with public=false:

  A. Create a playlist with public=false. Read back now, after 10 s and after 30 s.
  B. Create a playlist with public=true, PUT public=false, read back the same way.
  C. Ask you to look at both in the Spotify app (on your profile or not).

Both test playlists are always removed at the end. Writes
spike/visibility_results.json (git-ignored).

    python spike/check_visibility_delay.py
"""

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import write_test as wt  # noqa: E402

OUT = Path(__file__).with_name("visibility_results.json")
API = wt.API
DESC = "Visibility test. Safe to delete. [smp:1999-01]"
results = {"run_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "reads": {}, "notes": {}}


def public_by_id(token, pid):
    s, body = wt.http("GET", f"{API}/playlists/{pid}?fields=public", token=token)
    return body.get("public") if s == 200 else f"HTTP {s}"


def public_in_list(token, pid):
    url = f"{API}/me/playlists?limit=50"
    while url:
        s, page = wt.http("GET", url, token=token)
        if s != 200:
            return f"HTTP {s}"
        for p in page.get("items", []):
            if p and p["id"] == pid:
                return p.get("public")
        url = page.get("next")
    return "not listed"


def read_series(token, label, pid):
    series = []
    for wait in (0, 10, 20):  # cumulative: 0 s, 10 s, 30 s
        time.sleep(wait)
        series.append({"after_s": sum(x["wait"] for x in series) + wait, "wait": wait,
                       "by_id": public_by_id(token, pid),
                       "in_list": public_in_list(token, pid)})
        last = series[-1]
        print(f"  {label} @ {last['after_s']:>2}s: by ID public={last['by_id']}, "
              f"in list public={last['in_list']}")
    for x in series:
        x.pop("wait")
    results["reads"][label] = series


def main():
    wt.load_env()
    cid = wt.os.environ.get("SPOTIFY_CLIENT_ID") or input("Client ID: ").strip()
    csec = wt.os.environ.get("SPOTIFY_CLIENT_SECRET") or wt.getpass.getpass(
        "Client secret (hidden): ").strip()
    code = wt.get_code(cid)
    s, tok = wt.http("POST", wt.TOKEN_URL, form={
        "grant_type": "authorization_code", "code": code,
        "redirect_uri": wt.REDIRECT_URI}, basic=f"{cid}:{csec}")
    if s != 200:
        sys.exit(f"Token exchange failed: HTTP {s} {tok}")
    token = tok["access_token"]

    made = []
    try:
        print("\nA. Create with public=false")
        s, a = wt.http("POST", f"{API}/me/playlists", token=token, body={
            "name": "Visibility test A (made private)", "public": False,
            "description": DESC})
        if s not in (200, 201):
            sys.exit(f"Create failed: HTTP {s} {a}")
        made.append(a["id"])
        results["notes"]["A_create_response_public"] = a.get("public")
        print(f"  create response says public={a.get('public')}")
        read_series(token, "A_created_private", a["id"])

        print("\nB. Create with public=true, then PUT public=false")
        s, b = wt.http("POST", f"{API}/me/playlists", token=token, body={
            "name": "Visibility test B (switched to private)", "public": True,
            "description": DESC})
        if s not in (200, 201):
            sys.exit(f"Create failed: HTTP {s} {b}")
        made.append(b["id"])
        s, body = wt.http("PUT", f"{API}/playlists/{b['id']}", token=token,
                          body={"public": False})
        results["notes"]["B_put_status"] = s
        print(f"  PUT public=false -> HTTP {s} {body if body else ''}")
        read_series(token, "B_switched_private", b["id"])

        print("\nC. Open the Spotify app and look at your profile's public playlists.")
        results["notes"]["A_on_profile"] = input(
            "  Is 'Visibility test A' on your profile / shown as public? (y/n/?): ").strip()
        results["notes"]["B_on_profile"] = input(
            "  Is 'Visibility test B' on your profile / shown as public? (y/n/?): ").strip()
    finally:
        for pid in made:
            s, _ = wt.http("DELETE", f"{API}/me/library?uris=spotify:playlist:{pid}",
                           token=token)
            print(f"Removed test playlist {pid}: HTTP {s}")


if __name__ == "__main__":
    try:
        main()
    finally:
        OUT.write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(f"\nResults written to {OUT}")
