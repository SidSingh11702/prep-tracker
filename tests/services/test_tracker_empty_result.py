"""Unit tests for the Tracker empty-result indication (Task 10.3).

Requirement 6.7: WHERE at least one filter is active and no Problem_Record
satisfies the active filters, THE Interview_Prep_Tracker SHALL display an
empty-result indication.

In the service layer that empty-result indication is the **empty list** returned
by :meth:`Tracker.list` -- the human-facing "no results" message is a
presentation concern handled by the CLI. These are deterministic unit tests
(not property-based): each drives the real
:class:`~prep_tracker.services.tracker.Tracker` over a real, temporary
SQLite-backed :class:`~prep_tracker.persistence.store.DataStore` (function-scoped
``tmp_path``) and pins one observable outcome.

Each case exercises one active-filter dimension (pattern / difficulty / status /
company), the AND-of-filters combination, the empty store, and -- for contrast,
so the empty cases are meaningful -- a filter that *does* match and therefore
returns a non-empty list.

Note on scope: the empty-result indication is specific to an *active* filter
matching nothing (Req 6.7). An empty list returned for *no* active filter would
instead be the Req 6.1 "display all records" behaviour over an empty store; the
empty-store case below therefore keeps a filter active so it is unambiguously
the Req 6.7 indication.

_Requirements: 6.7_
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from prep_tracker.domain.models import (
    Difficulty,
    ProblemRecord,
    RecallRating,
    Status,
)
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.tracker import Filters, Tracker

# ---------------------------------------------------------------------------
# Helpers
#
# ``make_record`` builds a valid, internally-consistent (unpersisted)
# ProblemRecord. Its defaults form one coherent record (Good rating -> Solved
# status, pattern "DP", company "Google", Easy difficulty); each test overrides
# only the fields it cares about. ``make_tracker`` wires a real Tracker over a
# real temp SQLite store seeded with the given records.
# ---------------------------------------------------------------------------


def make_record(
    *,
    title: str = "Two Sum",
    url: str = "",
    difficulty: Difficulty = Difficulty.Easy,
    pattern: str = "DP",
    company: str = "Google",
    notes: str = "",
    time_taken_minutes: int | None = None,
    status: Status = Status.Solved,
    most_recent_rating: RecallRating = RecallRating.Good,
    ease_factor: Decimal = Decimal("2.50"),
    interval_days: int = 7,
    repetition_count: int = 1,
    next_review_date: date = date(2024, 1, 8),
    created_date: date = date(2024, 1, 1),
    last_reviewed_at=None,
) -> ProblemRecord:
    """Construct a valid (unpersisted) ``ProblemRecord`` with ``id=None``."""
    return ProblemRecord(
        id=None,
        title=title,
        url=url,
        difficulty=difficulty,
        pattern=pattern,
        company=company,
        notes=notes,
        time_taken_minutes=time_taken_minutes,
        status=status,
        most_recent_rating=most_recent_rating,
        ease_factor=ease_factor,
        interval_days=interval_days,
        repetition_count=repetition_count,
        next_review_date=next_review_date,
        created_date=created_date,
        last_reviewed_at=last_reviewed_at,
    )


def make_tracker(tmp_path: Path, *records: ProblemRecord) -> Tracker:
    """Seed a temp SQLite-backed store with ``records`` and return a Tracker."""
    store = DataStore(tmp_path / "prep.db")
    for record in records:
        store.insert(record)
    return Tracker(store)


# ---------------------------------------------------------------------------
# 1. Active pattern filter matching nothing -> [] (Req 6.7)
# ---------------------------------------------------------------------------


def test_active_pattern_filter_matching_nothing_returns_empty_list(
    tmp_path: Path,
) -> None:
    """An active Pattern filter no record satisfies yields the empty list."""
    tracker = make_tracker(
        tmp_path,
        make_record(title="Coin Change", pattern="DP"),
        make_record(title="Word Ladder", pattern="BFS"),
    )

    result = tracker.list(Filters(pattern="Sliding Window"))

    assert result == []


# ---------------------------------------------------------------------------
# 2. Active difficulty filter matching nothing -> [] (Req 6.7)
# ---------------------------------------------------------------------------


def test_active_difficulty_filter_matching_nothing_returns_empty_list(
    tmp_path: Path,
) -> None:
    """An active Difficulty filter no record satisfies yields the empty list."""
    tracker = make_tracker(
        tmp_path,
        make_record(title="Two Sum", difficulty=Difficulty.Easy),
        make_record(title="Contains Duplicate", difficulty=Difficulty.Easy),
    )

    # Every seeded record is Easy, so filtering for Hard matches nothing.
    result = tracker.list(Filters(difficulty=Difficulty.Hard))

    assert result == []


# ---------------------------------------------------------------------------
# 3. Active status filter matching nothing -> [] (Req 6.7)
# ---------------------------------------------------------------------------


def test_active_status_filter_matching_nothing_returns_empty_list(
    tmp_path: Path,
) -> None:
    """An active Status filter no record satisfies yields the empty list."""
    tracker = make_tracker(
        tmp_path,
        make_record(title="Two Sum", status=Status.Solved, most_recent_rating=RecallRating.Good),
        make_record(title="Valid Anagram", status=Status.Solved, most_recent_rating=RecallRating.Easy),
    )

    # Every seeded record is Solved, so filtering for Failed matches nothing.
    result = tracker.list(Filters(status=Status.Failed))

    assert result == []


# ---------------------------------------------------------------------------
# 4. Active company filter matching nothing -> [] (case-insensitive miss, Req 6.7)
# ---------------------------------------------------------------------------


def test_active_company_filter_matching_nothing_returns_empty_list(
    tmp_path: Path,
) -> None:
    """An active company filter no record satisfies yields the empty list.

    Company matching is case-insensitive, so the miss must be a genuine miss
    rather than a casing artifact: "Meta" matches no "Google" record even under
    case folding (the lower-case "google" contrast below confirms the matcher
    itself works, so the empty result is meaningful).
    """
    tracker = make_tracker(
        tmp_path,
        make_record(title="Two Sum", company="Google"),
        make_record(title="LRU Cache", company="Google"),
    )

    result = tracker.list(Filters(company="Meta"))

    assert result == []
    # Contrast: a case-insensitive hit on the same data is non-empty, proving
    # the "Meta" result is a true miss and not the matcher failing outright.
    assert tracker.list(Filters(company="google")) != []


# ---------------------------------------------------------------------------
# 5. Combined filters: each alone matches, together match nothing -> [] (Req 6.7)
# ---------------------------------------------------------------------------


def test_combined_filters_with_no_common_match_returns_empty_list(
    tmp_path: Path,
) -> None:
    """AND of active filters is empty when no single record satisfies all of them.

    One record is (pattern "DP", Easy); another is (pattern "BFS", Hard). Each
    filter alone matches one record, but their conjunction -- pattern "DP" AND
    difficulty Hard -- matches neither, so the result is the empty list (Req 6.6
    produces the empty-result indication of Req 6.7).
    """
    tracker = make_tracker(
        tmp_path,
        make_record(title="Coin Change", pattern="DP", difficulty=Difficulty.Easy),
        make_record(title="Word Ladder", pattern="BFS", difficulty=Difficulty.Hard),
    )

    # Each filter on its own matches something, so the empty conjunction is
    # meaningful (it is the AND, not a degenerate dataset).
    assert tracker.list(Filters(pattern="DP")) != []
    assert tracker.list(Filters(difficulty=Difficulty.Hard)) != []

    # No record is both pattern "DP" AND Hard difficulty.
    result = tracker.list(Filters(pattern="DP", difficulty=Difficulty.Hard))

    assert result == []


# ---------------------------------------------------------------------------
# 6. Contrast / sanity: a matching active filter returns a non-empty list
# ---------------------------------------------------------------------------


def test_matching_active_filter_returns_non_empty_list(tmp_path: Path) -> None:
    """A filter that does match returns records, so the empty cases are meaningful."""
    tracker = make_tracker(
        tmp_path,
        make_record(title="Coin Change", pattern="DP"),
        make_record(title="House Robber", pattern="DP"),
        make_record(title="Word Ladder", pattern="BFS"),
    )

    result = tracker.list(Filters(pattern="DP"))

    assert result != []
    # Exactly the DP records come back (case-insensitive match on "DP").
    assert len(result) == 2
    assert {r.title for r in result} == {"Coin Change", "House Robber"}
    assert all(r.pattern.casefold() == "dp" for r in result)


# ---------------------------------------------------------------------------
# 7. Empty store + active filter -> [] (Req 6.7)
# ---------------------------------------------------------------------------


def test_empty_store_with_active_filter_returns_empty_list(tmp_path: Path) -> None:
    """With no records at all, an active filter still yields the empty list."""
    tracker = make_tracker(tmp_path)  # no records seeded

    result = tracker.list(Filters(pattern="DP"))

    assert result == []
