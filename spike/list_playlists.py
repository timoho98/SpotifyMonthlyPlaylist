"""Read-only: list every playlist in your library and flag the ones that look
like monthly playlists. Changes nothing in your account.

    python spike/list_playlists.py

Uses the same .env and redirect URI (http://127.0.0.1:8888/callback) as
write_test.py. Writes spike/playlists.json (no tokens).
"""

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import write_test as wt  # noqa: E402  (reuses its login + HTTP helpers)

OUT = Path(__file__).with_name("playlists.json")

MONTHS = ("january february march april may june july august september october "
          "november december jan feb mar apr jun jul aug sep sept oct nov dec")
MONTH_RE = re.compile(r"\b(" + "|".join(MONTHS.split()) + r")\b", re.I)
NUMERIC_RE = re.compile(r"\b(19|20)\d{2}[-/. ]?(0?[1-9]|1[0-2])\b|\b(0?[1-9]|1[0-2])[-/. ](19|20)?\d{2}\b")


def looks_monthly(name):
    return bool(MONTH_RE.search(name) or NUMERIC_RE.search(name))


def main():
    wt.load_env()
    cid = wt.os.environ.get("SPOTIFY_CLIENT_ID") or input("Client ID: ").strip()
    csec = wt.os.environ.get("SPOTIFY_CLIENT_SECRET") or wt.getpass.getpass("Client secret (hidden): ").strip()
    code = wt.get_code(cid)
    status, tok = wt.http("POST", wt.TOKEN_URL, form={"grant_type": "authorization_code", "code": code,
                                                     "redirect_uri": wt.REDIRECT_URI}, basic=f"{cid}:{csec}")
    if status != 200:
        sys.exit(f"Token exchange failed: HTTP {status} {tok}")
    access = tok["access_token"]

    status, me = wt.http("GET", f"{wt.API}/me", token=access)
    my_id = me.get("id") if status == 200 else None

    playlists, url = [], f"{wt.API}/me/playlists?limit=50"
    while url:
        status, page = wt.http("GET", url, token=access)
        if status != 200:
            sys.exit(f"Listing playlists failed: HTTP {status} {page}")
        for p in page.get("items", []):
            if not p:
                continue
            count = (p.get("items") or p.get("tracks") or {}).get("total")
            playlists.append({
                "name": p.get("name"),
                "id": p.get("id"),
                "owner": (p.get("owner") or {}).get("id"),
                "mine": (p.get("owner") or {}).get("id") == my_id,
                "public": p.get("public"),
                "songs": count,
                "description": p.get("description"),
                "looks_monthly": looks_monthly(p.get("name") or ""),
            })
        url = page.get("next")

    OUT.write_text(json.dumps({"account": my_id, "playlists": playlists}, indent=2), encoding="utf-8")
    monthly = [p for p in playlists if p["looks_monthly"]]
    print(f"\n{len(playlists)} playlists in your library, {len(monthly)} look monthly:\n")
    for p in monthly:
        print(f"  {p['name']!r:40} songs={p['songs']}  public={p['public']}  mine={p['mine']}")
    print(f"\nFull list written to {OUT}")


if __name__ == "__main__":
    main()
