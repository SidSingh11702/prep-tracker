"""Property test for the Review_Queue weak-pattern suggestion (Property 14).

This module isolates **Property 14** from the design's correctness properties so
a failure here points squarely at the
:class:`~prep_tracker.services.review_queue.ReviewQueue`'s weak-pattern hint
(``services/review_queue.py``) rather than at the pure weak-pattern selection
(which has its own property test, Property 18, in
``tests/domain``) or the persistence round-trip
(``tests/persistence/test_store_roundtrip.py``).

Property 14 - *The weak-pattern suggestion appears exactly when a weak pattern
exists*
    For any set of stored ``ProblemRecord`` and any ``today``,
    ``ReviewQueue.due_today(today).weak_pattern_suggestion`` equals the
    Dashboard's weak Pattern computed over **all** loaded records:

    * it is a Pattern *name* exactly when at least one record has a non-empty
      Pattern (Req 4.6), and that name is one of the non-empty Patterns present
      (the lowest-confidence one, per the shared Dashboard definition);
    * it is ``None`` exactly when no record has a non-empty Pattern (Req 4.7),
      in which case the suggestion is omitted entirely.

    Crucially, the suggestion is computed over the **whole record set**, not the
    due subset: Req 4.6 ties the queue's hint to the Dashboard's weak Pattern,
    which the Dashboard derives over every record (Req 8.4-8.6). A weak Pattern
    can therefore be suggested even when nothing is due today.

**Validates: Requirements 4.6, 4.7** - the queue surfaces the Dashboard's weak
Pattern when one exists, and omits the suggestion when none does.

Test design notes:
    * The property is checked against the **service layer with a real, fresh
      temporary** :class:`~prep_tracker.persistence.store.DataStore` per example
      (no mocks), so it exercises the genuine ``load_all`` -> ``due_today`` path.
    * A *fresh* SQLite database is created **inside the test body** for every
      example (``tempfile.TemporaryDirectory``) rather than via a pytest
      fixture, which isolates examples and avoids the
      ``HealthCheck.function_scoped_fixture`` warning. The per-example deadline
      is disabled because the work is real disk I/O whose timing this property
      does not assert.
    * The expected suggestion is taken from the shared domain definition,
      :func:`~prep_tracker.domain.dashboard.weak_pattern`, evaluated over the
      records **as loaded from the store** (the same set ``due_today`` loads), so
      the comparison verifies the queue reuses that definition verbatim
      (Req 4.6/4.7) rather than re-deriving a divergent hint. The exact
      lowest-confidence selection itself is independently validated by
      Property 18; here the focus is the queue's tie to that definition and the
      presence/absence behaviour.
    * Presence/absence is cross-checked **independently** of the domain function
      via ``has_nonempty_pattern``, computed directly from the loaded records:
      when some record has a non-empty Pattern the suggestion must be a non-empty
      name drawn from those Patterns; otherwise it must be ``None``.

Implemented in Task 9.4 of the implementation plan.
"""

from __future__ import annotations

import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path

from hypothesis import given, settings, strategies as st

from prep_tracker.domain.dashboard import weak_pattern
from prep_tracker.domain.models import (
    Difficulty,
    ProblemRecord,
    RecallRating,
    Status,
)
from prep_tracker.domain.status import derive_status
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.review_queue import ReviewQueue
from tests.strategies import dates, problem_records


# ---------------------------------------------------------------------------
# Property 14
# ---------------------------------------------------------------------------


@settings(max_examples=200, deadline=None)
@given(records=st.lists(problem_records(), max_size=30), today=dates())
def test_weak_pattern_suggestion_appears_exactly_when_a_weak_pattern_exists(
    records: list[ProblemRecord], today: date
) -> None:
    # Feature: interview-prep-tracker, Property 14: The weak-pattern suggestion appears exactly when a weak pattern exists
    """Validates: Requirements 4.6, 4.7.

    The queue's ``weak_pattern_suggestion`` equals the Dashboard's weak Pattern
    over all loaded records: a Pattern name exactly when some record has a
    non-empty Pattern (Req 4.6), ``None`` exactly when none does (Req 4.7).
    """
    # A fresh database per example keeps examples isolated and avoids the
    # function-scoped-fixture health check (see the module docstring).
    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "review_queue_weak_pattern.db")
        for record in records:
            store.insert(record)
        # Load the canonical stored set once for the oracle, then exercise the
        # service over the same store.
        loaded = store.load_all()
        view = ReviewQueue(store).due_today(today)

    suggestion = view.weak_pattern_suggestion

    # TIE TO THE DASHBOARD DEFINITION (Req 4.6/4.7): the queue's hint is exactly
    # the Dashboard's weak Pattern computed over ALL loaded records -- the same
    # set the service loads -- not just the due subset.
    expected = weak_pattern(loaded)
    assert suggestion == expected

    # PRESENCE/ABSENCE, cross-checked independently of weak_pattern() by reading
    # the loaded records directly.
    non_empty_patterns = {r.pattern for r in loaded if r.pattern != ""}
    has_nonempty_pattern = bool(non_empty_patterns)

    if has_nonempty_pattern:
        # Req 4.6: a weak Pattern exists -> a non-empty Pattern name is suggested,
        # and it is one of the non-empty Patterns actually present.
        assert suggestion is not None
        assert suggestion != ""
        assert suggestion in non_empty_patterns
    else:
        # Req 4.7: no record has a non-empty Pattern -> the suggestion is omitted.
        assert suggestion is None


