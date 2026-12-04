import dataclasses
from datetime import UTC, datetime

import pytest

from spotify_monthly.models import (
    Adopt,
    Create,
    LikedSong,
    Lock,
    MarkDeleted,
    MonthRecord,
    MonthState,
    Playlist,
    RecordPreApp,
    Sync,
    Warn,
)

EXAMPLES = [
    LikedSong("spotify:track:a", datetime(2026, 12, 1, tzinfo=UTC), "Song", "Artist", "Album"),
    Playlist("p1", "December '26", "owner", None, 3),
    MonthRecord("2026-12", "p1", MonthState.OPEN, True),
    Adopt("p1", locked=True),
    Sync(("spotify:track:a", "spotify:track:b")),
    RecordPreApp(None),
    Warn("careful"),
]


@pytest.mark.parametrize("obj", EXAMPLES, ids=lambda o: type(o).__name__)
def test_immutable(obj):
    field = dataclasses.fields(obj)[0].name
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(obj, field, None)


@pytest.mark.parametrize("obj", EXAMPLES, ids=lambda o: type(o).__name__)
def test_equal_by_value(obj):
    assert obj == dataclasses.replace(obj)
    assert hash(obj) == hash(dataclasses.replace(obj))


def test_actions_without_fields_are_equal():
    assert Create() == Create()
    assert Lock() == Lock()
    assert MarkDeleted() == MarkDeleted()
    assert Create() != Lock()


def test_different_values_differ():
    assert Sync(("a", "b")) != Sync(("b", "a"))
    assert Adopt("p1") != Adopt("p1", locked=True)


def test_month_state_stored_as_text():
    assert MonthState("locked") is MonthState.LOCKED
    assert str(MonthState.DELETED) == "deleted"
