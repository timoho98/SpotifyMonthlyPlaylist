# Spotify Monthly Liked-Songs Playlists

*   **Author:** Timothy Ho
*   **Status:** Proposed (revised after EGM review)
*   **Date:** 2026-12-04

--------------------------------------------------------------------------------

## Overview

A single-user service, run on the owner's Unraid server, that keeps one Spotify
playlist per calendar month. Each playlist holds the songs the owner added to
Liked Songs during that month, named in the owner's existing style
(`December '26`). It runs as one Docker container. A scheduler inside the
container syncs once a day (default 00:00 Pacific time, configurable) and when
the owner presses "Run now" on a small web page, served through the owner's
existing SWAG reverse proxy at an HTTPS subdomain.

The owner logs in to Spotify once through that page. The app stores the
resulting refresh token in its `/config` folder and uses it to get a new
short-lived access token when needed, so no further logins are needed unless
the owner revokes access.

The page shows the connection state, the current month, every monthly playlist,
a likes-per-month
chart, recently liked songs, run history with errors, a backfill tool for
missing past months, and settings. The full page contents are listed under
"Web page" in the Technical Plan.

## The Problem

The owner has kept monthly "liked this month" playlists since July 2019. There
are 65 of them, made by earlier scripts. They stop at May '25: 18 months
(June '25 to November '26) have no playlist, because the scripts had to be
started by hand and stopped being run. Six months inside the old range also
have no playlist (April '21, March '22, July '22, January '23, February '23,
December '23). The tool the owner evaluated most recently,
[afbat/spotifyplaylists](https://github.com/afbat/spotifyplaylists), has the same
flaw: it must be triggered manually.

Three constraints shape the fix:

1.  **No login-free option exists.** Spotify's app-only credentials (client ID
    and secret alone) cannot read a user's Liked Songs or write playlists. A
    user login (OAuth Authorization Code flow) is required. The practical goal
    is to log in once and never again, which a stored refresh token achieves.
2.  **Spotify's developer rules tightened in 2025 and 2026.** Since February
    2026, a Development Mode app works only while its owner has Premium, is
    limited to 5 users, and must use renamed endpoints (`POST /me/playlists`,
    `/playlists/{id}/items`); see Spotify's
    [February 2026 migration guide](https://developer.spotify.com/documentation/web-api/tutorials/february-2026-migration-guide).
    Since November 2025, login redirects must be HTTPS unless they go to a
    loopback address such as `http://127.0.0.1`; see
    [Redirect URIs](https://developer.spotify.com/documentation/web-api/concepts/redirect_uri).
    Older tools that use the removed endpoints no longer work. A test script run
    on 2026-12-03 (`spike/write_test.py`) confirmed that a new Development Mode
    app can still read Liked Songs, create a public playlist, add, read, replace
    and remove its songs, and remove it from the library (unfollow).
3.  **Playlist folders cannot be automated.** The public Web API has no folder
    endpoints. The owner will drag playlists into folders by hand.

The solution is a self-contained container that runs the sync on its own
schedule, recognises its own playlists by a stored ID and a marker in the
playlist description, and reports problems on the web page (and optionally by
push alert) so a broken login or a Spotify change does not go unnoticed for
weeks.

## Goals

*   **No manual trigger.** After the one-time login, every month that has likes
    gets its playlist created and kept up to date by scheduled runs.
*   **Correct month assignment.** A song belongs to the month that contains its
    Liked Songs `added_at` timestamp, converted to the configured timezone. A
    song liked at 23:59 local time on the last day of a month lands in that
    month, even though the run that sees it happens after midnight.
*   **The current month mirrors Liked Songs.** After each successful run, an
    open month's playlist contains exactly the songs liked that month that are
    still liked, oldest like first. Songs added to it by hand are removed.
*   **Late likes are not lost at month end.** A past month stays open until the
    first successful run that starts after the month ends, however late. That
    run syncs it one final time and locks it. This also covers a month whose
    only like came in its last minutes: the first run after the month ends
    creates, fills and locks it.
*   **Past months are left alone.** Once a month is locked, the app never
    changes its songs again. Playlists the app did not make (the 65 existing
    ones) are never changed in any way.
*   **Deleted playlists stay deleted.** If the owner deletes (unfollows) the
    playlist of an open month in Spotify, the app marks the month "Deleted" and
    stops writing to it. It comes back only when the owner presses "Recreate"
    for that month on the web page.
*   **Naming matches the existing library.** Playlists are named
    `<Full month name> '<YY>` with a straight apostrophe, for example
    `December '26`.
*   **New playlists are public.** Spotify did not apply the `public` field when
    tested on 2026-12-04 (see Open Questions), so the app neither sets nor
    shows visibility. The owner can make any playlist private by hand in the
    Spotify app, and the app keeps syncing it.
*   **The app recognises its own playlists.** It stores each month's playlist
    ID, and every playlist it creates carries a marker in its description (for
    example `[smp:2026-12]`). Renaming a playlist in Spotify does not cause a
    duplicate or an edit to the wrong playlist, and a lost `/config` folder
    does not lose track of the app's playlists.
*   **Runs are safe to repeat or interrupt.** Running twice in a row changes
    nothing the second time. A crash at any point in a run, including during a
    backfill, does not create a duplicate playlist or leave a half-filled
    playlist that is never finished.
*   **A month gets a playlist on its first like.** A month with no likes gets no
    playlist. If every like in an open month is later un-liked, its playlist is
    left in place, empty (the app never deletes playlists).
*   **Missing past months can be filled once.** A backfill shows a preview of
    every past month that has likes and no playlist (expected: June '25 to
    November '26, plus any of the six gap months and any months before July
    2019 that have likes), with song counts. It creates them only after the
    owner confirms, and finishes on the next run if it stops partway.
*   **Failures are visible.** A revoked login shows "Reconnect needed" on the
    page. Every run, including failures with a plain-language hint, is kept in
    the history. Docker's health check reports an unhealthy container. An
    optional push alert (Apprise URL; off unless configured) reports failures.
*   **The run time is a setting.** The daily run time and timezone are container
    settings, defaulting to 00:00 in `America/Los_Angeles`.
*   **Secrets stay out of the repository and image.** The client secret is a
    container setting. The refresh token lives only in `/config`.
*   **Deploys can be rolled back.** Each image is tagged with its commit, so the
    owner can pin or go back to a known-good version from the Unraid Docker tab.

## Non-Goals

*   **Playlist folders.** No public API exists. The private internal API and a
    [Spicetify](https://spicetify.app) desktop-client extension were both
    declined by the owner.
*   **More than one Spotify account.** The app serves the owner only.
*   **Extended Quota Mode or a published Spotify app.** The app stays in
    Development Mode.
*   **Spotify's private internal API** for any purpose.
*   **Changing songs in locked months,** including after a timezone change or
    after a song is un-liked and re-liked.
*   **Changing the 65 existing playlists** in any way: songs, name or
    visibility. Creating a playlist for a month that has none is not a change
    to an existing playlist.
*   **Working without Premium.** Spotify disables Development Mode apps when the
    owner's Premium lapses. The app reports the failure but cannot work around
    it.
*   **Editing container settings from the web page.** Run time, timezone,
    credentials and the alert URL are container environment variables that the
    page only displays.
*   **Setting playlist visibility.** Spotify did not apply it in testing (see
    Open Questions).
*   **Recreating deleted playlists automatically.** A deleted playlist comes
    back only through the page's "Recreate" button.
*   **Deleting playlists.** The app never deletes or unfollows a playlist.
*   **Detecting Premium status in advance.** With the scopes used, `GET /me`
    does not return the account type.

## Open Questions

None remain. The Phase 0 scripts (`spike/check_items_and_visibility.py` and
`spike/check_visibility_delay.py`) ran on 2026-12-04 and settled these:

*   **Visibility cannot be set (settled).** `PUT /v1/playlists/{id}` with
    `{"public": false}` returns HTTP 200 but changes nothing. Creating with
    `public: false` returns `public: false` in the response, yet the playlist is
    public. Both stayed public when read back after 0, 10 and 30 seconds, both by
    ID and in the playlist list, and both showed as public on the owner's
    profile in the Spotify app. The per-playlist switch and the default-for-new
    switch were therefore dropped from the design.

    This contradicts Spotify's documentation, which says `public: false` hides a
    playlist from the profile and search when the `playlist-modify-private`
    scope is granted (it was granted). See
    [Create Playlist](https://developer.spotify.com/documentation/web-api/reference/create-playlist),
    [Change Playlist Details](https://developer.spotify.com/documentation/web-api/reference/change-playlist-details)
    and [Playlists](https://developer.spotify.com/documentation/web-api/concepts/playlists).
    The February 2026 changelog lists no change to it. Developers have reported
    the same behaviour on Spotify's forum since 2022, and a 2024 Spotify fix did
    not hold for everyone; see
    [this thread](https://community.spotify.com/t5/Spotify-for-Developers/Api-to-create-a-private-playlist-doesn-t-work/td-p/5407807).
    Whether it is specific to Development Mode is unknown. If Spotify fixes it,
    the switches can be added back (Alternative P).
*   **Playlist item shape (settled).** A `GET /v1/playlists/{id}/items` entry
    has the song under `item`. The old `track` key is still present, but the
    adapter reads `item` first. The song count is under `items.total` on both the
    playlist object and the playlist list (`tracks` is also still present).
*   **Song count in the playlist list is stale (found by the check).** Right
    after 2 songs were added, the playlist object said `items.total = 2` while
    `GET /me/playlists` still said 0. The list's count is display-only. Rules
    6-9 decide "empty or not" by reading the playlist's items, never from the
    list.
*   **Re-likes (settled).** Un-liking and re-liking a song gives it a new
    `added_at` (tested: 2016-02-24 became 2026-12-04). The song moves to the
    current month's playlist. It leaves the older month's playlist only if that
    month is still open; a locked month keeps it.
*   **Deletion signal (confirmed).** After an unfollow the playlist is gone from
    `GET /me/playlists` at once, while reading it by ID still returns HTTP 200.
    Rule 2 uses the list, as designed. A new playlist appears in the list at
    once.

## Critical User Journeys (CUJs)

### CUJ 1: First setup and login

*   **Given**: The container is running on Unraid with `SPOTIFY_CLIENT_ID`,
    `SPOTIFY_CLIENT_SECRET`, `SPOTIFY_OWNER_ID` and `BASE_URL` set. SWAG serves
    `BASE_URL` over HTTPS. The Spotify app lists `BASE_URL/callback` as a
    redirect URI. No token is stored yet.
*   **When**: The owner opens the page, is sent to Spotify to sign in (see
    "Page access"), comes back signed in, presses "Connect", and approves
    playlist access on Spotify.
*   **Then**: Spotify redirects to `/callback`. The app checks the `state` value,
    exchanges the code for tokens, calls `GET /me`, and confirms the user ID
    equals `SPOTIFY_OWNER_ID`. It stores the refresh token and, because this is
    the first login, records the current month as `managed_since`. The page
    shows "Connected as timoho98". The app starts a run straight away. That run
    records the 65 existing playlists as Locked ("made before this app"),
    creates the current month's playlist if the month has likes, and creates
    nothing for older months: those wait for the backfill.

### CUJ 2: Daily sync picks up a new like

*   **Given**: Connected. The owner liked one song today. December '26 is open
    and tracked by ID.
*   **When**: The scheduled run fires at 00:00 `America/Los_Angeles`.
*   **Then**: December '26 matches the songs liked in December that are still
    liked, oldest first. The run history shows `December '26: +1 / -0`. A second
    run straight afterwards makes no Spotify writes and records "No changes".

### CUJ 3: Month end

*   **Given**: The owner liked a song at 23:59 on 31 December. December '26 is
    open (or has no playlist yet, because this was its first like).
*   **When**: The 00:00 run on 1 January starts.
*   **Then**: The run syncs December '26 one final time (creating it first if
    needed), so the 23:59 song is in it, and marks it Locked. The app never
    changes its songs again. January '27 gets no playlist until its first like.

### CUJ 4: Backfill the missing months

*   **Given**: Connected. Past months before `managed_since` have likes but no
    playlist.
*   **When**: The owner presses "Preview", checks the list of months and song
    counts, then presses "Create".
*   **Then**: The app creates one playlist per listed month, oldest first, fills it, and marks it Locked. If the backfill
    stops partway (rate limit, restart), the half-done month is finished by the
    next run, and pressing "Create" again continues with the months still
    missing. Months with no likes, and months that already have a playlist, are
    never touched.

### CUJ 5: Login revoked

*   **Given**: Connected. The owner removes the app under Spotify account
    settings, "Apps".
*   **When**: The next run tries to refresh the access token and gets
    `invalid_grant`.
*   **Then**: The run is recorded as failed with the hint "Reconnect Spotify".
    The status bar shows "Reconnect needed". `/healthz` returns 503, so the
    Unraid Docker tab shows the container as unhealthy. If an Apprise URL is
    set, one alert is sent. Scheduled runs are skipped (not recorded) until the
    owner reconnects.

### CUJ 6: Owner deletes the current month's playlist

*   **Given**: December '26 is open and tracked by ID.
*   **When**: The owner deletes it in Spotify (which unfollows it), then the next
    run fetches the owner's playlist list and the ID is not in it.
*   **Then**: The month is marked Deleted and nothing is written to it. The page
    shows a "Recreate" button on that row. Pressing it removes the month's
    record and starts a run, which creates a new December '26 playlist from the
    current likes. For a past month before `managed_since`, Recreate instead
    makes the month reappear in the backfill preview. Locked months are not
    checked for deletion; their row keeps its link.

### CUJ 7: A bad image is pushed

*   **Given**: Unraid runs `ghcr.io/<github-user>/spotify-monthly:latest`.
    A new commit on `main` breaks the app.
*   **When**: After updating, the container fails to start, or the run history
    shows new failures.
*   **Then**: The owner edits the container in the Unraid Docker tab, changes the
    tag to the previous version (for example `:1.2.0` or the previous commit
    SHA), and applies. If the newer image had already upgraded the database
    schema, the older image refuses to start and says so. The owner then
    restores the copy of `app.db` that the README tells them to make before each
    update, and starts the older image again.

## Technical Plan (Architecture)

### Stack

Python 3.13 in one process: FastAPI served by uvicorn; Jinja2 templates rendered
on the server, with htmx (one bundled script, no build step) for buttons that
update part of the page; APScheduler 3.x for the daily job; `httpx` for Spotify
calls; SQLite (Python's built-in `sqlite3`) in `/config`; Apprise for optional
alerts.

FastAPI and the scheduler share one asyncio event loop. All SQLite calls go
through a small wrapper that runs them with `asyncio.to_thread` on one
connection guarded by a lock. This keeps a slow query from blocking the event
loop and stops two writes from interleaving. Page reads wait for any write in
progress; with a few hundred rows this wait is short.

### Components

Each box is one module. Only the Spotify adapter talks to Spotify, and only the
store talks to SQLite. The sync engine is pure: it takes data and the clock in
and returns a plan, so it can be tested without network or disk.

```text
            SWAG (HTTPS)
                     |
                     v
 +-------------------------------------------+
 |  web          pages, /login, /callback,   |
 |               POST actions, /healthz      |
 +-----------+-------------------+-----------+
             |                   |
             v                   v
 +-----------------+    +-----------------+      +-----------+
 |  runner         |<---|  scheduler      |      |  alerts   |
 |  one run at a   |    |  daily cron +   |      |  Apprise  |
 |  time (lock)    |    |  run on startup |      +-----^-----+
 +--+-----+-----+--+    +-----------------+            |
    |     |     |                                      |
    |     |     +-------------------------------------+
    |     v
    |  +-----------------+     +-------------------+
    |  |  engine (pure)  |     |  auth             |
    |  |  liked songs +  |     |  token refresh,   |
    |  |  months + list  |     |  login exchange   |
    |  |  + clock -> plan|     +---------+---------+
    |  +-----------------+               |
    v                                    v
 +-----------------+             +---------------+
 |  store (SQLite) |             |  spotify      |---> api.spotify.com
 |  /config/app.db |             |  adapter      |---> accounts.spotify.com
 +-----------------+             +---------------+
```

*   **config**: reads environment variables once at startup. If any are missing
    or invalid, it exits with one message that names each missing variable and
    each invalid value (for example an unknown `TZ`).
*   **models**: plain data types shared by the engine and the other modules
    (`LikedSong`, `Playlist`, `MonthRecord`, the action types). The engine
    imports only this module and `months`.
*   **spotify adapter** (`spotify.py`): the only code that knows endpoint paths
    and response field names. Its method list is in the Detailed Implementation
    Plan, item 19. It retries rate limits and server errors a bounded number of
    times and raises typed errors. It never logs tokens, the login `code`, or
    Authorization headers.
*   **auth**: builds the authorize URL with a random `state` value, handles the
    callback, checks the owner, and stores the refresh token. The access token
    and pending `state` values are kept in memory only. The app is a
    confidential client (it holds the client secret on the server), so PKCE is
    not used.
*   **engine**: given liked songs, month records, the owner's full playlist
    list, the timezone, "now", `managed_since` and a backfill flag, it decides
    for every month what to do. The rules are in "Engine rules" below. It does no
    I/O.
*   **runner**: holds a process-wide lock so only one run (scheduled, manual,
    startup or backfill) happens at a time; a second request gets "already
    running". It fetches data through the adapter, asks the engine for a plan,
    applies the plan (reading each open month's current songs and writing only
    on a difference), and records the run.
*   **scheduler**: a cron job at `RUN_TIME` in `TZ`. At startup it also runs
    once if connected and the last successful run is more than 24 hours old.
*   **store**: SQLite access, schema creation and upgrades.
*   **alerts**: sends a message through Apprise if `APPRISE_URL` is set: on the
    first failure after a success, on "reconnect needed", and on recovery.
*   **web**: routes and templates.

### Month states and the playlist marker

Every playlist the app creates gets this description:
`Songs I liked in December 2026. Updated automatically. [smp:2026-12]`. The
bracketed part is the marker. It uses only characters that Spotify does not
HTML-escape, and the app unescapes descriptions before matching anyway. None of
the 65 existing playlists has a description, so a marker identifies the app's
own playlists without relying on their names.

A month record has one of three states:

*   **Open**: the app syncs this month's playlist on every run. The page labels
    an Open month that is already past as **Waiting to lock** (normally from the
    month end until the next scheduled run finishes); this is a label, not a
    stored state.
*   **Locked**: the app never changes this playlist's songs again. `created_by_app`
    says whether the app made it; if not, the page labels it **Made before this
    app**.
*   **Deleted**: an open month whose playlist the owner deleted. Nothing is
    written until the owner presses "Recreate".

Months with no likes and no playlist have no record. The page shows them as
grey "No likes" rows. Two or more playlists with the same month name, when the
app cannot tell which is its own, produce a "Duplicate names" warning on the run
instead of a stored state.

```text
 (no record) --create or adopt (see rules)--> Open --final sync after month end--> Locked
 (no record) --past month, playlist not made by app-------------------------------> Locked
 Open --playlist missing from the owner's playlist list--> Deleted
 Deleted --owner presses "Recreate"--> (no record)
```

A month is **past** when `month_end(month) <= run start`, where `month_end` is
the first instant of the next month in `TZ`.

`managed_since` is the month of the owner's first successful login, stored once
and never changed (after a lost database it is set again at the next login). It
separates months the app is responsible for creating on its own (at or after
`managed_since`) from older months that only the backfill creates.

### Engine rules

The engine looks at every month that has likes, a record, or an owned playlist
whose name parses as a month name. For each month it uses the first row that
applies. "Marked" means the playlist description carries this month's marker.
"Name match" means a playlist the owner owns whose name is exactly the month
name.

| # | Record | Playlists found | Month | Actions |
| --- | --- | --- | --- | --- |
| 1 | Deleted, or no playlist ID | any | any | none |
| 1b | Locked | any | any | MarkDeleted if the app made it and its ID is not in the list; otherwise none |
| 2 | Open, ID not in the owner's playlist list | any | any | MarkDeleted |
| 3 | Open, ID in the list | any | current | Sync |
| 4 | Open, ID in the list | any | past | Sync, then Lock |
| 5 | none | 2 or more marked | any | Warn "Duplicate names" |
| 6 | none | exactly 1 marked, playlist empty | current | Adopt, Sync |
| 7 | none | exactly 1 marked, playlist empty | past | Adopt, Sync, Lock |
| 8 | none | exactly 1 marked, not empty | current | Adopt, Sync |
| 9 | none | exactly 1 marked, not empty | past | Adopt as Locked |
| 10 | none | no marked; 1 or more unmarked name matches | past | Record as Locked, made before this app (ID stored only if exactly 1) |
| 11 | none | no marked; exactly 1 unmarked name match | current | Adopt, Sync |
| 12 | none | no marked; 2 or more unmarked name matches | current | Warn "Duplicate names" |
| 13 | none | none | current, has likes | Create, Sync |
| 14 | none | none | past, has likes, month >= `managed_since` or backfill flag set | Create, Sync, Lock |
| 15 | none | none | anything else | none |

Notes on the rules:

*   **Rules 1b and 2** are the deletion checks. In Spotify, deleting a playlist
    unfollows it; reading or writing it by ID still works, so the playlist list
    is the reliable signal. They run only when every page of the list was
    fetched. Rule 1b watches locked playlists the app made (added 2026-12-05:
    deleting one used to go unnoticed); a locked playlist is still never
    written to. Playlists made before this app are not watched.
*   **Restore** (a button on each Deleted month) adds the same playlist back to
    the library by ID (`PUT /v1/me/library?uris=spotify:playlist:{id}`), checks
    it with `GET /v1/me/library/contains`, and sets the record back to Locked if
    it had been locked, otherwise Open (and starts a run to sync it). Same
    playlist, same songs. **Recreate** stays as the fallback when Restore fails
    (the playlist is gone for good): it deletes the record, so the next run
    creates a new playlist from the current likes.
*   **Rules 6-9** are crash recovery. The app saves the month record right after
    Spotify confirms the playlist was created and before filling it. A marked
    playlist with no record therefore means either a crash in that small gap
    (the playlist is still empty: finish it) or a lost database (it has songs:
    keep it as it was). "Empty" comes from reading the playlist's items
    (`GET /v1/playlists/{id}/items?limit=1`, `total`), not from the playlist
    list, whose count can be stale.
*   **Rule 11** adopts a playlist the owner made by hand for the current month;
    the next sync removes any songs in it that were not liked that month.
*   **Sync** means: the desired list is the month's liked songs, oldest like
    first, with repeated songs kept once at their first like. The runner reads
    the playlist's current songs and writes only if they differ.
*   **Backfill preview** is `plan()` run with the backfill flag set and no
    writes; the preview lists the months that rule 14 would create because of
    the flag, with their song counts.

### One run, step by step

1.  Take the run lock and record the run as started, with its trigger.
2.  Get a valid access token. If Spotify answers `invalid_grant`, set
    "reconnect needed", record the run as failed, alert, and stop.
3.  Fetch all Liked Songs (about 14 requests for 670 songs). Skip entries with
    no track or no URI, and count local files (`is_local`) as skipped. Replace
    the local copy of liked songs in one transaction. A full fetch is used
    because it is the only way to see un-likes.
4.  Fetch the owner's full playlist list (about 2 requests), including each
    playlist's name, owner, description and song count (the count is for
    display only; it can lag behind). For each marked playlist with no month record,
    read its item count by ID so rules 6-9 can tell empty from not empty.
5.  Ask the engine for a plan.
6.  Apply the plan, months in date order:
    *   **Create**: `POST /v1/me/playlists` with the name, the marker
        description (no `public` field; it is ignored). Save the month record
        (`state='open'`, `created_by_app=1`) immediately, before filling.
    *   **Sync**: read the playlist's current songs. If the current list is the
        start of the desired list, add only the new songs. If it differs in any
        other way, replace the whole list. If it already matches, write
        nothing. Record the counts of songs added and removed.
    *   **Lock**: only if this month's Sync succeeded in this run.
    *   **Adopt, MarkDeleted, record as Locked, warnings**: database only.
7.  Record the run as `ok` with a one-line summary, or as `failed` with the
    error code, detail and hint. Send an alert if needed. Release the lock.

**Failure rule.** The first error from Spotify stops the run. Months already
applied stay as they are; the rest are handled by the next run. Nothing is
written unless the full Liked Songs fetch in step 3 succeeded.

**Summary format.** One part per changed month, for example
`December '26: +1 / -0; November '26: locked`, then warnings and skipped local
files. A run with no changes records `No changes`.

### Backfill

Backfill is a normal run with the backfill flag set.

*   **Preview** (`POST /backfill/preview`): a dry run of the plan with the flag,
    on freshly read likes and playlists (Spotify reads only; no run is
    recorded). It lists the months that would be created, with song counts. No Spotify
    writes.
*   **Create** (`POST /backfill/create`): a run with trigger `backfill` and the
    flag set. Each month is created, saved, filled and locked before the next
    one starts. If it stops partway, the half-done month is finished by the next
    run (rule 7), and pressing Create again continues with the months still
    missing.

### Data model (`/config/app.db`)

The container sets `umask 077`, so the database file and its journal are
readable only by the app's user. The default rollback journal is used (no WAL),
since there is only one connection.

| Table | Columns | Notes |
| --- | --- | --- |
| `meta` | `key`, `value` | `schema_version`, `managed_since` (`YYYY-MM`) |
| `token` | `refresh_token`, `owner_id`, `display_name`, `status` (`connected` or `reconnect_needed`), `updated_at` | At most one row. No row means "Not connected". |
| `months` | `month` (`YYYY-MM`, key), `playlist_id` (nullable), `state` (`open`, `locked`, `deleted`), `created_by_app`, `song_count`, `last_added`, `last_removed`, `last_synced_at`, `locked_at` | |
| `liked` | `uri` (key), `added_at` (UTC), `title`, `artists`, `album` | Replaced on every run |
| `runs` | `id`, `started_at`, `finished_at`, `trigger` (`scheduled`, `manual`, `startup`, `backfill`), `result` (`ok`, `failed`), `summary`, `error_code`, `error_detail`, `hint` | Newest 200 kept |

At startup the app creates the schema if the file is new, upgrades it step by
step if `schema_version` is older, and refuses to start if it is newer than the
code knows (the rollback case in CUJ 7).

### Connection states

| State | Stored as | Scheduled and startup runs | `POST /run` | `/healthz` |
| --- | --- | --- | --- | --- |
| Never connected | no token row, no `managed_since` | skipped silently | "Not connected" | 200 |
| Connected | token row, `status='connected'` | run | runs | 200, or 503 if no `ok` run in 48 hours |
| Reconnect needed | token row, `status='reconnect_needed'` | skipped silently | "Reconnect needed" | 503 |
| Disconnected | no token row, `managed_since` set | skipped silently | "Not connected" | 503 |

Skipped runs are not recorded in the run history and do not count for alerts.
"Disconnect" deletes the token row.

### Web page

The page reads only from SQLite; loading it never calls Spotify. While a run is
in progress, a status fragment refreshes every 3 seconds (htmx). All absolute
URLs, including the redirect URI, come from `BASE_URL`, never from request
headers. Sections, top to bottom:

1.  **Status bar**: "Connected as <display name>", "Reconnect needed" or "Not
    connected", with a Connect button when not connected; last run time and
    result; next scheduled run; "Run now" button (disabled while a run is in
    progress).
2.  **This month**: playlist name, song count, last sync time, what the last
    run changed ("+2 added, -1 removed"), a link that opens the
    playlist in Spotify; "No liked songs yet this month" when the month has no
    playlist.
3.  **Likes per month chart**: an inline SVG bar chart of liked songs per month
    (songs still liked) for the last 36 months, current month highlighted, built
    on the server.
4.  **All monthly playlists**: a table, newest month first, showing 10 rows
    with a "Show all" button. Columns: month name, song count, state (Open,
    Waiting to lock, Locked, Made before this app, Deleted), link to Spotify,
    and "Recreate" on Deleted
    rows. Months with no likes and no playlist appear as grey "No likes" rows.
5.  **Recently liked**: the 20 most recent liked songs with date, title,
    artists, and the month playlist each belongs to.
6.  **Run history**: the last 30 runs with time, trigger, result, summary, and
    a "Details" button on failed runs that shows the error detail and hint.
7.  **Backfill**: "Preview" lists the months it would create with song counts;
    "Create" confirms.
8.  **Settings**: timezone, daily run time, whether an alert URL is configured
    ("set" or "not set"; the URL itself and the client secret are never shown),
    "Send test alert", and
    "Disconnect".

#### Page access: Sign in with Spotify

The page has no password of its own and SWAG adds none. Instead the owner signs
in with Spotify (decided 2026-12-05; replaces SWAG basic auth, now Alternative
Q):

1.  A request without a valid session goes to `/signin`, which sends the
    browser to Spotify's authorize page with **no scopes**. If the browser is
    already logged in to Spotify and the app was approved before, Spotify
    returns at once.
2.  `/callback` exchanges the code, calls `GET /me`, and accepts only
    `SPOTIFY_OWNER_ID`. The sign-in token has no scopes and is thrown away: a
    sign-in never replaces the Connect login that runs use.
3.  The app sets a session cookie: the owner ID and an expiry 30 days ahead,
    signed with HMAC-SHA256. `HttpOnly`, `Secure` (when `BASE_URL` is HTTPS),
    `SameSite=Lax`. The signing key is random, created on first start and kept
    in `meta.session_secret`, so there is no setting for it. Changing
    `SPOTIFY_OWNER_ID` ends every session.

Without a session, pages redirect to `/signin`, htmx button presses get 401
with `HX-Redirect: /signin`, and other POSTs get 401. Open without a session:
`/healthz` (Docker checks it), `/signin`, `/signed-out`, `/callback` and
`/static/`. "Connect" (`/login`) needs a session, and asks for the playlist
scopes. Each login `state` records its purpose (sign-in or connect).

Callback failures (Spotify returns `error=access_denied`, an unknown or expired
`state`, or the wrong account) return HTTP 400 and store nothing. Without a
session they show the sign-in page with the hint (never the dashboard); during
a Connect by a signed-in owner they show the dashboard with a red banner.

Every POST must also carry an `Origin` header equal to `BASE_URL`'s origin; a
missing or different `Origin` gets 403. With `SameSite=Lax` cookies this blocks
cross-site button presses.

| Route | Purpose |
| --- | --- |
| `GET /` | The dashboard |
| `GET /signin` | Sign in: redirect to Spotify's authorize page, no scopes (open) |
| `GET /signed-out` | "You are signed out" page (open) |
| `POST /logout` | Delete the session cookie |
| `GET /login` | Connect: redirect to Spotify's authorize page with the playlist scopes |
| `GET /callback` | Finish a sign-in or a Connect (open); a Connect also starts a run |
| `POST /run` | Start a manual run in the background |
| `POST /backfill/preview`, `POST /backfill/create` | Backfill |
| `POST /months/{month}/recreate` | Remove a Deleted month's record and start a run |
| `POST /alerts/test` | Send a test alert |
| `POST /disconnect` | Delete the stored token |
| `GET /healthz` | Health, per "Connection states" |

### Errors shown to the owner

| Cause | Detected by | Hint on the page |
| --- | --- | --- |
| Login revoked or expired | `invalid_grant` on refresh, or a 401 that persists after one forced refresh | Reconnect Spotify. |
| Access refused | 403 | Spotify refused access. Check that your Premium is active and that your account is still on the app's user list. |
| Rate limited | 429 that does not clear after the allowed retries | Spotify is limiting requests. The next run will retry. |
| Spotify unavailable | 5xx after retries, or network errors | Spotify or the internet was unreachable. The next run will retry. |
| Wrong account at login | `GET /me` ID differs from `SPOTIFY_OWNER_ID` | You logged in as Spotify user "<id from /me>", but `SPOTIFY_OWNER_ID` is "<configured id>". Log in with the right account, or fix the setting. |
| Duplicate names | Engine rules 5 and 12 | Two playlists are named "December '26". Rename or delete one. |

### Settings (environment variables)

| Variable | Required | Default | Meaning |
| --- | --- | --- | --- |
| `SPOTIFY_CLIENT_ID` | yes | | From the Spotify developer dashboard |
| `SPOTIFY_CLIENT_SECRET` | yes | | Masked in the Unraid template |
| `SPOTIFY_OWNER_ID` | yes | | Spotify user ID allowed to connect (`timoho98`). Find it in the Spotify app: profile, Share, Copy link to profile; the ID is the part after `/user/`. |
| `BASE_URL` | yes | | For example `https://spotify.<your-domain>`, no trailing slash |
| `TZ` | no | `America/Los_Angeles` | IANA timezone for months and the run time |
| `RUN_TIME` | no | `00:00` | Daily run time, `HH:MM` in `TZ` |
| `APPRISE_URL` | no | (off) | Alert destination. Masked in the Unraid template. |
| `PUID` / `PGID` | no | `99` / `100` | Owner of `/config` files (Unraid's `nobody:users`) |
| `LOG_LEVEL` | no | `INFO` | Log detail on stdout |
| `CONFIG_DIR` | no | `/config` | Folder holding `app.db`. Only changed for local runs (for example `./config`). |

### Build and deployment

*   **Image**: `python:3.13-slim`, pinned by digest; the app installed into a
    virtual environment with `uv`; starts as root only to fix `/config`
    ownership, then runs as `PUID:PGID`; port 8000; a Docker `HEALTHCHECK`
    calls `/healthz`.
*   **GitHub Actions** on GitHub's hosted Ubuntu runners, which have Docker
    built in: lint and tests on every push; build, smoke test and push of a
    commit-SHA tag to the GitHub Container Registry (GHCR) on every push;
    `:latest` only from `main` after the smoke test; `:X.Y.Z` from git tags
    `vX.Y.Z`. The workflow logs in to GHCR with the built-in `GITHUB_TOKEN`, so
    no personal token is stored.
*   **Registry access**: the repository and the GHCR package are public (a new
    GHCR package starts private and is switched to public once, in its package
    settings). This is checked with an anonymous `docker pull` from a machine
    with no GitHub login.
*   **Unraid**: a template XML in the repository, with the container name
    `spotify-monthly`, the settings above, `/config` mapped to an appdata
    folder, and SWAG's custom Docker network.
*   **SWAG**: a `spotify-monthly.subdomain.conf` in the repository with basic
    auth enabled. SWAG's certificate must cover the subdomain.

## Alternatives Considered

The author made each rejection below during the brainstorm and drafting
sessions (recorded in `concepts_brief.md`, "Decisions by author"), except where
an entry says otherwise. Each entry gives the trade-off that decided it.

### Alternative A: App-only credentials (client ID and secret, no login)

*   **Pros**: No OAuth flow, no stored refresh token, no callback page.
*   **Cons**: Spotify's client-credentials tokens carry no user, so they cannot
    read Liked Songs or create playlists.
*   **Reason for Rejection**: Not possible with Spotify's API.

### Alternative B: Use afbat/spotifyplaylists

*   **Pros**: Existing code; no build needed.
*   **Cons**: Must be started by hand each time.
*   **Reason for Rejection**: A manual trigger is the problem this project
    exists to remove.

### Alternative C: Spotify's private internal API (to manage folders too)

*   **Pros**: Could move playlists into folders.
*   **Cons**: Needs a browser session cookie instead of OAuth; Spotify changed
    the cookie-to-token step repeatedly in 2025 to block this; likely against
    the terms; puts a full-access session cookie on the server.
*   **Reason for Rejection**: Fragility and account risk outweigh a cosmetic
    feature that takes a few seconds a month by hand.

### Alternative D: Headless container with a one-time `login` command

*   **Pros**: No public subdomain, SWAG entry, page sign-in or callback handling.
    Login uses the loopback redirect `http://127.0.0.1:8888/callback` through an
    SSH tunnel; status goes to logs and push alerts.
*   **Cons**: No dashboard, chart, playlist list, Recreate button or "Run
    now". Reconnecting needs a terminal and a tunnel.
*   **Reason for Rejection**: The owner wants to see and manage the playlists on
    a page, and SWAG already runs on the server, so the smaller attack surface
    does not justify losing the page.

### Alternative E: LAN- or VPN-only page with a paste-the-URL login

*   **Pros**: Keeps the page without a public subdomain.
*   **Cons**: After approving on Spotify, the browser fails to load
    `127.0.0.1` and the owner must paste that URL into the page. Viewing from
    outside the house needs a VPN.
*   **Reason for Rejection**: The SWAG subdomain allows a normal HTTPS redirect,
    which removes the paste step at the cost of a public page protected by a
    sign-in. (A SWAG `allow`/`deny` rule for the LAN, with no sign-in, was
    offered again on 2026-12-05 and not chosen: the owner wants access from
    outside the house without a VPN.)

### Alternative F: Find playlists by stored ID only, or by name only

*   **Pros**: ID only: renames are harmless and nothing is ever adopted by
    accident. Name only: nothing to store or lose.
*   **Cons**: ID only: a lost `/config` creates duplicates. Name only: a rename
    creates a duplicate, renaming another playlist to a month name makes the app
    edit the wrong playlist, and two equal names are ambiguous.
*   **Reason for Rejection**: Stored ID plus a description marker survives both
    renames and a lost `/config`, and the name is used only for playlists the
    app did not make.

### Alternative G: Leave songs added by hand, or add only and reconcile at month end

*   **Pros**: Removing only app-added songs keeps the owner's additions.
    Add-only during the month means fewer writes and no wrong removals after a
    partial read.
*   **Cons**: Removing only app-added songs needs per-song tracking of who added
    what. Add-only leaves un-liked songs in the playlist until month end.
*   **Reason for Rejection**: A full mirror keeps each playlist an exact record
    of the month's likes with the least state. The risk of a wrong removal is
    limited by writing nothing unless the full Liked Songs fetch succeeded; an
    open month is corrected by the next run.

### Alternative H: Run every 6 hours

*   **Pros**: A like appears in its playlist sooner.
*   **Cons**: Four times the API calls (still small).
*   **Reason for Rejection**: The month-locking rule already keeps late likes,
    so faster runs only shorten the wait; the owner prefers one run at a set,
    configurable time.

### Alternative I: Python + Flask + JSON files

*   **Pros**: Fewest concepts; state is readable in a text editor.
*   **Cons**: The liked-songs copy and run history are rewritten whole on every
    change; concurrent writes from the page and a run depend on a hand-written
    lock; no queries for the chart or table.
*   **Reason for Rejection**: Whole-file rewrites and a hand-made lock cost more
    than SQLite's single file.

### Alternative J: Go single binary + SQLite

*   **Pros**: About 20 MB image, one static binary, no runtime dependencies.
*   **Cons**: The working Python test scripts would be rewritten rather than
    reused.
*   **Reason for Rejection**: Rewriting the proven Python code costs more than a
    smaller image saves for a single-user app.

### Alternative K: Spotify wrapper library (spotipy)

*   **Pros**: Ready-made token handling and pagination.
*   **Cons**: Its endpoint coverage must be checked against the February 2026
    changes before each upgrade, and the app needs only about seven endpoints.
*   **Reason for Rejection**: A small adapter on `httpx` that uses only the
    endpoints proven by the test scripts is easier to check and to fix after
    the next API change.

### Alternative L: Scheduling with Unraid's User Scripts plugin, or a scheduled CI workflow

*   **Pros**: User Scripts: no scheduler code in the app. Scheduled workflow: no
    server needed at all.
*   **Cons**: User Scripts splits the app across the container and the Unraid
    host, and the page could not show the next run time. A scheduled workflow in
    a public repository risks leaking the token in public job logs, needs a
    personal access token to save a new refresh token, and keeps the secret
    with a third party.
*   **Reason for Rejection**: An in-container scheduler keeps scheduling, state
    and status in one unit. (The scheduled pipeline was rejected during the
    brainstorm review, for token exposure.)

### Alternative M: GitLab CI and GitLab's container registry

*   **Pros**: Built-in registry; the owner had planned to use GitLab.
*   **Cons**: The code is already hosted on GitHub; GitLab would be a second
    host, and building images there needs a `docker:dind` service.
*   **Reason for Rejection**: Rejected by author on 2026-12-04, after the code
    was pushed to GitHub: one host for code, CI and images. (GitLab CI was the
    original choice.)

### Alternative N: Private repository and registry

*   **Pros**: The code is not visible to others.
*   **Cons**: Unraid's Docker tab cannot store registry credentials, and a
    `docker login` on Unraid is lost on reboot.
*   **Reason for Rejection**: The repository holds no secrets, so a public
    project avoids a credential workaround on Unraid.

### Alternative O: Compose Manager plugin or `docker build` on the server

*   **Pros**: Compose files are familiar; building on the server needs no CI.
*   **Cons**: An extra plugin for one container; images built on the server are
    not reproducible and Unraid cannot see updates for them.
*   **Reason for Rejection**: One container added through the Docker tab from a
    CI-built image is simpler and supports rollback by tag.

### Alternative P: Public/Private switches on the page

*   **Pros**: The owner could make app-made playlists private, and pick the
    default for new ones, without opening Spotify.
*   **Cons**: Spotify did not apply the `public` field, on create or on update,
    while answering as if it worked (tested 2026-12-04), even though its
    documentation says it should work.
*   **Reason for Rejection**: The switches would show a setting that never takes
    effect. The owner accepted public playlists and can change one by hand in
    the Spotify app.

### Alternative Q: SWAG basic auth (or Authelia / Authentik) in front of the page

*   **Pros**: Nothing to build in the app; SWAG blocks every request before it
    reaches the app, so the app's own code is not exposed to the internet.
*   **Cons**: A separate password file (`.htpasswd`) to create and a second
    password to remember; the owner's other SWAG apps each use their own login
    page instead. SWAG's single-sign-on add-ons (Authelia, Authentik,
    oauth2-proxy) cannot use Spotify, which offers OAuth but not OpenID
    Connect.
*   **Reason for Rejection**: Rejected by author on 2026-12-05 in favour of
    "Sign in with Spotify" (see "Page access"): one login the owner already
    has, and it reuses the owner-ID check the Connect flow already needs. Basic
    auth was the original design.

--------------------------------------------------------------------------------

## Non-Functional Requirements

*   **Security & Privacy**: Covered in Risks & Mitigations. Logs never contain
    tokens, the login `code`, Authorization headers, or `APPRISE_URL`; a test
    checks this. The repository and image contain no secrets.
*   **Performance & Load**: One daily run for the current library makes about
    17 to 20 requests (14 for Liked Songs, 2 for the playlist list, 1-3 for open
    months). A backfill of 25 months makes about 25 creates and 25 to 50 song
    writes. Target: the page renders in under 500 ms. Expected memory: under
    150 MB.
*   **Rollout & Rollback**: Images are tagged by commit SHA, by version on
    release tags, and `:latest` from `main` after a smoke test. The database
    schema is versioned; an older image refuses to start against a newer
    database (CUJ 7).

## Risks & Mitigations

| Risk | Likelihood / impact | Mitigation | Remaining risk |
| --- | --- | --- | --- |
| Refresh token stored unencrypted in `/config` | Low / high (full playlist access) | File mode 600 through `umask 077`; never logged; owner can revoke in Spotify account settings | Anyone with root on the Unraid host can read it |
| The page is reachable from the internet, guarded only by "Sign in with Spotify" | Low / medium | Every route but `/healthz`, `/signin`, `/signed-out`, `/callback` and `/static/` needs a signed session; only `SPOTIFY_OWNER_ID` can sign in; `Origin` check and `SameSite=Lax` on every POST; the owner turns on two-factor sign-in for Spotify | Whoever controls the owner's Spotify account (or the session key in `app.db`) can use the page: see liked songs, press "Run now", Backfill, Recreate and Disconnect |
| Liked Songs change during the fetch, so a song is skipped or counted twice | Very low / low | An open month is corrected by the next run | A month locked by that same run keeps the error |
| A re-liked song gets a new date | Medium / low | Song moves to the newer month; locked months keep it (expected) | Song appears in two playlists |
| `/config` is lost | Low / low | Marker re-adopts the app's playlists; reconnect once | Run history is lost |
| Rate limit during backfill | Medium / low | Bounded retries; the half-done month finishes on the next run; Create can be pressed again | Backfill may take more than one try |
| Owner's Premium lapses | Low / high (app stops) | 403 shows the Premium hint; alert; `/healthz` 503 after 48 hours | Nothing works until Premium is restored |
| Spotify changes endpoints or Development Mode rules again | Medium / high | Endpoint paths and field names are only in the Spotify adapter; failures show in history, alerts and `/healthz` | A code change is needed |
| SQLite on Unraid's user-share layer (`/mnt/user`) | Low / medium | README recommends mapping `/config` to a cache-pool path (for example `/mnt/cache/appdata/spotify-monthly`) | Owner may keep the default path |

## Additional Resources

*   `concepts_brief.md`: brainstorm brief, review findings, and the author's
    decisions (kept locally, not in the public repository).
*   `spike/write_test.py` and its results: the API test run on 2026-12-03
    (13 of 13 steps passed).
*   `spike/list_playlists.py`: listing of the owner's existing playlists.
*   Spotify: [February 2026 migration guide](https://developer.spotify.com/documentation/web-api/tutorials/february-2026-migration-guide),
    [Redirect URIs](https://developer.spotify.com/documentation/web-api/concepts/redirect_uri),
    [Update on developer access (Feb 2026)](https://developer.spotify.com/blog/2026-02-06-update-on-developer-access-and-platform-security).

## Future Improvements

*   **Folders through a Spicetify extension** on the desktop client, if the owner
    changes their mind. The server would not change.
*   **More frequent runs** by turning `RUN_TIME` into a list of times.
*   **Editing more settings on the page** instead of in container variables.

--------------------------------------------------------------------------------

## Detailed Implementation Plan

Python package `spotify_monthly` under `src/`. Placeholders: `<github-user>` is
the owner's GitHub username in lower case (`timoho98`); `<your-domain>` is the
domain SWAG serves. Paths are relative to the repository root.

### Phases

Each phase ends with `uv run ruff check`, `uv run ruff format --check` and
`uv run pytest` passing.

| Phase | Work | Items |
| --- | --- | --- |
| 0 | Run the API check scripts against the real account; record results in this document's Open Questions (done 2026-12-04) | 1, 33 |
| 1 | Project scaffolding, config, month helpers, models, errors | 2-8, 15-18, 21, 35, 36, 41 |
| 2 | Sync engine | 22, 37 |
| 3 | Test doubles, store, Spotify adapter, auth | 19, 20, 23, 34, 38-40 |
| 4 | Runner, scheduler, alerts | 24-26, 42-44 |
| 5 | Web app, templates, chart, static files | 27-32, 45, 46 |
| 6 | Docker image, CI, Unraid template, SWAG config, README | 9-14 |
| 7 | Manual checks on the real account (Verification Plan) | none |

### Target Files to Create/Modify

#### 1. `spike/check_items_and_visibility.py` and `spike/check_visibility_delay.py` (Create; done)

*   **Type / Scope**: One-off API check scripts (Phase 0). Reuse `load_env`,
    `get_code` and `http` from `spike/write_test.py`. Requests the same four
    scopes.
*   **Proposed Changes**: Creates a test playlist named `Visibility test` with
    the marker-style description, adds two liked songs, then:
    *   prints one raw entry from `GET /v1/playlists/{id}/items?limit=50` and
        the playlist object's song-count field, to settle the item shape;
    *   calls `PUT /v1/playlists/{id}` with `{"public": false}`, reads the
        playlist back and prints `public`, then repeats with `true`;
    *   reads the description back, to confirm the marker survives unchanged;
    *   unfollows the playlist with `DELETE /v1/me/library?uris=spotify:playlist:{id}`,
        then checks that its ID is absent from `GET /v1/me/playlists`.
    Writes a summary to `spike/check_results.json` (git-ignored). The owner
    also un-likes and re-likes one old song by hand and compares its
    `added_at` before and after (printed by the script on request).
    `check_visibility_delay.py` creates one playlist with `public: false` and
    one switched to private by PUT, reads both back after 0, 10 and 30 seconds,
    asks the owner what the Spotify app shows, and writes
    `spike/visibility_results.json` (git-ignored).

#### 2. `pyproject.toml` (Create)

*   **Type / Scope**: Build configuration.
*   **Proposed Changes**:
    *   `[project]`: name `spotify-monthly`, `requires-python = ">=3.13,<3.14"`,
        dependencies `fastapi`, `uvicorn[standard]`, `jinja2`, `httpx`,
        `apscheduler>=3.10,<4` (3.x API; 4.x is a rewrite), `apprise`,
        `python-multipart`, `tzdata` (Windows has no system timezone data).
    *   `[dependency-groups] dev`: `pytest`, `pytest-asyncio`, `pytest-cov`,
        `ruff`. HTTP is mocked with httpx's built-in `MockTransport`.
    *   `[build-system]`: `requires = ["hatchling"]`,
        `build-backend = "hatchling.build"`;
        `[tool.hatch.build.targets.wheel] packages = ["src/spotify_monthly"]`.
    *   Ruff: line length 100, rules `E`, `F`, `I`, `B`, `UP`.
    *   Pytest: `asyncio_mode = "auto"`, `testpaths = ["tests"]`.
    *   Coverage: `[tool.coverage.run] branch = true`,
        `source = ["src/spotify_monthly"]`.

#### 3. `uv.lock` (Create)

*   **Type / Scope**: Dependency lock file.
*   **Proposed Changes**: Generated by `uv lock` and committed, so CI and the
    image install the same versions.

#### 4. `.python-version` (Create)

*   **Type / Scope**: Tooling.
*   **Proposed Changes**: `3.13`.

#### 5. `.gitignore` (Modify)

*   **Type / Scope**: Repository hygiene.
*   **Proposed Changes**: Keep the existing lines (`.env`, spike outputs,
    `__pycache__/`, and the drafting files `concepts_brief.md`,
    `design_draft.md`, `*_report.md`). Add `spike/check_results.json`, `.venv/`,
    `config/`, `*.db`, `*.db-journal`, `.coverage`, `htmlcov/`.

#### 6. `.gitattributes` (Create)

*   **Type / Scope**: Repository hygiene.
*   **Proposed Changes**: `* text=auto eol=lf` and `*.sh text eol=lf`, so every
    file (the entrypoint above all) keeps Unix line endings when checked out on
    Windows.

#### 7. `.env.example` (Create)

*   **Type / Scope**: Documentation of settings for local runs.
*   **Proposed Changes**: Every variable from the Settings table with an empty
    or example value and a one-line comment. For local runs: `BASE_URL=http://127.0.0.1:8000`
    and the Spotify redirect URI `http://127.0.0.1:8000/callback`.

#### 8. `.dockerignore` (Create)

*   **Type / Scope**: Build configuration.
*   **Proposed Changes**: Exclude `.env`, `*.db`, `config/`, `spike/`, `docs/`,
    `.git/`, `.venv/`, `tests/`, caches, and the drafting files.

#### 9. `Dockerfile` (Create)

*   **Type / Scope**: Container image.
*   **Proposed Changes**:
    *   Build stage, `FROM python:3.13-slim@sha256:<digest> AS build`;
        `COPY --from=ghcr.io/astral-sh/uv:<pinned version> /uv /uvx /bin/`;
        `WORKDIR /app`; copy `pyproject.toml` and `uv.lock`; run
        `uv sync --frozen --no-dev --no-install-project`; copy `src/`; run
        `uv sync --frozen --no-dev --no-editable`.
    *   Final stage, same base digest; `WORKDIR /app`; copy `/app/.venv` from
        the build stage; copy `docker/entrypoint.sh` to `/app/docker/` and
        `RUN chmod 0755 /app/docker/entrypoint.sh && command -v setpriv`
        (the build fails if `setpriv` is missing).
    *   `ENV PATH=/app/.venv/bin:$PATH TZ=America/Los_Angeles`; `EXPOSE 8000`;
        `VOLUME /config`.
    *   `HEALTHCHECK --interval=60s --timeout=5s --start-period=30s CMD python -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"`.
        (`urlopen` raises on a 503, which also exits non-zero.)
    *   `ENTRYPOINT ["/app/docker/entrypoint.sh"]`.

#### 10. `docker/entrypoint.sh` (Create)

*   **Type / Scope**: Container start script (POSIX `sh`).
*   **Proposed Changes**: `set -eu`; `umask 077`; read `PUID` (default 99) and
    `PGID` (default 100); create `/config` if missing; `chown -R` it to
    `PUID:PGID`; `chmod 700 /config`; then
    `exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups python -m spotify_monthly`.

#### 11. `.github/workflows/ci.yml` (Create)

*   **Type / Scope**: CI workflow. Runs on every push to any branch and on tags
    `v*`.
*   **Proposed Changes**: Two jobs on `ubuntu-latest`.
    *   `test`: `actions/checkout`; `astral-sh/setup-uv` (pinned version);
        `uv sync --frozen`; `uv run ruff check`; `uv run ruff format --check`;
        `uv run pytest --cov --cov-report=term --cov-fail-under=85`;
        `uv run coverage report --include="src/spotify_monthly/engine.py,src/spotify_monthly/months.py" --fail-under=100`.
    *   `build` (`needs: test`; `permissions: contents: read, packages: write`):
        fail if a `.env` or any `*.db` file is in the checkout;
        `docker/login-action` to `ghcr.io` with `github.actor` and
        `secrets.GITHUB_TOKEN`; image name
        `ghcr.io/<github-user>/spotify-monthly` (lower case);
        `docker build -t <image>:<short SHA> .`;
        smoke test: `docker run -d --name smoke` with dummy values for the
        required variables (`BASE_URL=https://example.invalid`), then for up to
        30 seconds run `docker exec smoke python -c "<the HEALTHCHECK command>"`
        every 2 seconds and fail if it never succeeds (the never-connected
        state returns 200); `docker rm -f smoke`; push the SHA tag; on `main`
        also tag and push `:latest`; on a tag `vX.Y.Z` also tag and push
        `:X.Y.Z`. Nothing is pushed if the smoke test fails.

#### 12. `unraid/spotify-monthly.xml` (Create)

*   **Type / Scope**: Unraid Docker template.
*   **Proposed Changes**: Container name `spotify-monthly`; repository
    `ghcr.io/<github-user>/spotify-monthly:latest`; network set to
    the SWAG custom network name (placeholder for the owner); port 8000 not
    published to the host (SWAG reaches it on the custom network); path
    `/config` → `/mnt/cache/appdata/spotify-monthly` (a cache-pool path by
    default, since SQLite on `/mnt/user` can have locking problems); network
    placeholder `proxynet`; every variable from the Settings table, with
    `SPOTIFY_CLIENT_SECRET` and `APPRISE_URL` marked `Mask="true"`; WebUI
    `https://spotify.<your-domain>`; overview text.

#### 13. `swag/spotify-monthly.subdomain.conf` (Create)

*   **Type / Scope**: Reverse proxy config, copied by hand into SWAG's
    `nginx/proxy-confs/`.
*   **Proposed Changes**: Based on SWAG's `_template.subdomain.conf.sample`:
    `server_name spotify.*;`, upstream app `spotify-monthly`, port 8000, proto
    `http`. No basic auth: the app's "Sign in with Spotify" is the page's login.

#### 13b. `src/spotify_monthly/session.py` and `templates/signin.html` (Create)

*   **Type / Scope**: Page access (see "Page access: Sign in with Spotify").
*   **Proposed Changes**: `Sessions(owner_id, secure)`: `load(store)` creates
    or reads `meta.session_secret`; `make(now)` returns
    `<owner_id>.<expiry unix time>.<HMAC-SHA256, base64url>`; `valid(value,
    now)` checks the signature with `hmac.compare_digest`, the owner ID and the
    expiry. `web.py` adds a middleware that requires a valid session on every
    path except the open ones, and the routes `/signin`, `/signed-out` and
    `POST /logout`. `auth.py`: `PendingLogins` stores each `state` with its
    purpose (`signin` or `connect`); `authorize_url(..., purpose)` asks for no
    scopes on a sign-in; `handle_callback` returns the purpose and saves the
    refresh token only for a connect. Tests: `tests/test_session.py`, plus
    sign-in cases in `test_auth.py` and `test_web.py`.

#### 14. `README.md` (Create)

*   **Type / Scope**: Owner documentation.
*   **Proposed Changes**:
    *   What the app does.
    *   Spotify app setup: Development Mode, redirect URI `BASE_URL/callback`,
        the owner on the user list, how to find `SPOTIFY_OWNER_ID`.
    *   GitHub: after the first workflow run, set the `spotify-monthly` package
        to public in its package settings; check with an anonymous
        `docker pull`.
    *   Unraid: install from the template; map `/config` to a cache-pool path
        such as `/mnt/cache/appdata/spotify-monthly` (SQLite on `/mnt/user` can
        have locking problems).
    *   SWAG: copy the config, make sure the certificate
        covers the subdomain.
    *   First login, backfill. Playlists are always public; to hide one, make
        it private in the Spotify app (the app keeps syncing it).
    *   Reset: Disconnect, or delete `/config/app.db`.
    *   Backup and update: copy `/config/app.db` before each image update;
        rollback steps (CUJ 7).
    *   Local runs: `uv sync`, then `uv run --env-file .env python -m spotify_monthly`.

#### 15. `src/spotify_monthly/__init__.py` (Create)

*   **Type / Scope**: Package marker.
*   **Proposed Changes**: Empty. The version lives only in image tags.

#### 16. `src/spotify_monthly/__main__.py` (Create)

*   **Type / Scope**: Entry point and wiring.
*   **Proposed Changes**: Load config (on error, print the message and exit 1).
    Set up logging: plain text to stdout, format
    `%(asctime)s %(levelname)s %(name)s %(message)s`, with ` run=<id>` appended
    to lines logged inside a run (via a context variable). Build, in order:
    `Store` → `httpx.AsyncClient` → `TokenProvider` → `SpotifyClient` →
    `Alerts` → `Runner` → `Scheduler` → `create_app(...)`. Start uvicorn on
    `0.0.0.0:8000`.

#### 17. `src/spotify_monthly/config.py` (Create)

*   **Type / Scope**: Settings.
*   **Proposed Changes**: Frozen dataclass `Config` with every variable from the
    Settings table. `load_config(environ) -> Config` collects every problem
    before raising one `ConfigError`: required values present; `TZ` loads with
    `zoneinfo.ZoneInfo`; `RUN_TIME` matches `^([01]\d|2[0-3]):[0-5]\d$`;
    `BASE_URL` starts with `https://` (or `http://127.0.0.1` for local runs)
    and has no trailing slash.

#### 18. `src/spotify_monthly/months.py` and `src/spotify_monthly/models.py` (Create)

*   **Type / Scope**: Pure helpers and shared data types.
*   **Proposed Changes**:
    *   `months.py`: `month_key(added_at_utc, tz) -> "YYYY-MM"`;
        `month_name("2026-12") -> "December '26"`;
        `parse_month_name(name) -> "YYYY-MM" | None` (exact pattern
        `^(January|February|...|December) '(\d\d)$`, years 2000-2099);
        `month_end(key, tz)` (first instant of the next month);
        `is_past(key, now, tz)` (`month_end(key, tz) <= now`);
        `marker(key) -> "[smp:2026-12]"`; `parse_marker(description) ->
        "YYYY-MM" | None` (after `html.unescape`);
        `description(key) -> "Songs I liked in December 2026. Updated automatically. [smp:2026-12]"`.
    *   `models.py`: frozen dataclasses `LikedSong(uri, added_at, title,
        artists, album)`, `Playlist(id, name, owner_id, description,
        item_count)` (`item_count` from the list: display only, can be stale),
        `MonthRecord(month, playlist_id, state, created_by_app)`, and the action
        types `Create`, `Adopt(playlist_id, locked)`, `Sync(uris)` (the desired
        list travels with the action), `Lock`, `MarkDeleted`,
        `RecordPreApp(playlist_id)`, `Warn(message)`.

#### 19. `src/spotify_monthly/spotify.py` (Create)

*   **Type / Scope**: Spotify adapter. The only module with endpoint paths and
    response field names.
*   **Proposed Changes**: `SpotifyClient(http: httpx.AsyncClient, tokens)`.
    Methods:
    *   `me()` → `GET /v1/me`.
    *   `liked_songs() -> (list[LikedSong], skipped_local: int)` →
        `GET /v1/me/tracks?limit=50`, following `next`. Skips entries whose
        `track` is null or has no `uri`; counts `is_local` entries as skipped.
    *   `my_playlists() -> list[Playlist]` → `GET /v1/me/playlists?limit=50`,
        following `next`. Count from `p["items"]["total"]` (display only; it
        can lag behind real changes).
    *   `create_playlist(name, description) -> Playlist` →
        `POST /v1/me/playlists`. No `public` field: Spotify ignores it for this
        app and every playlist is public.
    *   `item_count(id) -> int` → `GET /v1/playlists/{id}/items?limit=1`,
        returns `total`. Used for rules 6-9 (empty or not).
    *   `playlist_item_uris(id) -> list[str]` →
        `GET /v1/playlists/{id}/items?limit=50`, following `next`. URI from
        `entry["item"]["uri"]` (confirmed by Phase 0; `track` is the deprecated
        duplicate and is not read); entries with a null `item` skipped.
    *   `replace_items(id, uris)` → `PUT /v1/playlists/{id}/items` with
        `{"uris": first 100}`, then `POST` the rest in chunks of 100.
    *   `append_items(id, uris)` → `POST /v1/playlists/{id}/items` in chunks of
        100.
    *   A separate class `SpotifyAccounts(http, client_id, client_secret)` holds
        `exchange_code(code, redirect_uri)` and `refresh(refresh_token)` →
        `POST https://accounts.spotify.com/api/token` with HTTP Basic auth
        (separate so that `TokenProvider` can refresh without depending on
        `SpotifyClient`, which depends on `TokenProvider`). `invalid_grant` on
        refresh raises `AuthRevoked`; on code exchange, `LoginError`;
        `invalid_client` raises `Forbidden`.
    *   `me(access_token=None)`: the login callback passes the new access token
        directly, so nothing is cached until the account is checked.
    *   Retries: on 429, if `Retry-After` is over 120 seconds raise
        `RateLimited` at once, else wait that long; at most 3 attempts. On 5xx
        or network errors, wait 1, 2, then 4 seconds; then raise `SpotifyDown`.
        On 401, call `tokens.get(force=True)` once and retry; a second 401
        raises `AuthRevoked`. 403 raises `Forbidden`; 404 raises `NotFound`.
    *   Never sends a `market` parameter.

#### 20. `src/spotify_monthly/auth.py` (Create)

*   **Type / Scope**: Login and tokens.
*   **Proposed Changes**:
    *   `PendingLogins`: in-memory dict of `state` → expiry (10 minutes).
    *   `authorize_url(config, pending)`: scopes `user-library-read
        playlist-read-private playlist-modify-public playlist-modify-private`
        (`playlist-modify-private` lets syncing continue if the owner makes a
        playlist private by hand in the Spotify app).
    *   `handle_callback(params, ...)`: checks `error`, then `state` (unknown or
        expired → `LoginError`), exchanges the code, calls `me()`, raises
        `WrongAccount` on mismatch, saves the refresh token with
        `status='connected'`, and writes `managed_since` if absent.
    *   `TokenProvider.get(force=False)`: returns the in-memory access token,
        refreshing when it expires in 5 minutes or less, or when `force` is
        set. Saves a new refresh token if Spotify returns one. On
        `invalid_grant`, sets `status='reconnect_needed'` and raises
        `AuthRevoked`. With no token row, raises `NotConnected`.

#### 21. `src/spotify_monthly/errors.py` (Create)

*   **Type / Scope**: Error types and hints.
*   **Proposed Changes**: `SpotifyError` with subclasses `AuthRevoked`,
    `Forbidden`, `RateLimited`, `NotFound`, `SpotifyDown`; plus `WrongAccount`,
    `LoginError`, `NotConnected`, `ConfigError`, `SchemaTooNew`.
    `hint_for(error) -> str` returns the texts from the "Errors shown to the
    owner" table.

#### 22. `src/spotify_monthly/engine.py` (Create)

*   **Type / Scope**: Sync planner (pure).
*   **Proposed Changes**: `plan(liked, records, playlists, playlists_complete,
    item_counts, owner_id, tz, now, managed_since, backfill) -> list[MonthPlan]`
    (`item_counts`: real song counts read by ID for the playlists that
    `needs_item_count(records, playlists, owner_id)` returns, the marked
    playlists with no record; a missing count is treated as not empty, so a
    possibly full playlist is never refilled). A marked playlist belongs to its
    marker's month only and never counts as a name match; months after the
    current one get no actions. Here `MonthPlan` is
    `MonthPlan` holds the month and its actions in order (a `Sync` action
    carries the desired URI list). Implements the 15 rules of "Engine rules" in order, over the
    union of months with likes, months with records, and months parsed from
    owned playlist names. Rule 2 is skipped when `playlists_complete` is false.
    `preview(...)` calls `plan(..., backfill=True)` and returns
    `(month, song_count)` for months whose plan includes `Create` only because
    of the flag.

#### 23. `src/spotify_monthly/store.py` (Create)

*   **Type / Scope**: SQLite access.
*   **Proposed Changes**: `Store(path)` opens one connection
    (`check_same_thread=False`, default rollback journal), protected by a
    `threading.Lock`; every public method is `async` and runs its SQL through
    `asyncio.to_thread`. Schema version 1, DDL:
    *   `meta(key TEXT PRIMARY KEY, value TEXT NOT NULL)`
    *   `token(id INTEGER PRIMARY KEY CHECK (id = 1), refresh_token TEXT NOT
        NULL, owner_id TEXT NOT NULL, display_name TEXT, status TEXT NOT NULL
        CHECK (status IN ('connected','reconnect_needed')), updated_at TEXT NOT
        NULL)`
    *   `months(month TEXT PRIMARY KEY, playlist_id TEXT, state TEXT NOT NULL
        CHECK (state IN ('open','locked','deleted')), created_by_app INTEGER
        NOT NULL, song_count INTEGER, last_added INTEGER,
        last_removed INTEGER, last_synced_at TEXT, locked_at TEXT)`
    *   `liked(uri TEXT PRIMARY KEY, added_at TEXT NOT NULL, title TEXT,
        artists TEXT, album TEXT)`
    *   `runs(id INTEGER PRIMARY KEY, started_at TEXT NOT NULL, finished_at
        TEXT, trigger TEXT NOT NULL, result TEXT CHECK (result IN
        ('ok','failed')), summary TEXT, error_code TEXT, error_detail TEXT,
        hint TEXT)`
    `migrate()` applies numbered steps and raises `SchemaTooNew` if the stored
    version is higher than the code's. Methods for each table, including
    liked counts per month, the 20 most recent likes, the 30 most recent runs,
    and pruning runs to 200.

#### 24. `src/spotify_monthly/runner.py` (Create)

*   **Type / Scope**: Run orchestration.
*   **Proposed Changes**: `Runner(store, client, tokens, alerts, config, clock)`
    with an `asyncio.Lock`.
    *   `start(trigger, backfill=False)`: returns `AlreadyRunning` if the run
        lock is held, else starts `run()` with `asyncio.create_task` and keeps
        the task on the runner. `AlreadyRunning` is not recorded.
    *   `run(trigger, backfill)`: follows "One run, step by step". Saves the
        month record right after `create_playlist` returns. For Sync, reads
        current URIs; if equal, no write; if the current list is a prefix of
        the desired list, `append_items` the rest; else `replace_items`.
        Applies `Lock` only if that month's Sync succeeded. Stops at the first
        `SpotifyError`, records the run as failed with `hint_for`, and passes
        the result to `alerts`.
    *   `recreate(month)`: refuses unless the month is Deleted; deletes the
        record, then calls `start("manual")`.
    *   `preview()`: the backfill preview (Spotify reads only).
    *   An adopted playlist is `created_by_app` only if it carries the month's
        marker; a hand-made playlist adopted by rule 11 is not.
    *   Logging setup and the run-ID context variable live in `logs.py`, so the
        runner does not import the entry point.

    The scheduler's startup step first calls `store.close_interrupted_runs()`,
    which marks runs left unfinished by a crash or restart as failed with the
    code `interrupted` and the hint "The app was restarted during this run.
    The next run finishes the work."

#### 25. `src/spotify_monthly/scheduler.py` (Create)

*   **Type / Scope**: Scheduling.
*   **Proposed Changes**: An APScheduler `AsyncIOScheduler` with
    `CronTrigger(hour, minute, timezone=TZ)`, `misfire_grace_time=3600`,
    `coalesce=True`, calling `runner.start("scheduled")` only when the token
    status is `connected` (otherwise it does nothing and records nothing). At
    startup, if connected and the last `ok` run is older than 24 hours or there
    is none, calls `runner.start("startup")`. Exposes `next_run_time()`.

#### 26. `src/spotify_monthly/alerts.py` (Create)

*   **Type / Scope**: Notifications.
*   **Proposed Changes**: `Alerts(apprise_url)`. `notify(title, body)` does
    nothing without a URL and runs Apprise in a thread. `on_run_result(prev,
    new)` sends on the first `failed` after an `ok`, when the status becomes
    `reconnect_needed`, and on the first `ok` after a `failed`. `test()` sends a
    test message.

#### 27. `src/spotify_monthly/chart.py` (Create)

*   **Type / Scope**: Chart rendering (pure).
*   **Proposed Changes**: `likes_chart_svg(counts_by_month, current_month) ->
    str`: one bar per month for the last 36 months, current month highlighted,
    zero months as a thin baseline, a `<title>` per bar for hover text,
    `role="img"` and an `aria-label`. All text escaped.

#### 28. `src/spotify_monthly/web.py` (Create)

*   **Type / Scope**: FastAPI app and routes.
*   **Proposed Changes**: `create_app(config, store, runner, scheduler, alerts,
    pending)` with a lifespan that runs `store.migrate()`, starts the
    scheduler, and closes the HTTP client on shutdown. A dependency on every
    POST route compares `Origin` with `BASE_URL` and returns 403 if it differs
    or is missing. Routes and responses:

    | Route | Returns |
    | --- | --- |
    | `GET /` | `dashboard.html` |
    | `GET /login` | 302 to Spotify |
    | `GET /callback` | 302 to `/` on success; `dashboard.html` with an error banner and HTTP 400 on failure |
    | `POST /run` | `partials/status.html` (target `#status`) |
    | `POST /backfill/preview` | `partials/backfill.html` (target `#backfill`) |
    | `POST /backfill/create` | `partials/status.html` (target `#status`) |
    | `POST /months/{month}/recreate` | `partials/months.html` (target `#months`) |
    | `POST /alerts/test` | `partials/settings.html` (target `#settings`) |
    | `POST /disconnect` | `partials/status.html` (target `#status`) |
    | `GET /status` | `partials/status.html`, polled every 3 seconds only while a run is in progress |
    | `GET /months?all=true` | `partials/months.html` with every month ("Show all") |
    | `GET /healthz` | 200 or 503 with a one-word body, per "Connection states" |

    When a polled `/status` sees the run has finished, it answers with
    `HX-Refresh: true`, so the whole page reloads with the new results. A
    successful Recreate sends `HX-Trigger: run-started`, which makes the status
    bar start polling. The data for the page is assembled in `views.py`
    (database reads only), so the routes stay thin. uvicorn's access log is
    off: the login callback URL carries Spotify's one-time code.

#### 29. `src/spotify_monthly/templates/base.html` and `dashboard.html` (Create)

*   **Type / Scope**: Page templates.
*   **Proposed Changes**: `base.html`: HTML skeleton, CSS link, `htmx.min.js`.
    `dashboard.html`: the eight sections listed under "Web page", in that order,
    each section's dynamic part wrapped in the element the partials target.
    All buttons are htmx POSTs (no plain forms).

#### 30. `src/spotify_monthly/templates/partials/status.html`, `months.html`, `backfill.html`, `settings.html` (Create)

*   **Type / Scope**: htmx fragments.
*   **Proposed Changes**: The parts of the page that change after a POST or
    during a run, as mapped in item 28.

#### 31. `src/spotify_monthly/static/htmx.min.js` (Create)

*   **Type / Scope**: Bundled third-party script.
*   **Proposed Changes**: htmx 2.x minified, version noted in a header comment.
    Served locally so the page makes no external requests.

#### 32. `src/spotify_monthly/static/app.css` (Create)

*   **Type / Scope**: Styles.
*   **Proposed Changes**: Dark theme; a single-column layout under 700 px
    width; visible focus outlines; text and state pills meeting WCAG AA
    contrast (4.5:1), with state colours that differ in lightness as well as
    hue.

#### 33. `docs/designs/spotify_monthly_playlists.md` (Modify)

*   **Type / Scope**: This document.
*   **Proposed Changes**: Record the Phase 0 results in Open Questions; no other
    change unless the design changes.

#### 34. `tests/conftest.py` and `tests/fakes.py` (Create)

*   **Type / Scope**: Test fixtures and doubles.
*   **Proposed Changes**: `FakeSpotify` (in-memory liked songs, playlists and
    items; can be told to fail any call with 401, 403, 429 or 5xx, to omit a
    playlist from `my_playlists`, or to stop after `create_playlist` as if the
    process died); `FakeClock` (settable `now`). Fixtures: a temporary store,
    config with `TZ=America/Los_Angeles`, a runner wired to the fakes, and an
    `httpx.AsyncClient` on `ASGITransport` that sends `Origin: BASE_URL` (used
    instead of `TestClient`, so the app and the tests share one event loop).

#### 35. `tests/test_months.py` (Create)

*   **Type / Scope**: Unit tests.
*   **Proposed Changes**: 23:59 local on 31 December → December; 00:00 local on
    1 January → January; daylight-saving change days; `is_past` at exactly
    `month_end`; name format and parsing (`May '25` valid; `may '25`, `May 25`,
    `May ’25` with a curly apostrophe, `9/10/23` invalid); marker round trip,
    including an HTML-escaped description.

#### 36. `tests/test_config.py` (Create)

*   **Type / Scope**: Unit tests.
*   **Proposed Changes**: All problems reported at once; unknown `TZ`; bad
    `RUN_TIME`; `BASE_URL` with a trailing slash or plain `http://` (rejected)
    and `http://127.0.0.1` (accepted).

#### 37. `tests/test_engine.py` (Create)

*   **Type / Scope**: Unit tests, one or more per engine rule.
*   **Proposed Changes**: Each of the 15 rules, including: open month missing
    from a complete list → MarkDeleted, and no MarkDeleted when the list is
    incomplete; locked month missing → no action; marked empty past playlist →
    Adopt, Sync, Lock; marked non-empty past playlist → Adopt as Locked; past
    month with two unmarked matches → pre-app Locked with no ID; current month
    with two unmarked matches → warning; past month with likes before
    `managed_since` → no action, and with the backfill flag → Create; past month
    at `managed_since` → Create; a timezone change does not alter Locked
    months; desired order is by `added_at` and a repeated URI keeps its first
    like; `preview` excludes months that already have playlists and months with
    no likes, and includes gap months and pre-2019 months with likes.

#### 38. `tests/test_spotify.py` (Create)

*   **Type / Scope**: Adapter tests with `httpx.MockTransport`.
*   **Proposed Changes**: Paging follows `next`; playlist item URIs read from
    `item` (a fixture copied from the Phase 0 response, which also carries a
    `track` key) and null `item` entries skipped; counts read from
    `items.total`; `create_playlist` sends no `public` field;
    `replace_items` with 250 URIs sends one PUT of 100 and two POSTs of 100 and
    50; `Retry-After` of 2 seconds is waited, of 300 seconds raises at once; 5xx
    retries then `SpotifyDown`; 401 then success after one forced refresh; two
    401s raise `AuthRevoked`; no request includes `market`; captured logs
    contain no token or `code`.

#### 39. `tests/test_auth.py` (Create)

*   **Type / Scope**: Unit tests.
*   **Proposed Changes**: Unknown or expired `state` rejected; `error=access_denied`
    handled; wrong account rejected and nothing saved; first login writes
    `managed_since`, a later login does not change it; refresh at 5 minutes
    before expiry; a returned new refresh token is saved; `invalid_grant` sets
    `reconnect_needed`.

#### 40. `tests/test_store.py` (Create)

*   **Type / Scope**: Unit tests.
*   **Proposed Changes**: A new file gets schema 1; a higher `schema_version`
    raises `SchemaTooNew`; runs pruned to 200; the database file is mode 600
    under `umask 077` (skipped on Windows).

#### 41. `tests/test_models.py` (Create)

*   **Type / Scope**: Unit tests.
*   **Proposed Changes**: Action and record types are immutable and compare by
    value (guards the engine tests' equality checks).

#### 42. `tests/test_runner.py` (Create)

*   **Type / Scope**: Integration tests with fakes.
*   **Proposed Changes**: A second run makes no writes and records
    "No changes"; one new song at the end is appended, not replaced; a crash
    right after `create_playlist` leads to rule 6 or 7 on the next run, with no
    duplicate; a backfill stopped after one month's create finishes that month
    on the next run; a month locks only after a successful run that starts after
    month end; a month whose only like is at 23:59 on its last day is created,
    filled and locked by the 00:00 run; a failed Liked Songs fetch writes
    nothing; the first Spotify error stops the run and keeps earlier months'
    changes; `invalid_grant` sets reconnect needed and alerts once; concurrent
    `start()` returns `AlreadyRunning`; a marked playlist with no record whose
    list count says 0 but whose `item_count` is above 0 is adopted as Locked,
    not refilled; `recreate` removes the record and the next run creates a new playlist.

#### 43. `tests/test_scheduler.py` (Create)

*   **Type / Scope**: Unit tests.
*   **Proposed Changes**: Scheduled job does nothing while not connected or
    reconnect is needed, and records nothing; startup run when the last `ok` run
    is over 24 hours old or there is none; no startup run otherwise.

#### 44. `tests/test_alerts.py` (Create)

*   **Type / Scope**: Unit tests.
*   **Proposed Changes**: No URL → no send; first failure after success sends;
    repeated failures do not; recovery sends; reconnect needed sends.

#### 45. `tests/test_web.py` (Create)

*   **Type / Scope**: Route tests.
*   **Proposed Changes**: POST with a missing or wrong `Origin` → 403; `/healthz`
    for each row of "Connection states", including 503 after 48 hours without an
    `ok` run; the dashboard shows Waiting to lock, Made before this app,
    Deleted with a Recreate button, and never shows the client secret or the Apprise URL; callback errors show
    the banner with HTTP 400; `/login` redirect contains the four scopes and
    `BASE_URL/callback`.

#### 46. `tests/test_chart.py` (Create)

*   **Type / Scope**: Unit tests.
*   **Proposed Changes**: 36 bars; current month highlighted; a song title with
    `<` or `&` is escaped.

### Verification Plan

*   **Compilation/Build**: `uv sync --frozen`; `docker build .`
*   **Unit Tests**: `uv run pytest`
*   **Static Analysis & Linting**: `uv run ruff check`; `uv run ruff format --check`
*   **Test Coverage Requirement**: 85% line coverage overall and 100% branch
    coverage on `engine.py` and `months.py`, both enforced in CI (item 11).
*   **E2E/Integration**:
    *   Phase 0 (done 2026-12-04): `spike/check_items_and_visibility.py` and
        `spike/check_visibility_delay.py` ran; results are recorded in Open
        Questions.
    *   CI smoke test: the built image starts and `/healthz` returns 200.
    *   Anonymous `docker pull ghcr.io/<github-user>/spotify-monthly:latest`
        from a machine with no GitHub login succeeds.
    *   Manual checks on the real account after the first deploy:
        1.  Open the SWAG subdomain: it sends you to Spotify to sign in; then
            press Connect. Every playlist listed in the local `spike/playlists.json`
            (65 when it was made) shows as "Made before this app", with
            unchanged song counts.
        2.  Like a song, press Run now; it appears in the current month's
            playlist.
        3.  Un-like it, Run now; it is removed.
        4.  Add a song by hand to the current month's playlist, Run now; it is
            removed.
        5.  Backfill Preview lists every past month before `managed_since` that
            has likes and no playlist, with song counts (expected: June '25 to
            November '26, plus any gap or pre-2019 months with likes). Create;
            one playlist per listed month appears, named like `June '25`.
        6.  Make the current month's playlist private by hand in the Spotify
            app, like a song, Run now; the song is added (sync still works on a
            private playlist).
        7.  Delete (unfollow) the current month's playlist in Spotify, Run now;
            the row shows Deleted. Press Recreate; a new playlist appears.
        8.  Disconnect; the status shows "Not connected" and `/healthz` returns
            503 until reconnected.

--------------------------------------------------------------------------------

<!-- Provenance: Indicates initial structural drafting via EGM. -->

*Drafted with EGM*
