"""Integration / smoke tests for the optional ``star`` CLI verb (Task 16.4).

These are example-based integration tests (not property tests), mirroring
``test_cli_system_design.py``: they drive the CLI's dispatch layer directly --
:func:`~prep_tracker.cli.run` with an injected
:class:`~prep_tracker.app.Application` and a fixed :class:`~prep_tracker.app.Clock`
-- against a real, temporary SQLite database, and read the rendered text via
``capsys``. No subprocess is spawned.

What is covered
---------------
* **add -> for** (Req 13.1, 13.2): an added story is persisted and then found by
  ``star for`` using case-insensitive competency matching.
* **gaps** (Req 13.3): ``star gaps`` lists the Expected_Competencies that have no
  matching story.
* **list** (Req 13.1): a fresh database yields the empty-bank indication; after an
  add, the story is listed; a bare ``star`` defaults to listing.
* **Rejections wired through to the service** (Req 13.4, 13.5): a missing title
  and a missing competency tag each exit non-zero and write the offending field
  to stderr, persisting nothing.

_Requirements: 13.2_
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from prep_tracker.app import Application, Clock, build_application
from prep_tracker.cli import run
from prep_tracker.services.star_stories import EXPECTED_COMPETENCIES


# ---------------------------------------------------------------------------
# Helpers (mirroring tests/services/test_cli_system_design.py)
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
# add -> for happy path, case-insensitive (Req 13.1, 13.2)
# ---------------------------------------------------------------------------


def test_star_add_then_for_finds_story_case_insensitively(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``star add`` persists a story that ``star for`` then finds ignoring case."""
    app = make_app(tmp_path)
    clock = fixed_clock()

    exit_code = run(
        ["star", "add", "--title", "Led migration", "--competency", "Leadership"],
        app=app,
        clock=clock,
    )
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Added STAR story" in out
    assert "Led migration" in out
    assert "Leadership" in out

    # Querying with a differently-cased competency still finds the story (Req 13.2).
    exit_code = run(
        ["star", "for", "--competency", "leadership"], app=app, clock=clock
    )
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Led migration" in out
    assert "Leadership" in out


def test_star_for_no_match_shows_empty_indication(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``star for`` on a competency with no stories shows the empty indication."""
    app = make_app(tmp_path)
    exit_code = run(
        ["star", "for", "--competency", "Leadership"], app=app, clock=fixed_clock()
    )
    assert exit_code == 0
    assert "No STAR stories for Leadership." in capsys.readouterr().out


# ---------------------------------------------------------------------------
# gaps (Req 13.3)
# ---------------------------------------------------------------------------


def test_star_gaps_lists_uncovered_competencies(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``star gaps`` lists the Expected_Competencies with no matching story."""
    app = make_app(tmp_path)
    clock = fixed_clock()

    # With one Leadership story, every other expected competency is a gap.
    run(
        ["star", "add", "--title", "Led migration", "--competency", "Leadership"],
        app=app,
        clock=clock,
    )
    capsys.readouterr()  # discard the add output

    exit_code = run(["star", "gaps"], app=app, clock=clock)
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Behavioral gaps:" in out
    # Leadership is covered; the others remain gaps.
    assert "Leadership" not in out
    for competency in EXPECTED_COMPETENCIES:
        if competency != "Leadership":
            assert competency in out


def test_star_gaps_all_covered_shows_no_gaps(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """When every expected competency is covered, ``star gaps`` says so."""
    app = make_app(tmp_path)
    clock = fixed_clock()
    for competency in EXPECTED_COMPETENCIES:
        run(
            ["star", "add", "--title", f"Story {competency}", "--competency", competency],
            app=app,
            clock=clock,
        )
    capsys.readouterr()

    exit_code = run(["star", "gaps"], app=app, clock=clock)
    assert exit_code == 0
    assert "No behavioral gaps" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# list (Req 13.1) and the bare-verb default
# ---------------------------------------------------------------------------


def test_star_list_empty_on_fresh_db(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A fresh database yields the empty-bank indication."""
    app = make_app(tmp_path)
    exit_code = run(["star", "list"], app=app, clock=fixed_clock())
    assert exit_code == 0
    assert "No STAR stories yet." in capsys.readouterr().out


def test_star_list_shows_added_story(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``star list`` shows a previously added story."""
    app = make_app(tmp_path)
    clock = fixed_clock()
    run(
        ["star", "add", "--title", "Resolved conflict", "--competency", "Conflict"],
        app=app,
        clock=clock,
    )
    capsys.readouterr()

    exit_code = run(["star", "list"], app=app, clock=clock)
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Resolved conflict" in out
    assert "Conflict" in out


def test_star_bare_verb_defaults_to_list(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Invoking ``star`` with no sub-action defaults to listing the bank."""
    app = make_app(tmp_path)
    exit_code = run(["star"], app=app, clock=fixed_clock())
    assert exit_code == 0
    assert "No STAR stories yet." in capsys.readouterr().out


# ---------------------------------------------------------------------------
# Rejection paths wired through to the service (Req 13.4, 13.5)
# ---------------------------------------------------------------------------


def test_star_add_missing_title_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A whitespace-only title is rejected (non-zero) with a title error (Req 13.4)."""
    app = make_app(tmp_path)
    exit_code = run(
        ["star", "add", "--title", "", "--competency", "Leadership"],
        app=app,
        clock=fixed_clock(),
    )
    assert exit_code != 0
    assert "title" in capsys.readouterr().err.lower()
    # Nothing was persisted.
    assert app.store.list_star_stories() == []


def test_star_add_missing_competency_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A whitespace-only competency tag is rejected with a competency error (Req 13.5)."""
    app = make_app(tmp_path)
    exit_code = run(
        ["star", "add", "--title", "Led migration", "--competency", "   "],
        app=app,
        clock=fixed_clock(),
    )
    assert exit_code != 0
    assert "competency" in capsys.readouterr().err.lower()
    assert app.store.list_star_stories() == []
