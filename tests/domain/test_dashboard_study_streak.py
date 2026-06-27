"""Property test for the study streak (Property 21).

Property 21 - *The study streak counts consecutive active days ending today*:

    For any set of active dates and any ``today``,
    :func:`prep_tracker.domain.dashboard.study_streak` returns 0 when ``today``
    is not an active date (Req 10.4); otherwise it returns the number of
    consecutive days, counting backward from and including ``today``, that are
    all active -- i.e. ``today``, ``today - 1``, ..., ``today - (n - 1)`` are
    every one active and ``today - n`` is absent (Req 10.3). Days after
    ``today`` never affect the result, because the count only walks backward.

**Validates: Requirements 10.3, 10.4.**

The general property (TEST 1) asserts against an **independent oracle** rather
than re-running the implementation: the oracle handles the "today inactive ->
0" case explicitly (Req 10.4) and otherwise counts backward one day at a time
until it meets the first absent day (Req 10.3). Active dates are built as
offsets *behind* ``today`` so the "ending today" semantics stay clean, and a
handful of active dates *after* ``today`` are unioned in on most examples to
confirm that future activity is irrelevant to a backward walk. Beyond the
oracle equality, structural invariants pin down the shape of a positive streak:
every day inside it is active, and the day immediately before it is absent.

TEST 2 pins explicit worked cases (empty set, single day, an interior gap, a
full run of N) so the intent is legible without decoding the generators.

Implemented in Task 4.8 of the implementation plan.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from hypothesis import given, settings, strategies as st

from prep_tracker.domain.dashboard import study_streak
from tests.strategies import dates

_DAY = timedelta(days=1)


def _expected_streak(active_dates: set[date], today: date) -> int:
    """Independent oracle for the study streak (Req 10.3, 10.4).

    Mirrors the *specification* (not the production code): a streak of 0 when
    ``today`` is absent, otherwise the count of consecutive present days walking
    backward from ``today`` until the first absent day.
    """
    if today not in active_dates:
        return 0  # Req 10.4: no activity today -> streak is 0
    count = 0
    while (today - timedelta(days=count)) in active_dates:
        count += 1
    return count


# ---------------------------------------------------------------------------
# TEST 1 - general property over arbitrary active dates
# ---------------------------------------------------------------------------


@settings(max_examples=200)
@given(
    today=dates(),
    offsets=st.sets(st.integers(min_value=0, max_value=400), max_size=60),
    future_offsets=st.sets(st.integers(min_value=1, max_value=400), max_size=10),
)
def test_study_streak_counts_consecutive_active_days_ending_today(
    today: date,
    offsets: set[int],
    future_offsets: set[int],
) -> None:
    # Feature: interview-prep-tracker, Property 21: The study streak counts consecutive active days ending today
    """Validates: Requirements 10.3, 10.4."""
    # All "real" active dates are on or before today, so the backward-walk
    # semantics stay clean (offset 0 == today itself).
    active_dates = {today - timedelta(days=o) for o in offsets}
    # Strengthen: active days strictly AFTER today must not change the result,
    # because the streak only ever looks backward.
    active_dates |= {today + timedelta(days=f) for f in future_offsets}

    result = study_streak(active_dates, today)
    expected = _expected_streak(active_dates, today)

    # --- ORACLE EQUALITY (Req 10.3, 10.4) ------------------------------
    assert result == expected

    # --- INVARIANTS ----------------------------------------------------
    # A streak is never negative.
    assert result >= 0

    # Req 10.4: today inactive <=> streak is 0 (and so today active <=> >= 1).
    if today not in active_dates:
        assert result == 0
    else:
        assert result >= 1

    # Req 10.3: a positive streak is exactly a maximal backward run ending at
    # today -- every day inside it is active, and the day just before it is
    # absent (that first absent day is where the count stops).
    if result > 0:
        assert today in active_dates
        assert all((today - timedelta(days=i)) in active_dates for i in range(result))
        assert (today - timedelta(days=result)) not in active_dates


# ---------------------------------------------------------------------------
# TEST 2 - pinned worked cases (explicit, for clarity)
# ---------------------------------------------------------------------------

_TODAY = date(2024, 3, 15)  # an arbitrary fixed reference date


@pytest.mark.parametrize(
    ("active_dates", "expected", "description"),
    [
        (set(), 0, "today not active (empty set) -> 0"),
        ({_TODAY}, 1, "only today active -> 1"),
        ({_TODAY, _TODAY - _DAY}, 2, "today + yesterday, day-before absent -> 2"),
        ({_TODAY, _TODAY - 2 * _DAY}, 1, "gap at yesterday stops the streak -> 1"),
        ({_TODAY - _DAY, _TODAY - 2 * _DAY}, 0, "today inactive, earlier days active -> 0"),
        ({_TODAY, _TODAY + _DAY}, 1, "future active day is ignored -> 1"),
        ({_TODAY + _DAY}, 0, "only a future day active, today inactive -> 0"),
    ],
)
def test_study_streak_pinned_cases(
    active_dates: set[date],
    expected: int,
    description: str,
) -> None:
    """Validates: Requirements 10.3, 10.4 (explicit worked cases)."""
    assert study_streak(active_dates, _TODAY) == expected, description


@pytest.mark.parametrize("n", [1, 2, 3, 7, 30, 100])
def test_study_streak_full_run_of_n(n: int) -> None:
    """A run of exactly N consecutive active days ending today yields N.

    Validates: Requirements 10.3.
    """
    active_dates = {_TODAY - i * _DAY for i in range(n)}  # today .. today-(n-1)
    assert study_streak(active_dates, _TODAY) == n
    # And extending the run one day further increases the streak by one.
    assert study_streak(active_dates | {_TODAY - n * _DAY}, _TODAY) == n + 1