# ---------------------------------------------------------------------------
# Deterministic companion: the suggestion is over ALL records, not the due subset
# ---------------------------------------------------------------------------


def _record(
    *,
    title: str,
    pattern: str,
    rating: RecallRating,
    next_review_date: date,
) -> ProblemRecord:
    """Build a minimal, internally-consistent stored ``ProblemRecord``.

    Only the fields that matter to this scenario vary (title, Pattern, the
    most-recent rating that drives confidence, and the next-review date that
    decides due-ness); the rest are fixed at valid defaults. ``status`` is kept
    consistent with ``rating`` via :func:`derive_status` so the record matches a
    genuinely stored one.
    """
    return ProblemRecord(
        id=None,
        title=title,
        url="",
        difficulty=Difficulty.Easy,
        pattern=pattern,
        company="",
        notes="",
        time_taken_minutes=None,
        status=derive_status(rating),
        most_recent_rating=rating,
        ease_factor=Decimal("2.50"),
        interval_days=1,
        repetition_count=0,
        next_review_date=next_review_date,
        created_date=date(2024, 1, 1),
        last_reviewed_at=None,
    )


def test_weak_pattern_suggestion_is_computed_over_all_records_when_none_are_due() -> None:
    """The hint reflects every record, even when the due queue is empty (Req 4.6).

    Two records carry non-empty Patterns with clearly different confidences and
    both are dated far in the future, so for an early ``today`` nothing is due.
    The empty due set must not suppress the suggestion: ``due_today`` still
    surfaces the lowest-confidence Pattern (here ``"BFS"`` at confidence 0 from a
    most-recent ``Again``, below ``"Greedy"`` at 100 from ``Easy``), confirming
    the hint is computed over ALL records rather than the due subset.
    """
    far_future = date(2099, 1, 1)
    records = [
        _record(
            title="Word Ladder",
            pattern="BFS",
            rating=RecallRating.Again,  # confidence 0 -> the weak pattern
            next_review_date=far_future,
        ),
        _record(
            title="Jump Game",
            pattern="Greedy",
            rating=RecallRating.Easy,  # confidence 100
            next_review_date=far_future,
        ),
    ]

    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "weak_pattern_over_all.db")
        for record in records:
            store.insert(record)
        view = ReviewQueue(store).due_today(date(2000, 1, 1))

    # Nothing is due (every record is dated in the far future)...
    assert view.count == 0
    assert view.is_empty is True
    assert view.due == []
    # ...yet the weak-pattern suggestion is still present and is the
    # lowest-confidence Pattern over all records (Req 4.6).
    assert view.weak_pattern_suggestion == "BFS"


def test_no_weak_pattern_suggestion_when_no_record_has_a_pattern() -> None:
    """With no non-empty Pattern anywhere, the suggestion is omitted (Req 4.7).

    Records exist (and some are even due today) but every Pattern is the empty
    string, so the Dashboard identifies no weak Pattern and the queue omits the
    suggestion entirely.
    """
    today = date(2024, 6, 1)
    records = [
        _record(
            title="Mystery A",
            pattern="",
            rating=RecallRating.Again,
            next_review_date=today,  # due
        ),
        _record(
            title="Mystery B",
            pattern="",
            rating=RecallRating.Good,
            next_review_date=date(2099, 1, 1),  # not due
        ),
    ]

    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "weak_pattern_none.db")
        for record in records:
            store.insert(record)
        view = ReviewQueue(store).due_today(today)

    assert view.weak_pattern_suggestion is None
