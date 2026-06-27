"""CLI integration tests for the ``review --reveal-notes`` wiring (Task 19.3).

These are example-based integration tests (not property tests). They drive the
CLI's *dispatch* layer directly -- :func:`~prep_tracker.cli.run` with an injected
:class:`~prep_tracker.app.Application` and a fixed :class:`~prep_tracker.app.Clock`
-- against a real, temporary SQLite database (pytest's function-scoped
``tmp_path``), reading the rendered output via ``capsys``. No subprocess is
spawned.

They pin the optional notes-reveal capability (Requirement 16) at the CLI edge,
which wires :meth:`ReviewQueue.reveal_notes` into the ``review`` verb behind the
``--reveal-notes`` flag:

* **Hidden by default (Req 16.1).** ``review <id> --rating R`` (no flag) renders
  the reschedule summary *without* the stored notes -- the notes text never
  appears in the output and there is no ``Notes:`` line.
* **Revealed on request (Req 16.2).** ``review <id> --rating R --reveal-notes``
  prints the stored notes after the summary on a successful review.
* **Empty-notes indication (Req 16.3).** When the reviewed record has no notes,
  ``--reveal-notes`` prints an empty-notes indication (``Notes: (none)``) rather
  than a blank line.

Scheduling note: a ``Good`` first-success is scheduled +7 days out, so a problem
logged on ``2024-01-01`` is due ``2024-01-08``. Two fixed clocks are therefore
used -- one for logging, one (a week later) for the review -- so the record is
genuinely due when reviewed.

_Requirements: 16.1, 16.2, 16.3_
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from prep_tracker.app import Application, Clock, build_application
from prep_tracker.cli import build_parser, run


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_app(tmp_path: Path) -> Application:
    """Build an Application backed by a fresh temp SQLite database."""
    return build_application(db_path=tmp_path / "prep.db")


def fixed_clock(today: date) -> Clock:
    """Return a deterministic Clock anchored on ``today`` (noon, UTC)."""
    return Clock(
        today=today,
        now=datetime(today.year, today.month, today.day, 12, 0, 0),
        tz=timezone.utc,
    )


def _log_problem(
    app: Application,
    clock: Clock,
    capsys: pytest.CaptureFixture[str],
    *,
    title: str,
    notes: str | None,
) -> int:
    """Log a Good/Easy problem (optionally with notes) and return its store id.

    A Good first-success schedules the review +7 days out. The store-assigned id
    is read back from the shared store. The log output is discarded so the
    caller's ``capsys`` reads only the subsequent review output.
    """
    argv = [
        "log",
        "--title",
        title,
        "--rating",
        "Good",
        "--difficulty",
        "Easy",
        "--pattern",
        "Arrays",
    ]
    if notes is not None:
        argv += ["--notes", notes]

    exit_code = run(argv, app=app, clock=clock)
    assert exit_code == 0
    capsys.readouterr()  # discard the log output

    records = app.store.load_all()
    assert len(records) == 1
    record_id = records[0].id
    assert record_id is not None
    # Confirms the seeded record is due exactly on the review clock below.
    assert records[0].next_review_date == date(2024, 1, 8)
    return record_id


# ---------------------------------------------------------------------------
# Req 16.2 -- non-empty notes are revealed on an explicit --reveal-notes request
# ---------------------------------------------------------------------------


def test_review_reveal_notes_shows_stored_notes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``review --reveal-notes`` prints the stored notes after the summary (Req 16.2)."""
    app = make_app(tmp_path)
    log_clock = fixed_clock(date(2024, 1, 1))
    review_clock = fixed_clock(date(2024, 1, 8))

    record_id = _log_problem(
        app, log_clock, capsys, title="Two Sum", notes="my approach"
    )

    exit_code = run(
        ["review", str(record_id), "--rating", "Good", "--reveal-notes"],
        app=app,
        clock=review_clock,
    )

    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Reviewed" in out  # the normal summary still renders
    assert "my approach" in out  # Req 16.2 -- the stored notes are surfaced
    assert "Notes: my approach" in out


# ---------------------------------------------------------------------------
# Req 16.3 -- empty notes reveal as an empty-notes indication, not a blank line
# ---------------------------------------------------------------------------


def test_review_reveal_notes_empty_indication_when_no_notes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``review --reveal-notes`` on a note-less record shows ``(none)`` (Req 16.3)."""
    app = make_app(tmp_path)
    log_clock = fixed_clock(date(2024, 1, 1))
    review_clock = fixed_clock(date(2024, 1, 8))

    # Logged with no --notes, so the stored notes attribute is the empty string.
    record_id = _log_problem(
        app, log_clock, capsys, title="Valid Parentheses", notes=None
    )

    exit_code = run(
        ["review", str(record_id), "--rating", "Good", "--reveal-notes"],
        app=app,
        clock=review_clock,
    )

    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Reviewed" in out
    # Req 16.3 -- a distinct empty-notes indication rather than blank output.
    assert "Notes: (none)" in out


# ---------------------------------------------------------------------------
# Req 16.1 -- without the flag the notes stay hidden in the review summary
# ---------------------------------------------------------------------------


def test_review_without_reveal_flag_keeps_notes_hidden(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Plain ``review`` (no flag) never prints the stored notes (Req 16.1)."""
    app = make_app(tmp_path)
    log_clock = fixed_clock(date(2024, 1, 1))
    review_clock = fixed_clock(date(2024, 1, 8))

    record_id = _log_problem(
        app, log_clock, capsys, title="Two Sum", notes="my approach"
    )

    exit_code = run(
        ["review", str(record_id), "--rating", "Good"],
        app=app,
        clock=review_clock,
    )

    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Reviewed" in out
    # The notes are kept hidden by default: neither the text nor a Notes line.
    assert "my approach" not in out
    assert "Notes:" not in out


# ---------------------------------------------------------------------------
# Parser smoke tests for the new flag
# ---------------------------------------------------------------------------


def test_parser_review_reveal_notes_flag_defaults_false() -> None:
    """``--reveal-notes`` is an opt-in flag, defaulting to False when omitted."""
    parser = build_parser()

    args = parser.parse_args(["review", "1", "--rating", "Good"])
    assert args.command == "review"
    assert args.reveal_notes is False

    args_with_flag = parser.parse_args(
        ["review", "1", "--rating", "Good", "--reveal-notes"]
    )
    assert args_with_flag.reveal_notes is True
