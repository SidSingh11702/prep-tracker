"""Unit tests for the Company-Specific View (Task 17.2, Requirement 14).

These are deterministic example-based unit tests (not property-based) for the
company view, which has two entry points that this module exercises together:

* :func:`~prep_tracker.services.company_view.company_view` -- the pure
  functional core. It is tested directly over small, hand-built
  ``ProblemRecord`` lists (no database), which makes each rule fast and
  unambiguous to pin.
* :class:`~prep_tracker.services.company_view.CompanyViewService` -- the thin
  shell whose only I/O is ``DataStore.load_all()``. One integration test drives
  it over a real, temporary SQLite store and asserts it agrees with the pure
  function, so the two can never silently diverge.

The cases map one-to-one onto Requirement 14's acceptance criteria:

* **Req 14.1** -- a selected company matches every record whose company tag is
  equal *without regard to letter case* (``casefold``), and nothing else.
* **Req 14.2** -- the matching records are counted grouped by Pattern, counting
  only the matching records; the empty-string Pattern forms its own group (this
  module does not exclude empty Patterns, per the source's documented decision),
  so the per-Pattern counts sum to the number of matching records.
* **Req 14.3** -- when nothing matches, the view is flagged empty (empty
  ``records``, empty ``pattern_counts``, ``is_empty`` True) -- the empty-result
  indication.

_Requirements: 14.1, 14.2, 14.3_
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from prep_tracker.domain.models import (
    Difficulty,
    ProblemRecord,
    RecallRating,
    Status,
)
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.company_view import (
    CompanyView,
    CompanyViewService,
    company_view,
)

# ---------------------------------------------------------------------------
# Helper
#
# ``make_record`` builds one valid, internally-consistent (unpersisted)
# ProblemRecord. The fields the company view actually reads -- ``title`` (for
# identity in assertions), ``company`` (the match key) and ``pattern`` (the
# grouping key) -- are the only ones a test typically overrides; every other
# field has a coherent default (Good rating -> Solved status, default SRS
# fields) so the record is realistic and round-trips cleanly through the store.
# ---------------------------------------------------------------------------


def make_record(
    *,
    title: str = "Two Sum",
    company: str = "Google",
    pattern: str = "DP",
    id: int | None = None,
    difficulty: Difficulty = Difficulty.Easy,
    status: Status = Status.Solved,
    most_recent_rating: RecallRating = RecallRating.Good,
    ease_factor: Decimal = Decimal("2.50"),
    interval_days: int = 7,
    repetition_count: int = 1,
    next_review_date: date = date(2024, 1, 8),
    created_date: date = date(2024, 1, 1),
    notes: str = "",
    url: str = "",
    time_taken_minutes: int | None = None,
    last_reviewed_at=None,
) -> ProblemRecord:
    """Construct a valid ``ProblemRecord`` (``id=None`` unless given)."""
    return ProblemRecord(
        id=id,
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


# ===========================================================================
# Req 14.1 -- Case-insensitive company matching
# ===========================================================================


def test_matches_company_case_insensitively_lowercase_query() -> None:
    """A lower-case query matches every casing variant of that company (Req 14.1).

    Three records tag the company as "Google", "google" and "GOOGLE"; a fourth
    is "Meta". Selecting "google" returns exactly the three Google variants and
    flags the view non-empty.
    """
    records = [
        make_record(title="A", company="Google"),
        make_record(title="B", company="google"),
        make_record(title="C", company="GOOGLE"),
        make_record(title="D", company="Meta"),
    ]

    view = company_view(records, "google")

    assert [r.title for r in view.records] == ["A", "B", "C"]
    assert view.is_empty is False


def test_matches_company_case_insensitively_uppercase_query() -> None:
    """An upper-case query matches the same set as the lower-case one (Req 14.1)."""
    records = [
        make_record(title="A", company="Google"),
        make_record(title="B", company="google"),
        make_record(title="C", company="GOOGLE"),
        make_record(title="D", company="Meta"),
    ]

    view = company_view(records, "GOOGLE")

    assert {r.title for r in view.records} == {"A", "B", "C"}
    assert view.is_empty is False


def test_matches_company_case_insensitively_mixed_case_query() -> None:
    """A mixed-case query ("mEtA") matches the "Meta" record (Req 14.1)."""
    records = [
        make_record(title="A", company="Google"),
        make_record(title="B", company="google"),
        make_record(title="C", company="GOOGLE"),
        make_record(title="D", company="Meta"),
    ]

    view = company_view(records, "mEtA")

    assert [r.title for r in view.records] == ["D"]
    assert view.is_empty is False


def test_matching_records_preserve_input_order() -> None:
    """The matching records keep their input (load_all/id) order (Req 14.1).

    The Google variants are interleaved with non-matching records; the result
    must list them in their original relative order, not regrouped.
    """
    records = [
        make_record(title="first", company="GOOGLE"),
        make_record(title="skip-1", company="Meta"),
        make_record(title="second", company="google"),
        make_record(title="skip-2", company="Amazon"),
        make_record(title="third", company="Google"),
    ]

    view = company_view(records, "google")

    assert [r.title for r in view.records] == ["first", "second", "third"]


# ===========================================================================
# Req 14.2 -- Per-Pattern grouping of the matching records
# ===========================================================================


def test_pattern_counts_group_matching_records_including_empty_pattern() -> None:
    """Matching records are counted by Pattern, empty Pattern as its own group (Req 14.2).

    Four Google records carry Patterns "DP", "DP", "BFS" and "" so the grouped
    counts are ``{"": 1, "BFS": 1, "DP": 2}``. A non-matching Meta record also
    tagged "DP" must NOT inflate the DP count -- only matching records are
    grouped.
    """
    records = [
        make_record(title="P1", company="Google", pattern="DP"),
        make_record(title="P2", company="Google", pattern="DP"),
        make_record(title="P3", company="Google", pattern="BFS"),
        make_record(title="P4", company="Google", pattern=""),
        # Same Pattern, different company -> must be excluded from the counts.
        make_record(title="Other", company="Meta", pattern="DP"),
    ]

    view = company_view(records, "google")

    assert view.pattern_counts == {"": 1, "BFS": 1, "DP": 2}


def test_pattern_counts_sum_equals_number_of_matching_records() -> None:
    """The per-Pattern counts account for every matching record (Req 14.2).

    ``sum(pattern_counts.values())`` must equal ``len(records)`` -- nothing is
    dropped or double-counted, including the empty-Pattern group.
    """
    records = [
        make_record(title="P1", company="Google", pattern="DP"),
        make_record(title="P2", company="Google", pattern="DP"),
        make_record(title="P3", company="Google", pattern="BFS"),
        make_record(title="P4", company="Google", pattern=""),
        make_record(title="Other", company="Meta", pattern="DP"),
    ]

    view = company_view(records, "Google")

    assert sum(view.pattern_counts.values()) == len(view.records)
    assert len(view.records) == 4


# ===========================================================================
# Req 14.3 -- Empty-result indication
# ===========================================================================


def test_no_matching_company_is_flagged_empty() -> None:
    """A company no record matches yields the empty-result indication (Req 14.3).

    ``is_empty`` is True and both ``records`` and ``pattern_counts`` are empty.
    """
    records = [
        make_record(title="A", company="Google"),
        make_record(title="B", company="Meta"),
    ]

    view = company_view(records, "Amazon")

    assert view.is_empty is True
    assert view.records == []
    assert view.pattern_counts == {}


def test_empty_input_list_is_flagged_empty() -> None:
    """An empty record set yields the empty-result indication (Req 14.3)."""
    view = company_view([], "Google")

    assert view.is_empty is True
    assert view.records == []
    assert view.pattern_counts == {}


# ===========================================================================
# The requested company is echoed back unchanged (original casing preserved)
# ===========================================================================


def test_view_echoes_requested_company_with_original_casing() -> None:
    """``view.company`` is the requested string verbatim, even when it matches.

    Matching ignores case, but the view reports the company the caller asked
    for (original casing), not the casing stored on any record.
    """
    records = [make_record(title="A", company="GOOGLE")]

    view = company_view(records, "GoOgLe")

    assert view.company == "GoOgLe"
    # The match still succeeded despite the casing difference.
    assert [r.title for r in view.records] == ["A"]


def test_view_echoes_requested_company_when_empty() -> None:
    """The requested company is echoed back even when nothing matches (Req 14.3)."""
    view = company_view([], "Stripe")

    assert view.company == "Stripe"
    assert view.is_empty is True


# ===========================================================================
# Service integration -- CompanyViewService over a real temporary DataStore
# ===========================================================================


def test_service_view_matches_pure_function_over_store(tmp_path: Path) -> None:
    """The service agrees with the pure function over the loaded records (Req 14).

    Seeds a real temp SQLite store, then asserts
    ``CompanyViewService(store).view("google")`` equals
    ``company_view(store.load_all(), "google")`` exactly -- same matching
    records (case-insensitive), same per-Pattern counts and same empty flag --
    proving the thin shell only loads and delegates.
    """
    store = DataStore(tmp_path / "prep.db")
    for record in [
        make_record(title="A", company="Google", pattern="DP"),
        make_record(title="B", company="google", pattern="BFS"),
        make_record(title="C", company="GOOGLE", pattern="DP"),
        make_record(title="D", company="Meta", pattern="DP"),
    ]:
        store.insert(record)

    service_view = CompanyViewService(store).view("google")
    expected = company_view(store.load_all(), "google")

    # CompanyView is a dataclass, so this compares company, records (element-wise
    # ProblemRecord equality), pattern_counts and is_empty all at once.
    assert service_view == expected
    # Spell out the observable outcome too, so a divergence is legible.
    assert {r.title for r in service_view.records} == {"A", "B", "C"}
    assert service_view.pattern_counts == {"BFS": 1, "DP": 2}
    assert service_view.is_empty is False
    assert service_view.company == "google"


def test_service_view_empty_result_over_store(tmp_path: Path) -> None:
    """The service surfaces the empty-result indication from the store (Req 14.3)."""
    store = DataStore(tmp_path / "prep.db")
    store.insert(make_record(title="A", company="Google"))
    store.insert(make_record(title="B", company="Meta"))

    view = CompanyViewService(store).view("Amazon")

    assert view == company_view(store.load_all(), "Amazon")
    assert view.is_empty is True
    assert view.records == []
    assert view.pattern_counts == {}
    assert view.company == "Amazon"


def test_service_view_returns_company_view_instance(tmp_path: Path) -> None:
    """``CompanyViewService.view`` returns a ``CompanyView`` (shape sanity check)."""
    store = DataStore(tmp_path / "prep.db")
    store.insert(make_record(title="A", company="Google"))

    view = CompanyViewService(store).view("google")

    assert isinstance(view, CompanyView)
    assert [r.title for r in view.records] == ["A"]
