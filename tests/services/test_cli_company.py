"""Integration / smoke tests for the optional ``company`` CLI verb (Task 17.3).

These are example-based integration tests (not property tests), mirroring
``test_cli_system_design.py`` and ``test_cli_star.py``: they drive the CLI's
dispatch layer directly -- :func:`~prep_tracker.cli.run` with an injected
:class:`~prep_tracker.app.Application` and a fixed :class:`~prep_tracker.app.Clock`
-- against a real, temporary SQLite database, and read the rendered text via
``capsys``. No subprocess is spawned. Records are seeded through the public
``log`` verb so the test exercises the same write path a user would.

What is covered
---------------
* **Matching records, case-insensitive** (Req 14.1): seeding problems tagged
  "Google" and querying ``company --name google`` lists exactly the Google
  records (the differently-cased query still matches).
* **Per-pattern counts** (Req 14.2): the view prints the count of the matching
  records grouped by Pattern.
* **Empty result** (Req 14.3): querying a company with no matching record exits
  ``0`` and prints the empty-result indication.

_Requirements: 14.1_
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

import pytest

from prep_tracker.app import Application, Clock, build_application
from prep_tracker.cli import run


# ---------------------------------------------------------------------------
# Helpers (mirroring tests/services/test_cli_star.py)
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
    company: str,
    pattern: str = "",
    difficulty: str = "Easy",
    rating: str = "Good",
) -> None:
    """Log one problem through the public ``log`` verb."""
    argv = [
        "log",
        "--title",
        title,
        "--rating",
        rating,
        "--difficulty",
        difficulty,
        "--company",
        company,
    ]
    if pattern:
        argv += ["--pattern", pattern]
    exit_code = run(argv, app=app, clock=clock)
    assert exit_code == 0


# ---------------------------------------------------------------------------
# Matching records + per-pattern counts, case-insensitive (Req 14.1, 14.2)
# ---------------------------------------------------------------------------


def test_company_view_shows_matching_records_case_insensitively(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``company --name google`` lists the records stored as "Google" (Req 14.1)."""
    app = make_app(tmp_path)
    clock = fixed_clock()

    seed_problem(app, clock, title="Two Sum", company="Google", pattern="DP")
    seed_problem(app, clock, title="Word Ladder", company="Google", pattern="BFS")
    seed_problem(app, clock, title="LRU Cache", company="Meta", pattern="Design")
    capsys.readouterr()  # discard the log output

    # A lower-case query matches the stored "Google" tag (Req 14.1).
    exit_code = run(["company", "--name", "google"], app=app, clock=clock)
    assert exit_code == 0
    out = capsys.readouterr().out

    assert "Problems for google:" in out
    # The two Google problems appear; the Meta problem does not.
    assert "Two Sum" in out
    assert "Word Ladder" in out
    assert "LRU Cache" not in out


def test_company_view_shows_per_pattern_counts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The view prints the matching records grouped by Pattern (Req 14.2)."""
    app = make_app(tmp_path)
    clock = fixed_clock()

    seed_problem(app, clock, title="Two Sum", company="Google", pattern="DP")
    seed_problem(app, clock, title="Coin Change", company="Google", pattern="DP")
    seed_problem(app, clock, title="Word Ladder", company="Google", pattern="BFS")
    # A non-matching record with the same Pattern must not inflate the counts.
    seed_problem(app, clock, title="LRU Cache", company="Meta", pattern="DP")
    capsys.readouterr()

    exit_code = run(["company", "--name", "Google"], app=app, clock=clock)
    assert exit_code == 0
    out = capsys.readouterr().out

    assert "Pattern counts:" in out
    # DP has two matching Google records (the Meta DP record is excluded); BFS one.
    assert "DP: 2" in out
    assert "BFS: 1" in out


def test_company_view_renders_empty_pattern_as_none_label(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A matching record with no Pattern is grouped under the "(none)" label (Req 14.2)."""
    app = make_app(tmp_path)
    clock = fixed_clock()

    # No --pattern -> the stored Pattern is the empty string.
    seed_problem(app, clock, title="Mystery", company="Google")
    capsys.readouterr()

    exit_code = run(["company", "--name", "google"], app=app, clock=clock)
    assert exit_code == 0
    out = capsys.readouterr().out

    assert "(none): 1" in out
    # The per-record line renders the empty pattern via the shared dash helper.
    assert "pattern=-" in out


# ---------------------------------------------------------------------------
# Empty-result indication (Req 14.3)
# ---------------------------------------------------------------------------


def test_company_view_no_match_shows_empty_indication(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A company no record matches exits 0 with the empty-result indication (Req 14.3)."""
    app = make_app(tmp_path)
    clock = fixed_clock()

    seed_problem(app, clock, title="Two Sum", company="Google", pattern="DP")
    capsys.readouterr()

    exit_code = run(["company", "--name", "Amazon"], app=app, clock=clock)
    # The read succeeded -- there was simply nothing to show -- so exit 0.
    assert exit_code == 0
    out = capsys.readouterr().out
    assert "No problems found for company Amazon." in out


def test_company_view_empty_on_fresh_db(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Querying a company on a fresh database yields the empty-result indication."""
    app = make_app(tmp_path)
    exit_code = run(["company", "--name", "Google"], app=app, clock=fixed_clock())
    assert exit_code == 0
    assert "No problems found for company Google." in capsys.readouterr().out
