"""Phase 0 API check (design doc, item 1). Settles three open questions before
the app code that depends on them is written:

  1. Playlist item shape: is the song inside a playlist entry under "item" or
     "track"? Is a playlist's song count under "items" or "tracks"?
  2. Visibility: does PUT /v1/playlists/{id} {"public": false/true} work?
  3. Re-likes (optional, needs you): does un-liking and re-liking a song give
     it a new added_at?

It also checks two assumptions the engine relies on:
  - the description marker comes back unchanged (from the playlist and from
    the playlist list);
  - a playlist shows up in GET /me/playlists right after it is created, and is
    gone from it right after it is unfollowed (deleted).

Run from the project root, same .env and redirect URI as write_test.py:

    python spike/check_items_and_visibility.py

It creates one public test playlist named "Visibility test", and always
removes it from your library at the end, even if a step fails. Writes
spike/check_results.json (git-ignored, no tokens).
"""

import html
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import write_test as wt  # noqa: E402  (reuses .env loading, login and HTTP helpers)

OUT = Path(__file__).with_name("check_results.json")
API = wt.API
# A marker for a month that can never be real, so a leftover test playlist could
# never be mistaken for one of the app's monthly playlists.
TEST_MARKER = "[smp:1999-01]"
TEST_DESCRIPTION = f"Songs I liked in January 1999. Updated automatically. {TEST_MARKER}"

