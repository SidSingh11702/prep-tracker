"""Integration / smoke tests for the argparse CLI (Task 13.3).

These are example-based integration tests (not property tests). They drive the
CLI's *dispatch* layer directly -- :func:`~prep_tracker.cli.run` with an injected
:class:`~prep_tracker.app.Application` and a fixed
:class:`~prep_tracker.app.Clock` -- against a real, temporary SQLite database
(pytest's function-scoped ``tmp_path``). No subprocess is spawned: injecting the
app and clock lets the test exercise the whole imperative shell (argument
parsing -> verb handler -> service layer -> SQLite store -> text rendering)
deterministically and read the rendered output via ``capsys``.

What is covered
---------------
* **End-to-end happy path** (Req 1.1, 4.1, 5.1, 6.1): one shared ``Application``
  threads a logged problem through ``log -> queue -> review -> list ->
  dashboard``. Because a freshly logged ``Good`` first-success is scheduled 7
  days out, two fixed clocks are used -- ``2024-01-01`` for logging and
  ``2024-01-08`` for the review steps -- so the record is genuinely *due* when it
  is reviewed.
* **On-disk persistence and reload** (Req 7.4): a problem logged through one
  ``Application`` is still listed by a *second* ``Application`` built over the
  same database file, proving the write reached disk and was reloaded.
* **Validation rejection** (Req 1.1 path): a whitespace-only title reaches the
  service, is rejected with a non-zero exit code and a ``title`` error on
  stderr, and nothing is persisted.
* **Empty states**: a fresh database yields the empty-queue, empty-list and
  zero-readiness indications.
* **No verb**: invoking with no command prints usage and returns ``2``.

_Requirements: 1.1, 4.1, 5.1, 6.1, 7.4_
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from prep_tracker.app import Application, Clock, build_application
from prep_tracker.cli import build_parser, main, run


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def make_app(tmp_path: Path) -> Application:
    """Build an Application backed by a fresh temp SQLite database.

    Every service in the returned graph shares one DataStore opened at
    ``tmp_path / "prep.db"``, so state written by one ``run`` call persists into
    the next ``run`` call that reuses the same ``Application`` instance.
    """
    return build_application(db_path=tmp_path / "prep.db")


def fixed_clock(today: date = date(2024, 1, 1)) -> Clock:
    """Return a deterministic Clock anchored on ``today`` (noon, UTC).

    A fixed clock makes scheduling, the due cutoff and every windowed dashboard
    metric reproducible. ``now`` is constructed from ``today`` so ``now.date()``
    (the review due cutoff) equals ``today``; ``tz`` is UTC purely for
    determinism.
    """
    return Clock(
        today=today,
        now=datetime(today.year, today.month, today.day, 12, 0, 0),
        tz=timezone.utc,
    )


# ---------------------------------------------------------------------------
# 1. End-to-end happy path: log -> queue -> review -> list -> dashboard
# ---------------------------------------------------------------------------


def test_end_to_end_log_queue_review_list_dashboard(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Drive a single problem through every verb against one shared app.

    Validates Requirements 1.1 (log creates a record), 4.1 (the due queue),
    5.1 (the review action reschedules) and 6.1 (list shows the record), wiring
    the CLI dispatch through the real service layer and SQLite store.
    """
    app = make_app(tmp_path)
    clock = fixed_clock(date(2024, 1, 1))  # creation / list day
    clock_later = fixed_clock(date(2024, 1, 8))  # the day the review is due

    # --- log (Req 1.1) ----------------------------------------------------
    exit_code = run(
        [
            "log",
            "--title",
            "Two Sum",
            "--rating",
            "Good",
            "--difficulty",
            "Easy",
            "--pattern",
            "Arrays",
        ],
        app=app,
        clock=clock,
    )
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Logged" in out
    assert "Two Sum" in out

    # Recover the store-assigned id straight from the shared store.
    records = app.store.load_all()
    assert len(records) == 1
    record_id = records[0].id
    assert record_id is not None
    # A Good first-success schedules +7 days, so the record is due 2024-01-08
    # (and therefore NOT due on the 2024-01-01 creation day).
    assert records[0].next_review_date == date(2024, 1, 8)

    # --- queue on creation day: nothing due yet (Req 4.5 empty indication) -
    exit_code = run(["queue"], app=app, clock=clock)
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Problems due today: 0" in out
    assert "No problems due today." in out

    # --- queue on the due day: the record now appears (Req 4.1) -----------
    exit_code = run(["queue"], app=app, clock=clock_later)
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Two Sum" in out
    assert "No problems due today." not in out

    # --- review on the due day (Req 5.1) ----------------------------------
    exit_code = run(
        ["review", str(record_id), "--rating", "Good"],
        app=app,
        clock=clock_later,
    )
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Reviewed" in out
    assert "Two Sum" in out

    # After review the record is rescheduled forward, so it leaves today's
    # queue (Req 5.5): the due-day queue is empty again.
    exit_code = run(["queue"], app=app, clock=clock_later)
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "No problems due today." in out

    # --- list shows the persisted record (Req 6.1) ------------------------
    exit_code = run(["list"], app=app, clock=clock)
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Two Sum" in out

    # --- dashboard renders the readiness score ----------------------------
    exit_code = run(["dashboard"], app=app, clock=clock_later)
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Readiness score" in out


