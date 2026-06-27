"""Dashboard computations (pure).

Functions over a list of ``ProblemRecord`` (plus activity dates and ``today``
where needed) that compute pattern coverage, the weak pattern, the difficulty
mix, weekly volume, the study streak and the readiness score.

This module is pure: every function takes values in and returns values out with
no I/O, no clock access and no database. The presentation layer renders the
returned data structures.

Task 4.1 implements ``pattern_coverage()`` and ``weak_pattern()`` (Req 8.1-8.6),
Task 4.4 adds ``difficulty_mix()`` (Req 9.1-9.4) and Task 4.6 adds
``weekly_volume()`` and ``study_streak()`` (Req 10.1-10.5). Task 4.9 adds
``readiness()`` (Req 11.1-11.9), which plugs in alongside these functions --
reusing ``pattern_coverage``, ``weak_pattern`` and ``weekly_volume`` -- without
touching them.

_Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 8.6, 9.1, 9.2, 9.3, 9.4, 10.1, 10.2, 10.3, 10.4, 10.5, 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8, 11.9_
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta, tzinfo
from decimal import Decimal

from .models import Difficulty, ProblemRecord, RecallRating
from .rounding import round_half_up

__all__ = [
    "PatternCoverage",
    "pattern_coverage",
    "weak_pattern",
    "DifficultyMix",
    "difficulty_mix",
    "WeekCount",
    "weekly_volume",
    "study_streak",
    "Readiness",
    "readiness",
]


# Most-recent Recall_Rating mapped to a 0-100 confidence value (Req 8.2).
_RATING_CONFIDENCE: dict[RecallRating, int] = {
    RecallRating.Again: 0,
    RecallRating.Hard: 33,
    RecallRating.Good: 67,
    RecallRating.Easy: 100,
}


@dataclass
class PatternCoverage:
    """Per-Pattern coverage metrics for the dashboard (Req 8).

    Attributes:
        counts: Number of Problem_Records per non-empty Pattern (Req 8.1),
            keyed by the exact Pattern string and ordered by ascending Pattern
            name for stable display.
        confidences: Confidence value per non-empty Pattern (Req 8.2, 8.3): the
            mean of the group's most-recent ratings mapped
            ``{Again: 0, Hard: 33, Good: 67, Easy: 100}``, rounded half-up to a
            whole number in ``[0, 100]``. Same keys and order as ``counts``.
        weak_pattern: The lowest-confidence Pattern, ties broken by ascending
            lexicographic name (Req 8.4, 8.5); ``None`` when no record has a
            non-empty Pattern (the Req 8.7 empty state is rendered by the
            caller, which sees empty ``counts``/``confidences`` and a ``None``
            weak Pattern).
    """

    counts: dict[str, int]
    confidences: dict[str, int]
    weak_pattern: str | None


def pattern_coverage(records: Iterable[ProblemRecord]) -> PatternCoverage:
    """Compute per-Pattern counts, confidences and the weak Pattern (Req 8.1-8.6).

    Records whose Pattern is the empty string are excluded from the counts, the
    confidence computation and the weak-Pattern selection (Req 8.6). When no
    record has a non-empty Pattern, the returned ``counts`` and ``confidences``
    are empty and ``weak_pattern`` is ``None``.
    """
    counts, confidences = _aggregate_by_pattern(records)
    return PatternCoverage(
        counts=counts,
        confidences=confidences,
        weak_pattern=_select_weak_pattern(confidences),
    )


def weak_pattern(records: Iterable[ProblemRecord]) -> str | None:
    """Return the weak Pattern: lowest confidence, ties broken lexicographically.

    Returns ``None`` when no record has a non-empty Pattern (Req 8.4, 8.5). This
    is the shared definition reused by the Review_Queue hint (Req 4.6-4.7) and
    the readiness focus callout (Req 11.8); it delegates to
    :func:`pattern_coverage` so the two can never diverge.
    """
    return pattern_coverage(records).weak_pattern


def _aggregate_by_pattern(
    records: Iterable[ProblemRecord],
) -> tuple[dict[str, int], dict[str, int]]:
    """Group non-empty-Pattern records and compute counts and confidences.

    Returns ``(counts, confidences)`` dicts that share the same keys, ordered by
    ascending Pattern name for deterministic display. The confidence is the
    exact mean of the mapped rating values -- computed with ``Decimal`` so the
    half-up rounding of an exact ``.5`` is correct -- rounded to a whole number.
    """
    totals: dict[str, int] = defaultdict(int)
    sizes: dict[str, int] = defaultdict(int)
    for record in records:
        if record.pattern == "":
            continue  # exclude empty-Pattern records everywhere (Req 8.6)
        totals[record.pattern] += _RATING_CONFIDENCE[record.most_recent_rating]
        sizes[record.pattern] += 1

    counts: dict[str, int] = {}
    confidences: dict[str, int] = {}
    for pattern in sorted(sizes):
        size = sizes[pattern]
        counts[pattern] = size
        # Mean of mapped values, rounded half-up to a whole 0-100 (Req 8.2, 8.3).
        confidences[pattern] = round_half_up(Decimal(totals[pattern]) / Decimal(size))
    return counts, confidences


def _select_weak_pattern(confidences: dict[str, int]) -> str | None:
    """Pick the lowest-confidence Pattern, ties broken by ascending name.

    Implements Req 8.4 (lowest confidence) and Req 8.5 (ascending lexicographic
    tie-break) independently of any dict ordering by comparing
    ``(confidence, name)`` tuples. Returns ``None`` for an empty mapping.
    """
    if not confidences:
        return None
    return min(confidences, key=lambda pattern: (confidences[pattern], pattern))


# Difficulty values in display order; Req 9.1 lists them Easy, Medium, Hard.
_DIFFICULTY_ORDER: tuple[Difficulty, ...] = (
    Difficulty.Easy,
    Difficulty.Medium,
    Difficulty.Hard,
)

# Tie-break priority when allocating the rounding remainder to the largest
# count: Hard wins, then Medium, then Easy (Req 9.3). Lower number == preferred.
_ALLOCATION_TIE_BREAK: dict[Difficulty, int] = {
    Difficulty.Hard: 0,
    Difficulty.Medium: 1,
    Difficulty.Easy: 2,
}


@dataclass
class DifficultyMix:
    """Counts and normalized percentages per Problem_Difficulty (Req 9).

    Attributes:
        counts: Number of Problem_Records for each of the three Difficulty
            values, always populated with a 0 for any value held by no record
            (Req 9.1), ordered Easy, Medium, Hard for stable display.
        percentages: Percentage per Difficulty value (Req 9.2) adjusted so the
            three sum to exactly 100 (Req 9.3); ``None`` when there are no
            records at all, because no percentage is displayed in that case
            (Req 9.4). When present it shares the same keys and order as
            ``counts`` and each value is in ``[0, 100]``.
    """

    counts: dict[Difficulty, int]
    percentages: dict[Difficulty, int] | None


def difficulty_mix(records: Iterable[ProblemRecord]) -> DifficultyMix:
    """Compute difficulty counts and normalized percentages (Req 9.1-9.4).

    Tallies each record's Difficulty into a fixed Easy/Medium/Hard count, with a
    0 for any value held by no record (Req 9.1). When at least one record
    exists, each percentage is ``count / total * 100`` rounded half-up
    (Req 9.2); since the independently rounded values need not sum to 100, the
    whole difference ``100 - sum`` is added to the difficulty with the largest
    count -- ties resolved Hard, then Medium, then Easy -- so the three
    percentages sum to exactly 100 (Req 9.3). With no records at all,
    ``percentages`` is ``None`` and the division is skipped (Req 9.4).

    The computation uses ``Decimal`` so the half-up rounding of an exact ``.5``
    is correct rather than subject to binary-float error.
    """
    counts: dict[Difficulty, int] = {difficulty: 0 for difficulty in _DIFFICULTY_ORDER}
    for record in records:
        counts[record.difficulty] += 1

    total = sum(counts.values())
    if total == 0:
        # No records: no percentages are displayed (Req 9.4); avoid dividing by 0.
        return DifficultyMix(counts=counts, percentages=None)

    # Independently round each count/total*100 half-up (Req 9.2).
    percentages: dict[Difficulty, int] = {
        difficulty: round_half_up(Decimal(counts[difficulty]) * Decimal(100) / Decimal(total))
        for difficulty in _DIFFICULTY_ORDER
    }

    # Allocate the whole rounding difference to the largest-count difficulty so
    # the three percentages sum to exactly 100 (Req 9.3).
    remainder = 100 - sum(percentages.values())
    if remainder != 0:
        percentages[_largest_count_difficulty(counts)] += remainder

    return DifficultyMix(counts=counts, percentages=percentages)


def _largest_count_difficulty(counts: dict[Difficulty, int]) -> Difficulty:
    """Return the largest-count difficulty; ties go Hard, then Medium, then Easy.

    Selects by the key ``(-count, tie_break)`` so the highest count wins and,
    among equal counts, the configured Hard > Medium > Easy priority decides
    (Req 9.3), independent of any dict iteration order.
    """
    return min(
        _DIFFICULTY_ORDER,
        key=lambda difficulty: (-counts[difficulty], _ALLOCATION_TIE_BREAK[difficulty]),
    )


# ---------------------------------------------------------------------------
# Volume and study streak (Req 10)
# ---------------------------------------------------------------------------

# The volume report always spans a fixed window of weeks: the in-progress week
# together with the 7 immediately preceding weeks (Req 10.1).
_WEEKLY_VOLUME_WEEKS = 8


@dataclass
class WeekCount:
    """One Monday-anchored bucket of the trailing-8-week volume report (Req 10).

    Attributes:
        week_start: The Monday on which the calendar week begins (Req 10.1); the
            week runs through the following Sunday inclusive.
        count: Number of Problem_Records whose local ``created_date`` falls in
            that week, ``0`` when none do (Req 10.5).
    """

    week_start: date
    count: int


def weekly_volume(
    records: Iterable[ProblemRecord],
    today: date,
    tz: tzinfo | None = None,
) -> list[WeekCount]:
    """Count records per week across the trailing 8 Monday-Sunday weeks (Req 10.1, 10.5).

    Returns exactly 8 :class:`WeekCount` buckets ordered oldest week first: the
    week containing ``today`` and the 7 immediately preceding weeks, each
    beginning on Monday. A record is tallied in the bucket whose Monday begins
    the week containing its local ``created_date``; records whose ``created_date``
    falls outside the 8-week window are ignored. A week with no records reports a
    count of 0 (Req 10.5).

    ``today`` is the current local date and ``tz`` the user's local time zone,
    both injected so the function reads no global clock (Req 10.2). Because each
    record's ``created_date`` is already resolved to a local ``date`` at the
    persistence boundary, bucketing uses that date directly and ``tz`` is not
    consulted here; it is part of the signature for symmetry with the other
    clock-free dashboard functions and to keep the local-time-zone contract
    explicit at every call site.
    """
    # Monday of the in-progress week, then the preceding Mondays (oldest first).
    monday_of_today = today - timedelta(days=today.weekday())
    week_starts = [
        monday_of_today - timedelta(weeks=offset)
        for offset in range(_WEEKLY_VOLUME_WEEKS - 1, -1, -1)
    ]

    counts: dict[date, int] = {monday: 0 for monday in week_starts}
    for record in records:
        created = record.created_date
        record_monday = created - timedelta(days=created.weekday())
        if record_monday in counts:  # ignore records outside the 8-week window
            counts[record_monday] += 1

    return [WeekCount(week_start=monday, count=counts[monday]) for monday in week_starts]


def study_streak(active_dates: set[date], today: date) -> int:
    """Count consecutive active days ending at and including ``today`` (Req 10.3, 10.4).

    ``active_dates`` is the set of calendar dates on which at least one problem
    was logged or reviewed -- the union of created dates and review-event dates,
    supplied by the caller. Starting from ``today`` and walking backward one day
    at a time, this counts the days present in ``active_dates`` and stops at the
    first day that is absent. When ``today`` itself is not active the loop never
    runs and the streak is 0 (Req 10.4).
    """
    streak = 0
    day = today
    while day in active_dates:
        streak += 1
        day -= timedelta(days=1)
    return streak


# ---------------------------------------------------------------------------
# Overall readiness score (Req 11)
# ---------------------------------------------------------------------------

# Component weights for the readiness score (Req 11.2). They sum to exactly 1,
# so the weighted sum of three values each in [0, 100] is itself in [0, 100] and
# the rounded Readiness_Score is therefore always in [0, 100] (Req 11.1).
# Declared as exact ``Decimal`` literals so the weighted sum (and the equal
# weighted contributions compared for the focus callout) carry no binary-float
# error.
_COVERAGE_WEIGHT = Decimal("0.5")
_DIFFICULTY_WEIGHT = Decimal("0.3")
_VOLUME_WEIGHT = Decimal("0.2")

# The volume component looks back over the trailing 4 calendar weeks (the
# in-progress week plus the 3 immediately preceding weeks) and saturates at a
# target of 40 problems over that window (Req 11.5).
_READINESS_VOLUME_WEEKS = 4
_READINESS_VOLUME_TARGET = 40

# Difficulty values that count toward the difficulty component: a record is
# "challenging" when its Problem_Difficulty is Medium or Hard (Req 11.4).
_CHALLENGING_DIFFICULTIES: frozenset[Difficulty] = frozenset(
    {Difficulty.Medium, Difficulty.Hard}
)


@dataclass
class Readiness:
    """The overall Readiness_Score and its "focus here next" callout (Req 11).

    Attributes:
        score: The Readiness_Score, a whole number in ``[0, 100]`` (Req 11.1):
            the half-up-rounded weighted sum of the three components (Req 11.2).
            ``0`` when there are no records (Req 11.9).
        coverage: The coverage component on a 0-100 scale (Req 11.3): the mean
            of the per-Pattern confidence values across all Patterns, or ``0``
            when no Pattern has a record. Kept **unrounded** (an exact
            ``Decimal``) so it feeds the weighted sum and the focus comparison
            without intermediate rounding (Req 11.2).
        difficulty: The difficulty component on a 0-100 scale (Req 11.4): the
            percentage of records whose Problem_Difficulty is Medium or Hard, or
            ``0`` when there are no records. Kept unrounded.
        volume: The volume component on a 0-100 scale (Req 11.5):
            ``min(100, trailing-4-week count / 40 * 100)``, or ``0`` when there
            are no records. Kept unrounded.
        focus_kind: Which component drives the "focus here next" callout -- the
            one whose weighted contribution (``weight * component``) is smallest,
            ties broken coverage, then difficulty, then volume (Req 11.6, 11.7).
            One of ``"coverage"``, ``"difficulty"`` or ``"volume"``; ``"none"``
            when there are no records and the callout is replaced by an
            empty-state indication (Req 11.9).
        focus_pattern: The weak Pattern (Req 8.4-8.5) named as the subject of
            the callout in place of the coverage component, set only when
            ``focus_kind == "coverage"`` and at least one Pattern has a record
            (Req 11.8); ``None`` in every other case. The presentation layer
            renders this Pattern name when present and otherwise names
            ``focus_kind`` (or the empty state).
    """

    score: int
    coverage: Decimal
    difficulty: Decimal
    volume: Decimal
    focus_kind: str
    focus_pattern: str | None


def readiness(
    records: Iterable[ProblemRecord],
    today: date,
    tz: tzinfo | None = None,
) -> Readiness:
    """Compute the Readiness_Score and the "focus here next" callout (Req 11.1-11.9).

    The three components are each placed on a 0-100 scale and combined
    **without intermediate rounding** (Req 11.2): only the final weighted sum is
    rounded, half-up, to the whole-number Readiness_Score (Req 11.1).

    * ``coverage`` (Req 11.3) is the mean of the per-Pattern confidence values
      from :func:`pattern_coverage` (themselves already whole numbers per
      Req 8.3); ``0`` when no Pattern has a record.
    * ``difficulty`` (Req 11.4) is the percentage of records whose
      Problem_Difficulty is Medium or Hard.
    * ``volume`` (Req 11.5) is ``min(100, n / 40 * 100)`` where ``n`` is the
      number of records logged in the trailing 4 calendar weeks -- the last 4
      Monday-anchored buckets of :func:`weekly_volume`, so the windowing matches
      the volume report exactly.

    The "focus here next" callout names the component with the smallest weighted
    contribution ``weight * component`` (Req 11.6); ties are broken in the order
    coverage, then difficulty, then volume (Req 11.7). When coverage is chosen
    and at least one Pattern has a record, the weak Pattern is named as the
    subject instead (Req 11.8), surfaced via :attr:`Readiness.focus_pattern`.

    With no records at all, the score is ``0`` and the callout is replaced by an
    empty-state indication (``focus_kind == "none"``, Req 11.9).

    ``today`` is the current local date and ``tz`` the user's local time zone,
    both injected so this function reads no global clock (mirroring the other
    dashboard computations); they are forwarded to :func:`weekly_volume` for the
    volume window. The function is pure: no I/O, no clock, no database.
    """
    records = list(records)

    # Empty state: no records -> score 0 and an empty-state callout (Req 11.9).
    # Short-circuited so the focus selection is not run over all-zero
    # contributions (which would otherwise pick coverage via the tie-break).
    if not records:
        return Readiness(
            score=0,
            coverage=Decimal(0),
            difficulty=Decimal(0),
            volume=Decimal(0),
            focus_kind="none",
            focus_pattern=None,
        )

    # pattern_coverage is computed once and reused for both the coverage
    # component (its confidences) and the weak-Pattern substitution (Req 11.8);
    # weak_pattern() delegates to this same computation, so reading
    # ``coverage_result.weak_pattern`` is equivalent and avoids recomputing it.
    coverage_result = pattern_coverage(records)

    # coverage (Req 11.3): mean of the per-Pattern confidence values, left
    # unrounded. The mean of no values is defined as 0 (no Pattern has a record).
    confidences = coverage_result.confidences
    if confidences:
        coverage = Decimal(sum(confidences.values())) / Decimal(len(confidences))
    else:
        coverage = Decimal(0)

    # difficulty (Req 11.4): percentage of records that are Medium or Hard,
    # left unrounded. ``records`` is non-empty here, so the division is safe.
    total = len(records)
    challenging = sum(
        1 for record in records if record.difficulty in _CHALLENGING_DIFFICULTIES
    )
    difficulty = Decimal(challenging) * Decimal(100) / Decimal(total)

    # volume (Req 11.5): min(100, trailing-4-week count / 40 * 100), unrounded.
    # The trailing 4 weeks are the last 4 of weekly_volume's 8 Monday-anchored
    # buckets, keeping the window consistent with the volume report (Req 10.1).
    recent = weekly_volume(records, today, tz)[-_READINESS_VOLUME_WEEKS:]
    recent_count = sum(bucket.count for bucket in recent)
    volume = min(
        Decimal(100),
        Decimal(recent_count) / Decimal(_READINESS_VOLUME_TARGET) * Decimal(100),
    )

    # score (Req 11.1, 11.2): round the weighted sum half-up to a whole number.
    # The components are combined as exact Decimals with no intermediate
    # rounding; only this final sum is rounded.
    weighted_sum = (
        _COVERAGE_WEIGHT * coverage
        + _DIFFICULTY_WEIGHT * difficulty
        + _VOLUME_WEIGHT * volume
    )
    score = round_half_up(weighted_sum)

    # focus here next (Req 11.6, 11.7): the smallest weighted contribution.
    focus_kind = _smallest_contribution_kind(coverage, difficulty, volume)

    # Req 11.8: when coverage is the focus and at least one Pattern has a record,
    # name the weak Pattern as the subject instead of the coverage component.
    focus_pattern: str | None = None
    if focus_kind == "coverage" and coverage_result.weak_pattern is not None:
        focus_pattern = coverage_result.weak_pattern

    return Readiness(
        score=score,
        coverage=coverage,
        difficulty=difficulty,
        volume=volume,
        focus_kind=focus_kind,
        focus_pattern=focus_pattern,
    )


def _smallest_contribution_kind(
    coverage: Decimal,
    difficulty: Decimal,
    volume: Decimal,
) -> str:
    """Return the component with the smallest weighted contribution (Req 11.6, 11.7).

    A component's weighted contribution is ``weight * component_value`` using the
    same weights as the score (Req 11.6). The component with the smallest
    contribution is selected; ties are resolved in the priority order coverage,
    then difficulty, then volume (Req 11.7) by comparing ``(contribution,
    priority_index)`` tuples, so a lower priority index wins an exact tie
    independently of any iteration order.
    """
    contributions = (
        (_COVERAGE_WEIGHT * coverage, 0, "coverage"),
        (_DIFFICULTY_WEIGHT * difficulty, 1, "difficulty"),
        (_VOLUME_WEIGHT * volume, 2, "volume"),
    )
    return min(contributions, key=lambda item: (item[0], item[1]))[2]
