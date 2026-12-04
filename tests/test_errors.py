from spotify_monthly.errors import (
    AuthRevoked,
    Forbidden,
    SpotifyDown,
    SpotifyError,
    WrongAccount,
    code_for,
    duplicate_names_warning,
    hint_for,
)


def test_hints_match_the_design_table():
    assert hint_for(AuthRevoked()) == "Reconnect Spotify."
    assert "Premium" in hint_for(Forbidden())
    assert hint_for(SpotifyDown()).endswith("The next run will retry.")


def test_wrong_account_hint_names_both_ids():
    hint = hint_for(WrongAccount("someone", "owner"))
    assert '"someone"' in hint and '"owner"' in hint


def test_unexpected_errors_get_a_generic_hint_and_code():
    assert hint_for(KeyError("x"))
    assert code_for(KeyError("x")) == "unexpected"
    assert code_for(AuthRevoked()) == "auth_revoked"


def test_spotify_errors_share_a_base():
    assert isinstance(Forbidden(), SpotifyError)


def test_duplicate_names_warning():
    assert duplicate_names_warning("December '26") == (
        'Two playlists are named "December \'26". Rename or delete one.'
    )
