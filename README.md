# Spotify monthly playlists

Keeps one Spotify playlist per month of your liked songs, named like
`December '26`. It runs as a Docker container (built for Unraid behind SWAG),
syncs once a day, and has a web page showing status, every monthly playlist, a
likes-per-month chart, run history and a backfill tool for missing months.

How it behaves:

- **The current month mirrors your Liked Songs:** songs you un-like, or add to
  the playlist by hand, are removed on the next run.
- **Past months are locked** after one final sync once the month ends. A locked
  playlist is never changed again.
- **Playlists the app did not make are never changed.**
- **A deleted playlist stays deleted** until you press **Restore** on the page,
  which adds the same playlist (same songs) back to your library. This covers
  locked months too. If Restore fails, **Recreate** makes a new playlist from
  your current likes.
- **Playlists are public.** Spotify ignores the API's private setting, so make
  one private by hand in the Spotify app if you want; the app keeps syncing it.
- **Folders are not supported** (the Spotify API has none). Drag playlists into
  folders yourself.

The full design is in [docs/designs/spotify_monthly_playlists.md](docs/designs/spotify_monthly_playlists.md).

## Setup

### 1. Spotify app

1. Go to the [Spotify developer dashboard](https://developer.spotify.com/dashboard)
   and create an app (Web API). It stays in Development Mode, which needs
   Spotify Premium on your account.
2. Redirect URI: `https://spotify.<your-domain>/callback` (your `BASE_URL` plus
   `/callback`).
3. Under **User Management**, add your own Spotify account.
4. Note the **client ID** and **client secret**.
5. Your **owner ID**: in the Spotify app, open your profile, **Share**, **Copy
   link to profile**. The ID is the part after `/user/`.

### 2. SWAG

1. Copy [swag/spotify-monthly.subdomain.conf](swag/spotify-monthly.subdomain.conf)
   to SWAG's `/config/nginx/proxy-confs/`.
2. Make sure your certificate covers the `spotify` subdomain (SWAG's
   `SUBDOMAINS` setting), and that DNS points it at your server.
3. Restart SWAG.

No SWAG password is needed. The page has its own **Sign in with Spotify**, and
only the account set as the owner ID gets in. Anyone else who signs in is
refused. A sign-in lasts 30 days; **Log out** is at the top of the page. Since
your Spotify login guards the page, turn on two-factor sign-in for your Spotify
account.

### 3. Unraid

1. Copy [unraid/spotify-monthly.xml](unraid/spotify-monthly.xml) to
   `/boot/config/plugins/dockerMan/templates-user/my-spotify-monthly.xml`.
2. **Docker** tab, **Add Container**, pick `spotify-monthly` from the template
   list.
3. Set **Network** to the custom network SWAG is on (the template says
   `proxynet`). Don't publish port 8000.
4. Map **App data** to a cache-pool path such as
   `/mnt/cache/appdata/spotify-monthly` (SQLite on `/mnt/user` can have locking
   problems).
5. Fill in the client ID, secret, owner ID and `BASE_URL`. Apply.

### 4. First login and backfill

1. Open `https://spotify.<your-domain>`. It sends you to Spotify to sign in
   with the owner account, then shows the page. Press **Connect** and approve
   playlist access. A first run starts straight away: it creates this month's
   playlist and records your existing monthly playlists as "Made before this
   app" (they are never changed).
2. **Backfill**: press **Preview** to see the past months that have liked songs
   but no playlist, then **Create**. If it stops partway (a rate limit or a
   restart), the next run finishes the month it was on; press Create again for
   the rest.

## Updates, backups and rollback

- **Before each update**, copy `/mnt/cache/appdata/spotify-monthly/app.db`
  somewhere safe.
- Every push to `main` publishes `ghcr.io/timoho98/spotify-monthly:latest` and a
  tag with the commit's short SHA; a git tag `vX.Y.Z` also publishes `:X.Y.Z`.
- **Rollback**: edit the container, change the tag to an older version or
  commit SHA, apply. If the newer version had upgraded the database, the older
  one refuses to start and says so: restore the `app.db` copy, then start it.
- **Reset**: press **Disconnect** on the page (keeps history), or stop the
  container and delete `app.db` (the app finds its own playlists again by the
  `[smp:YYYY-MM]` marker in their descriptions).

## Problems

The page's run history shows each failure with a hint. The container's health
check turns unhealthy when the login needs reconnecting, after a disconnect, or
when there has been no successful run for 48 hours. Set `APPRISE_URL` to get
alerts.

## Publishing the image (once)

The GitHub Actions workflow builds and pushes the image. A new GHCR package
starts private: after the first run, open the package
(**github.com/timoho98 → Packages → spotify-monthly → Package settings**) and
change its visibility to **Public**, so Unraid can pull it without a login.
Check with `docker pull ghcr.io/timoho98/spotify-monthly:latest` on a machine
that is not logged in to GitHub.

## Development

Needs Python 3.13 and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run ruff check && uv run ruff format --check
uv run pytest --cov
```

Local run: copy `.env.example` to `.env`, fill it in (`BASE_URL=http://127.0.0.1:8000`,
`CONFIG_DIR=./config`), add `http://127.0.0.1:8000/callback` as a redirect URI
in the Spotify dashboard, then:

```sh
uv run --env-file .env python -m spotify_monthly
```

A local login works on your real Spotify account, like the container does.