# ---------------------------------------------------------------------------
# 2. On-disk persistence and reload across Application instances (Req 7.4)
# ---------------------------------------------------------------------------


def test_data_persists_across_application_instances(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A record logged via one app is reloaded by a second app on the same db.

    Validates Requirement 7.4: the write reaches the SQLite file and a brand-new
    Application built over that same path loads it back, so ``list`` still shows
    the problem.
    """
    clock = fixed_clock(date(2024, 1, 1))

    app1 = make_app(tmp_path)
    exit_code = run(
        [
            "log",
            "--title",
            "Valid Parentheses",
            "--rating",
            "Good",
            "--difficulty",
            "Medium",
            "--pattern",
            "Stack",
        ],
        app=app1,
        clock=clock,
    )
    assert exit_code == 0
    capsys.readouterr()  # discard the log output

    # A SECOND application over the SAME database file (simulating a restart).
    app2 = build_application(db_path=tmp_path / "prep.db")
    exit_code = run(["list"], app=app2, clock=clock)
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Valid Parentheses" in out


# ---------------------------------------------------------------------------
# 3. Validation rejection reaching the service (Req 1.1 path)
# ---------------------------------------------------------------------------


def test_log_rejects_whitespace_only_title(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A whitespace-only title is rejected with a non-zero code and a title error.

    The bad title passes argparse (it is a non-empty string) and is caught by the
    service's validation, so the handler returns non-zero, writes a ``title``
    error to stderr, and persists nothing.
    """
    app = make_app(tmp_path)
    clock = fixed_clock()

    exit_code = run(
        ["log", "--title", "   ", "--rating", "Good", "--difficulty", "Easy"],
        app=app,
        clock=clock,
    )

    assert exit_code != 0
    captured = capsys.readouterr()
    assert "title" in captured.err.lower()
    # The rejected submission created no record.
    assert app.store.load_all() == []


def test_log_invalid_rating_choice_exits_via_argparse(tmp_path: Path) -> None:
    """An out-of-set --rating is rejected by argparse before any handler runs.

    argparse enforces the rating choice list and exits with code 2 (a
    ``SystemExit``) without touching the injected app or store.
    """
    app = make_app(tmp_path)
    clock = fixed_clock()

    with pytest.raises(SystemExit) as exc_info:
        run(
            ["log", "--title", "Two Sum", "--rating", "Nope", "--difficulty", "Easy"],
            app=app,
            clock=clock,
        )
    assert exc_info.value.code == 2


# ---------------------------------------------------------------------------
# 4. Empty states on a fresh database
# ---------------------------------------------------------------------------


def test_queue_empty_on_fresh_db(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty database yields the empty-queue indication (Req 4.5)."""
    app = make_app(tmp_path)
    exit_code = run(["queue"], app=app, clock=fixed_clock())
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "No problems due today." in out


def test_list_empty_on_fresh_db(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty database yields the empty-result indication (Req 6.7)."""
    app = make_app(tmp_path)
    exit_code = run(["list"], app=app, clock=fixed_clock())
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "No matching problems." in out


def test_dashboard_empty_on_fresh_db(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An empty database yields a readiness score of 0 (Req 11.9)."""
    app = make_app(tmp_path)
    exit_code = run(["dashboard"], app=app, clock=fixed_clock())
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "Readiness score: 0/100" in out


# ---------------------------------------------------------------------------
# 5. No verb supplied
# ---------------------------------------------------------------------------


def test_no_verb_prints_usage_and_returns_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Invoking with no command prints usage to stderr and returns 2.

    The no-verb branch returns before the app or clock is used, so injecting
    them is harmless.
    """
    app = make_app(tmp_path)
    exit_code = run([], app=app, clock=fixed_clock())
    assert exit_code == 2
    captured = capsys.readouterr()
    assert "usage" in captured.err.lower()


def test_main_with_no_verb_returns_2(capsys: pytest.CaptureFixture[str]) -> None:
    """``main([])`` dispatches through ``run`` and returns 2 without DB access.

    The no-verb path short-circuits before any Application is built, so this
    never touches the real data directory.
    """
    assert main([]) == 2
    captured = capsys.readouterr()
    assert "usage" in captured.err.lower()


# ---------------------------------------------------------------------------
# 6. Parser smoke test
# ---------------------------------------------------------------------------


def test_build_parser_parses_log_verb() -> None:
    """The parser wires the ``log`` verb to its handler with parsed arguments."""
    parser = build_parser()
    args = parser.parse_args(
        ["log", "--title", "Two Sum", "--rating", "Good", "--difficulty", "Easy"]
    )
    assert args.command == "log"
    assert args.title == "Two Sum"
    assert args.rating == "Good"
    assert args.difficulty == "Easy"
    assert callable(args.func)
