"""Integration / smoke tests for the optional ``weakness`` CLI verb (Task 18.3).

These are example-based integration tests (not property tests), mirroring
``test_cli_company.py``: they drive the CLI's dispatch layer directly --
:func:`~prep_tracker.cli.run` with an injected
:class:`~prep_tracker.app.Application` and a fixed :class:`~prep_tracker.app.Clock`
-- against a real, temporary SQLite database, and read the rendered text via
``capsys``. No subprocess is spawned. Records are seeded through the public
``log`` verb so the test exercises the same write path a user would; because
``log`` sets the most-recent Recall_Rating from ``--rating``, logging with
``--rating Again`` yields a failed (Again) most-recent rating that drives the
failure-rate ranking.

What is covered
---------------
* **Ranked ordering** (Req 15.2): seeding patterns with a clear failure-rate
  spread (BFS 100%, DP 50%, Greedy 0%) and asserting the rendered rows appear in
  failure-rate-descending order.
* **Empty report** (Req 15.3): running ``weakness`` against a fresh database
  exits ``0`` and prints the empty-report indication.

_Requirements: 15.2_
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from prep_tracker.app import Application, Clock, build_application
from prep_tracker.cli import run


# ---------------------------------------------------------------------------
# Helpers (mirroring tests/services/test_cli_company.py)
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


def seed_problem(
    app: Application,
    clock: Clock,
    *,
    title: str,
    pattern: str,
    rating: str,
    difficulty: str = "Easy",
) -> None:
    """Log one problem through the public ``log`` verb.

    ``rating`` becomes the record's most-recent Recall_Rating, so pass
    ``"Again"`` to make the record count as a failure in the weakness report.
    """
    argv = [
        "log",
        "--title",
        title,
        "--rating",
        rating,
        "--difficulty",
        difficulty,
        "--pattern",
        pattern,
    ]
    exit_code = run(argv, app=app, clock=clock)
    assert exit_code == 0


# ---------------------------------------------------------------------------
# Ranked ordering (Req 15.2)
# ---------------------------------------------------------------------------


def test_weakness_report_orders_by_failure_rate_descending(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Patterns are listed by failure rate, highest first (Req 15.2).

    Seeds: DP has one Again + one Good (50%), BFS one Again (100%), Greedy one
    Good (0%). The rendered order must be BFS, then DP, then Greedy.
    """
    app = make_app(tmp_path)
    clock = fixed_clock()

    seed_problem(app, clock, title="Coin Change", pattern="DP", rating="Again")
    seed_problem(app, clock, title="Two Sum", pattern="DP", rating="Good")
    seed_problem(app, clock, title="Word Ladder", pattern="BFS", rating="Again")
    seed_problem(app, clock, title="Jump Game", pattern="Greedy", rating="Good")
    capsys.readouterr()  # discard the log output

    exit_code = run(["weakness"], app=app, clock=clock)
    assert exit_code == 0
    out = capsys.readouterr().out

    # Header and per-row content (Req 15.1 rate, Req 15.2 ranking).
    assert "Weakness report (highest failure rate first):" in out
    assert "BFS: 100% failed (1 problem(s))" in out
    assert "DP: 50% failed (2 problem(s))" in out
    assert "Greedy: 0% failed (1 problem(s))" in out

    # The decisive check: rows appear in failure-rate-descending order.
    assert out.index("BFS") < out.index("DP") < out.index("Greedy")


def test_weakness_report_excludes_empty_pattern_records(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A record with no Pattern is not ranked (Req 15.1 / 15.3 exclusion)."""
    app = make_app(tmp_path)
    clock = fixed_clock()

    seed_problem(app, clock, title="Word Ladder", pattern="BFS", rating="Again")
    # No --pattern -> empty-string Pattern, which belongs to no group.
    argv = [
        "log",
        "--title",
        "Mystery",
        "--rating",
        "Again",
        "--difficulty",
        "Easy",
    ]
    assert run(argv, app=app, clock=clock) == 0
    capsys.readouterr()

    exit_code = run(["weakness"], app=app, clock=clock)
    assert exit_code == 0
    out = capsys.readouterr().out

    # Only the BFS row is ranked; the untagged problem does not appear.
    assert "BFS: 100% failed (1 problem(s))" in out
    assert "Mystery" not in out


# ---------------------------------------------------------------------------
# Empty-report indication (Req 15.3)
# ---------------------------------------------------------------------------


def test_weakness_report_empty_on_fresh_db(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``weakness`` on a fresh database exits 0 with the empty indication (Req 15.3)."""
    app = make_app(tmp_path)
    exit_code = run(["weakness"], app=app, clock=fixed_clock())
    assert exit_code == 0
    assert "No weakness data yet." in capsys.readouterr().out
