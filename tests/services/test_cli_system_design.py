"""Integration / smoke tests for the optional ``sd`` CLI verb (Task 15.5).

These are example-based integration tests (not property tests), mirroring
``test_cli_integration.py``: they drive the CLI's dispatch layer directly --
:func:`~prep_tracker.cli.run` with an injected
:class:`~prep_tracker.app.Application` and a fixed :class:`~prep_tracker.app.Clock`
-- against a real, temporary SQLite database, and read the rendered text via
``capsys``. No subprocess is spawned.

What is covered
---------------
* **add -> list** (Req 12.1, 12.4): an added topic is persisted and then shown
  by ``sd list`` with its confidence, initialized to 0.
* **set confidence** (Req 12.2): a valid rating is applied and persists.
* **Empty checklist** (Req 12.4): a fresh database yields the empty-checklist
  indication; a bare ``sd`` defaults to listing.
* **Rejections wired through to the service**: a duplicate name (Req 12.6), a
  missing name (Req 12.5), an out-of-range confidence (Req 12.7), and an unknown
  topic id each exit non-zero and write an error to stderr, persisting nothing.

_Requirements: 12.4_
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from prep_tracker.app import Application, Clock, build_application
from prep_tracker.cli import run


# ---------------------------------------------------------------------------
# Helpers (mirroring tests/services/test_cli_integration.py)
# ---------------------------------------------------------------------------


def make_app(tmp_path: Path) -> Application:
    """Build an Application backed by a fresh temp SQLite database."""
    return build_application(db_path=tmp_path / "prep.db")


def fixed_clock(today: date = date(2024, 1, 1)) -> Clock:
    """Return a deterministic Clock anchored on ``today`` (noon, UTC)."""
    return Clock(
        today=today,
        now=datetime(today.year, today.month, today.day, 12, 0, 0),
        tz=timezone.utc,
    )


# ---------------------------------------------------------------------------
# add -> list happy path (Req 12.1, 12.4)
# ---------------------------------------------------------------------------


def test_sd_add_then_list_shows_topic(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``sd add`` persists a topic (confidence 0) that ``sd list`` then shows."""
    app = make_app(tmp_path)
    clock = fixed_clock()

    exit_code = run(["sd", "add", "--name", "Caching"], app=app, clock=clock)
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Added" in out
    assert "Caching" in out
    assert "confidence 0/5" in out

    exit_code = run(["sd", "list"], app=app, clock=clock)
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Caching" in out
    assert "confidence 0/5" in out


# ---------------------------------------------------------------------------
# set confidence (Req 12.2) and persistence
# ---------------------------------------------------------------------------


def test_sd_set_confidence_ok_and_persists(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``sd set`` updates a topic's confidence and the change persists."""
    app = make_app(tmp_path)
    clock = fixed_clock()
    run(["sd", "add", "--name", "Caching"], app=app, clock=clock)
    capsys.readouterr()  # discard the add output

    topic_id = app.store.list_topics()[0].id
    assert topic_id is not None

    exit_code = run(
        ["sd", "set", "--id", str(topic_id), "--confidence", "3"],
        app=app,
        clock=clock,
    )
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Updated" in out
    assert "confidence 3/5" in out

    # The new confidence is persisted and shown on a subsequent list.
    exit_code = run(["sd", "list"], app=app, clock=clock)
    assert exit_code == 0
    assert "confidence 3/5" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Empty checklist (Req 12.4) and the bare-verb default
# ---------------------------------------------------------------------------


def test_sd_list_empty_on_fresh_db(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A fresh database yields the empty-checklist indication."""
    app = make_app(tmp_path)
    exit_code = run(["sd", "list"], app=app, clock=fixed_clock())
    assert exit_code == 0
    assert "No system-design topics yet." in capsys.readouterr().out


def test_sd_bare_verb_defaults_to_list(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Invoking ``sd`` with no sub-action defaults to listing the checklist."""
    app = make_app(tmp_path)
    exit_code = run(["sd"], app=app, clock=fixed_clock())
    assert exit_code == 0
    assert "No system-design topics yet." in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Rejection paths wired through to the service
# ---------------------------------------------------------------------------


def test_sd_set_out_of_range_confidence_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An out-of-range confidence is rejected (non-zero) with a confidence error (Req 12.7)."""
    app = make_app(tmp_path)
    clock = fixed_clock()
    run(["sd", "add", "--name", "Caching"], app=app, clock=clock)
    capsys.readouterr()
    topic_id = app.store.list_topics()[0].id
    assert topic_id is not None

    exit_code = run(
        ["sd", "set", "--id", str(topic_id), "--confidence", "9"],
        app=app,
        clock=clock,
    )
    assert exit_code != 0
    assert "confidence" in capsys.readouterr().err.lower()


def test_sd_set_unknown_id_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Setting confidence on an unknown id is rejected (non-zero) with a not-found error."""
    app = make_app(tmp_path)
    exit_code = run(
        ["sd", "set", "--id", "999", "--confidence", "3"],
        app=app,
        clock=fixed_clock(),
    )
    assert exit_code != 0
    assert "found" in capsys.readouterr().err.lower()


def test_sd_add_duplicate_name_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A name duplicating an existing topic (ignoring case/space) is rejected (Req 12.6)."""
    app = make_app(tmp_path)
    clock = fixed_clock()
    run(["sd", "add", "--name", "Caching"], app=app, clock=clock)
    capsys.readouterr()

    exit_code = run(["sd", "add", "--name", "  caching  "], app=app, clock=clock)
    assert exit_code != 0
    assert "name" in capsys.readouterr().err.lower()
    # Only the original topic exists; the duplicate wrote nothing.
    assert len(app.store.list_topics()) == 1


def test_sd_add_missing_name_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A whitespace-only name is rejected (non-zero) with a name error (Req 12.5)."""
    app = make_app(tmp_path)
    exit_code = run(["sd", "add", "--name", "   "], app=app, clock=fixed_clock())
    assert exit_code != 0
    assert "name" in capsys.readouterr().err.lower()
    assert app.store.list_topics() == []