results = {"run_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "checks": {}, "raw": {}}


def check(name, ok, detail=None):
    """ok: True (pass), False (fail) or None (information only)."""
    results["checks"][name] = {"ok": ok, "detail": detail}
    mark = {True: "PASS", False: "FAIL", None: "INFO"}[ok]
    print(f"[{mark}] {name}" + (f"\n       {detail}" if detail is not None else ""))


def get(url, token):
    return wt.http("GET", url, token=token)


def all_my_playlists(token):
    """Every page of GET /me/playlists. Returns (list, complete)."""
    out, url = [], f"{API}/me/playlists?limit=50"
    while url:
        status, page = get(url, token)
        if status != 200:
            return out, False
        out.extend(p for p in page.get("items", []) if p)
        url = page.get("next")
    return out, True


def count_field(obj):
    """Which key holds the song count on a playlist object, and its total."""
    for key in ("items", "tracks"):
        if isinstance(obj.get(key), dict) and "total" in obj[key]:
            return key, obj[key]["total"]
    return None, None


def relike_test(token):
    print("\n--- Optional re-like test ---")
    status, first = get(f"{API}/me/tracks?limit=1", token)
    total = first.get("total", 0) if status == 200 else 0
    if total < 10:
        check("re-like test", None, "skipped: not enough liked songs")
        return
    status, page = get(f"{API}/me/tracks?limit=5&offset={total - 5}", token)
    oldest = [it for it in page.get("items", []) if it.get("track")]
    print("Your 5 oldest liked songs:")
    for i, it in enumerate(oldest, 1):
        print(f"  {i}. {it['track']['name']}  (liked {it['added_at']})")
    pick = input("Pick one by number to test (or press Enter to skip): ").strip()
    if not pick.isdigit() or not 1 <= int(pick) <= len(oldest):
        check("re-like test", None, "skipped by user")
        return
    song = oldest[int(pick) - 1]
    uri, before = song["track"]["uri"], song["added_at"]
    input(f"In the Spotify app, UN-like then RE-like \"{song['track']['name']}\", "
          "then press Enter here...")
    status, newest = get(f"{API}/me/tracks?limit=50", token)
    after = next((it["added_at"] for it in newest.get("items", [])
                  if it.get("track") and it["track"]["uri"] == uri), None)
    if after is None:
        check("re-like test", None, f"song not found in your 50 newest likes; it may "
              f"not be re-liked yet. Before: {before}")
        return
    results["raw"]["relike"] = {"before": before, "after": after}
    check("re-like gives a new added_at", None,
          f"before {before}, after {after} -> "
          + ("YES, it moves to the newer month" if after != before else "NO, date kept"))


def main():
    wt.load_env()
    cid = wt.os.environ.get("SPOTIFY_CLIENT_ID") or input("Client ID: ").strip()
    csec = wt.os.environ.get("SPOTIFY_CLIENT_SECRET") or wt.getpass.getpass(
        "Client secret (hidden): ").strip()
    code = wt.get_code(cid)
    status, tok = wt.http("POST", wt.TOKEN_URL, form={
        "grant_type": "authorization_code", "code": code,
        "redirect_uri": wt.REDIRECT_URI}, basic=f"{cid}:{csec}")
    if status != 200:
        sys.exit(f"Token exchange failed: HTTP {status} {tok}")
    token = tok["access_token"]
    results["granted_scopes"] = tok.get("scope")

    status, liked = get(f"{API}/me/tracks?limit=2", token)
    uris = [it["track"]["uri"] for it in liked.get("items", []) if it.get("track")]
    if len(uris) < 2:
        sys.exit("Need at least 2 liked songs.")

    # Create the test playlist.
    status, pl = wt.http("POST", f"{API}/me/playlists", token=token, body={
        "name": "Visibility test", "public": True, "description": TEST_DESCRIPTION})
    if status not in (200, 201):
        sys.exit(f"Could not create test playlist: HTTP {status} {pl}")
    pid = pl["id"]
    print(f"Created test playlist {pid}")

    try:
        # Appears in the playlist list right away?
        mine, complete = all_my_playlists(token)
        listed = next((p for p in mine if p["id"] == pid), None)
        check("new playlist appears in GET /me/playlists immediately",
              listed is not None and complete,
              None if listed else "not listed yet; rule 2 must not run on a playlist "
              "created in the same run")

        # Add songs, then inspect the item shape.
        status, _ = wt.http("POST", f"{API}/playlists/{pid}/items", token=token,
                            body={"uris": uris})
        check("add 2 songs (POST /items)", status in (200, 201), f"HTTP {status}")

        status, items = get(f"{API}/playlists/{pid}/items?limit=50", token)
        entry = (items.get("items") or [None])[0] if status == 200 else None
        if entry:
            results["raw"]["playlist_item_entry_keys"] = sorted(entry.keys())
            inner_key = "item" if isinstance(entry.get("item"), dict) else (
                "track" if isinstance(entry.get("track"), dict) else None)
            inner = entry.get(inner_key) or {}
            results["raw"]["playlist_item_inner_keys"] = sorted(inner.keys())
            check("playlist item: song object key", inner_key is not None,
                  f'"{inner_key}" (entry keys: {sorted(entry.keys())})')
            check("playlist item: song uri readable", inner.get("uri") in uris,
                  inner.get("uri"))
        else:
            check("read playlist items (GET /items?limit=50)", False,
                  f"HTTP {status} {items}")

        status, full = get(f"{API}/playlists/{pid}", token)
        key, total = count_field(full) if status == 200 else (None, None)
        check("playlist object: song count key", key is not None and total == 2,
              f'"{key}".total = {total}')
        desc = html.unescape(full.get("description") or "") if status == 200 else ""
        check("marker survives on the playlist", TEST_MARKER in desc, repr(desc))

        mine, _ = all_my_playlists(token)
        listed = next((p for p in mine if p["id"] == pid), None) or {}
        lkey, ltotal = count_field(listed)
        check("playlist list: song count key", lkey is not None, f'"{lkey}".total = {ltotal}')
        ldesc = html.unescape(listed.get("description") or "")
        check("marker survives in the playlist list", TEST_MARKER in ldesc, repr(ldesc))
        results["raw"]["list_entry_keys"] = sorted(listed.keys())

        # Visibility switch.
        for want in (False, True):
            status, body = wt.http("PUT", f"{API}/playlists/{pid}", token=token,
                                   body={"public": want})
            s2, after = get(f"{API}/playlists/{pid}?fields=public", token)
            got = after.get("public") if s2 == 200 else None
            check(f"set public={want} (PUT /playlists/{{id}})",
                  status in (200, 204) and got is want,
                  f"PUT HTTP {status}{'' if status in (200, 204) else ' ' + str(body)}; "
                  f"read back public={got}")
        mine, _ = all_my_playlists(token)
        listed = next((p for p in mine if p["id"] == pid), None) or {}
        check("playlist list shows visibility", None, f"public={listed.get('public')}")

        relike_test(token)

    finally:
        # Unfollow (Spotify's "delete") and confirm it leaves the list.
        status, _ = wt.http("DELETE", f"{API}/me/library?uris=spotify:playlist:{pid}",
                            token=token)
        check("unfollow test playlist (DELETE /me/library)", status in (200, 204),
              f"HTTP {status}")
        mine, complete = all_my_playlists(token)
        gone = complete and all(p["id"] != pid for p in mine)
        check("unfollowed playlist is gone from GET /me/playlists", gone,
              None if gone else "still listed: rule 2 (deletion check) would not fire")
        status, _ = get(f"{API}/playlists/{pid}/items?limit=1", token)
        check("read by ID after unfollow (info: why 404 isn't used)", None,
              f"HTTP {status}")


if __name__ == "__main__":
    try:
        main()
    finally:
        OUT.write_text(json.dumps(results, indent=2), encoding="utf-8")
        fails = [k for k, v in results["checks"].items() if v["ok"] is False]
        print(f"\nResults written to {OUT}")
        print("FAILED:" if fails else "No failures.", *fails, sep="\n  " if fails else "")
