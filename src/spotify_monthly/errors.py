"""Error types, each with the plain-language hint shown on the web page."""


class AppError(Exception):
    """Base for every error this app raises on purpose."""

    code = "error"
    hint = "Something went wrong. See the details."


# Errors from talking to Spotify. The first one in a run stops the run.


class SpotifyError(AppError):
    code = "spotify_error"


class AuthRevoked(SpotifyError):
    code = "auth_revoked"
    hint = "Reconnect Spotify."


class Forbidden(SpotifyError):
    code = "forbidden"
    hint = (
        "Spotify refused access. Check that your Premium is active and that your account "
        "is still on the app's user list."
    )


class RateLimited(SpotifyError):
    code = "rate_limited"
    hint = "Spotify is limiting requests. The next run will retry."


class NotFound(SpotifyError):
    code = "not_found"
    hint = "Spotify could not find something the app asked for. The next run will retry."


class SpotifyDown(SpotifyError):
    code = "spotify_down"
    hint = "Spotify or the internet was unreachable. The next run will retry."


# Login and local errors.


class WrongAccount(AppError):
    code = "wrong_account"

    def __init__(self, got: str, expected: str):
        super().__init__(f"logged in as {got!r}, expected {expected!r}")
        self.got = got
        self.expected = expected

    @property
    def hint(self) -> str:  # type: ignore[override]
        return (
            f'You logged in as Spotify user "{self.got}", but SPOTIFY_OWNER_ID is '
            f'"{self.expected}". Log in with the right account, or fix the setting.'
        )


class LoginError(AppError):
    code = "login_failed"
    hint = "The Spotify login did not finish. Press Connect to try again."


class NotConnected(AppError):
    code = "not_connected"
    hint = "Not connected to Spotify. Press Connect."


class ConfigError(AppError):
    code = "config"
    hint = "A container setting is missing or wrong. Fix it in the Unraid template."

    def __init__(self, problems: list[str]):
        super().__init__("; ".join(problems))
        self.problems = problems


class SchemaTooNew(AppError):
    code = "schema_too_new"
    hint = (
        "The database was upgraded by a newer version of this app. Restore the copy of "
        "app.db made before the update, or run the newer image."
    )


def hint_for(error: BaseException) -> str:
    """The hint shown on the page for an error, including unexpected ones."""
    if isinstance(error, AppError):
        return error.hint
    return AppError.hint


def code_for(error: BaseException) -> str:
    return error.code if isinstance(error, AppError) else "unexpected"


def duplicate_names_warning(name: str) -> str:
    """Warning for engine rules 5 and 12 (not an error: the run continues)."""
    return f'Two playlists are named "{name}". Rename or delete one.'
