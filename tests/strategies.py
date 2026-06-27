"""Shared Hypothesis strategies for the domain types.

This is a *test-support* module (not itself a property test): it provides
reusable Hypothesis generators that the SRS, status, validation, dashboard,
persistence-round-trip, and service property tests all draw from. Because it
only builds strategies it carries no ``@settings`` of its own; the importing
test modules own their iteration counts and deadlines.

The generators here intentionally over-sample the awkward corners of the input
space so the property tests that consume them exercise the rules that are
easiest to get wrong:

* ``ease_factors()`` deliberately seeds the **1.3 ease-factor floor**
  (Requirement 3.12) alongside the 2.5 default (Requirement 1.7).
* ``problem_records()`` deliberately seeds the **1-day interval floor**
  (Requirement 3.13), very large intervals (to stress the half-up rounding
  shared by interval growth and the dashboard percentages), the ease-factor
  floor, ``None`` time-taken / never-reviewed records, empty optional text
  fields, Unicode/whitespace titles, and dates that land on week/day
  boundaries (Mondays and Sundays) so weekly-volume and streak tests see the
  boundary cases.
* ``rating_sequences()`` produces finite rating chains for the stateful SRS
  property test, including the empty sequence.

Records produced by ``problem_records()`` are kept internally consistent on the
one axis a property guards explicitly: ``status`` is always
``derive_status(most_recent_rating)`` (Requirements 1.9, 5.2). The remaining
scheduling fields are generated independently within their valid ranges
(ease factor >= 1.3 at 2 dp, interval >= 1, repetition count >= 0) so the
records cover far more of the state space than a single scheduling history
would, while still satisfying every stored-record invariant and SQLite CHECK
constraint.

Implemented in Task 1.5 of the implementation plan.
_Requirements: 3.12, 3.13_
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal

from hypothesis import strategies as st

from prep_tracker.domain.models import (
    Difficulty,
    ProblemRecord,
    RecallRating,
    Status,
)
from prep_tracker.domain.rounding import quantize_ease

# ``derive_status`` is the single source of truth for the rating -> status map
# (design: "one source of truth for derived values"). Prefer the real function
# so generated records stay aligned with production behaviour; fall back to an
# inline copy of the same mapping while ``domain/status.py`` is still a
# placeholder (it is implemented in Task 3.1).
try:  # pragma: no cover - exercised indirectly; both branches are trivial
    from prep_tracker.domain.status import derive_status
except (ImportError, AttributeError):  # pragma: no cover

    def derive_status(rating: RecallRating) -> Status:
        """Again -> Failed, Hard -> Needs_Work, Good|Easy -> Solved."""
        if rating is RecallRating.Again:
            return Status.Failed
        if rating is RecallRating.Hard:
            return Status.Needs_Work
        return Status.Solved


__all__ = [
    "recall_ratings",
    "difficulties",
    "statuses",
    "ease_factors",
    "titles",
    "free_text",
    "patterns",
    "companies",
    "dates",
    "timestamps",
    "intervals",
    "repetition_counts",
    "problem_records",
    "rating_sequences",
]


# ---------------------------------------------------------------------------
# Character alphabets
#
# A broad Unicode alphabet that excludes the two code-point regions that do not
# survive a UTF-8 / SQLite round-trip: the NUL character (code point 0) and the
# surrogate range U+D800..U+DFFF (lone surrogates cannot be encoded). Everything
# else - ASCII, control characters, CJK, emoji and the various Unicode spaces -
# is fair game so titles and notes are stress-tested with real Unicode and
# whitespace. Using only ``min_codepoint``/``max_codepoint`` keeps this
# compatible across the whole Hypothesis 6.x line.
# ---------------------------------------------------------------------------

_text_char = st.one_of(
    st.characters(min_codepoint=0x1, max_codepoint=0xD7FF),
    st.characters(min_codepoint=0xE000, max_codepoint=0x10FFFF),
)

# A spread of whitespace - ASCII blanks plus a few Unicode spaces and line
# separators - used to pad titles so the whitespace-trimming path (validation
# trims before measuring length) is exercised deliberately.
_WHITESPACE = " \t\n\r\x0b\x0c\u00a0\u2009\u2028\u2029\u3000"

# Small fixed pools so that, within a generated *list* of records, patterns and
# companies collide often. Collisions are what make the dashboard grouping
# (pattern coverage, weak pattern) and the case-insensitive filtering tests
# meaningful rather than every record being its own singleton group.
_PATTERN_POOL = (
    "Sliding Window",
    "BFS",
    "DFS",
    "Dynamic Programming",
    "Two Pointers",
    "Greedy",
    "Binary Search",
    "Backtracking",
)
_COMPANY_POOL = (
    "Google",
    "Amazon",
    "Meta",
    "Microsoft",
    "Apple",
    "Netflix",
    "Stripe",
)

# Keep dates in a realistic, overflow-safe window. Anchoring to Mondays/Sundays
# (below) shifts by at most 6 days, which stays comfortably inside date.min /
# date.max for this range.
_MIN_DATE = date(2000, 1, 1)
_MAX_DATE = date(2100, 12, 31)


# ---------------------------------------------------------------------------
# Enum strategies
# ---------------------------------------------------------------------------


def recall_ratings() -> st.SearchStrategy[RecallRating]:
    """Any ``RecallRating`` (Again, Hard, Good, Easy)."""
    return st.sampled_from(list(RecallRating))


def difficulties() -> st.SearchStrategy[Difficulty]:
    """Any ``Difficulty`` (Easy, Medium, Hard)."""
    return st.sampled_from(list(Difficulty))


def statuses() -> st.SearchStrategy[Status]:
    """Any ``Status`` (Solved, Needs_Work, Failed).

    Independent of any rating - for tests that need an arbitrary status value
    (e.g. the Status filter in the Tracker). ``problem_records()`` instead
    derives status from the rating so its records stay consistent.
    """
    return st.sampled_from(list(Status))


# ---------------------------------------------------------------------------
# Ease factor
# ---------------------------------------------------------------------------


def ease_factors() -> st.SearchStrategy[Decimal]:
    """A valid stored ease factor: a 2-dp ``Decimal`` at least 1.3.

    Values are drawn across roughly [1.30, 3.00] (the practical SM-2 range)
    and are always quantized to two decimal places. The 1.30 floor
    (Requirement 3.12) and the 2.50 creation default (Requirement 1.7) are
    seeded explicitly so they show up far more often than uniform sampling
    would produce.
    """
    body = st.integers(min_value=130, max_value=300).map(
        lambda n: quantize_ease(Decimal(n) / Decimal(100))
    )
    return st.one_of(
        st.just(Decimal("1.30")),  # the ease-factor floor (Req 3.12)
        st.just(Decimal("2.50")),  # the creation default (Req 1.7)
        body,
    )


# ---------------------------------------------------------------------------
# Text fields
# ---------------------------------------------------------------------------


@st.composite
def titles(draw: st.DrawFn) -> str:
    """A valid stored title: 1-200 characters whose trimmed form is non-empty.

    Includes Unicode and whitespace. A guaranteed-visible core is optionally
    wrapped in leading/trailing whitespace (staying within 200 characters) so
    the whitespace-trimming validation path is exercised, while the trimmed
    title is always non-empty (these records represent submissions that already
    passed validation).
    """
    core = draw(
        st.text(alphabet=_text_char, min_size=1, max_size=200).filter(
            lambda s: bool(s.strip())
        )
    )
    budget = 200 - len(core)
    if budget <= 0:
        return core
    leading = draw(st.text(alphabet=_WHITESPACE, max_size=budget))
    budget -= len(leading)
    trailing = draw(st.text(alphabet=_WHITESPACE, max_size=budget))
    return leading + core + trailing


def free_text(max_size: int = 200) -> st.SearchStrategy[str]:
    """Arbitrary optional text that may be the empty string.

    The empty string is seeded explicitly because omitted optional fields are
    stored as ``""`` (Requirement 1.6) and several behaviours hinge on it (for
    example, empty patterns are excluded from every dashboard computation).
    """
    return st.one_of(
        st.just(""),
        st.text(alphabet=_text_char, max_size=max_size),
    )


def patterns() -> st.SearchStrategy[str]:
    """A pattern label: empty, drawn from a small fixed pool, or arbitrary text.

    The pool makes pattern collisions likely across a list of records (so
    grouping/coverage logic gets real groups), the empty string exercises the
    "exclude empty patterns" rule, and arbitrary text covers the rest.
    """
    return st.one_of(
        st.just(""),
        st.sampled_from(_PATTERN_POOL),
        st.text(alphabet=_text_char, max_size=40),
    )


def companies() -> st.SearchStrategy[str]:
    """A company tag: empty, drawn from a small fixed pool, or arbitrary text.

    The pool makes case-insensitive company matching (Tracker / company view)
    testable across a list of records.
    """
    return st.one_of(
        st.just(""),
        st.sampled_from(_COMPANY_POOL),
        st.text(alphabet=_text_char, max_size=40),
    )


# ---------------------------------------------------------------------------
# Dates and timestamps
# ---------------------------------------------------------------------------


def dates() -> st.SearchStrategy[date]:
    """A calendar date, with week boundaries (Mondays and Sundays) seeded.

    Plain dates are mixed with dates snapped to the Monday and the Sunday of
    their week so weekly-volume bucketing (Monday-anchored weeks) and the
    study-streak walk see the boundary days deliberately rather than by luck.
    """
    plain = st.dates(min_value=_MIN_DATE, max_value=_MAX_DATE)
    mondays = plain.map(lambda d: d - timedelta(days=d.weekday()))
    sundays = plain.map(lambda d: d + timedelta(days=6 - d.weekday()))
    return st.one_of(plain, mondays, sundays)


def timestamps() -> st.SearchStrategy[datetime]:
    """A naive local timestamp at 1-second precision (microseconds dropped).

    Matches the round-trip contract for ``last_reviewed_at`` (ISO local text,
    compared to 1-second precision). Timestamps are kept naive because the
    design stores local-time ISO strings.
    """
    return st.datetimes(
        min_value=datetime(_MIN_DATE.year, 1, 1),
        max_value=datetime(_MAX_DATE.year, 12, 31, 23, 59, 59),
    ).map(lambda dt: dt.replace(microsecond=0))


# ---------------------------------------------------------------------------
# Scheduling scalars
# ---------------------------------------------------------------------------


def intervals() -> st.SearchStrategy[int]:
    """A valid interval in whole days (>= 1), with edge values seeded.

    The 1-day floor (Requirement 3.13) and very large intervals (up to 10,000
    days, to stress the half-up rounding of multiplicative growth) are seeded
    alongside the common small range.
    """
    return st.one_of(
        st.just(1),  # the interval floor (Req 3.13)
        st.integers(min_value=1, max_value=60),  # everyday intervals
        st.integers(min_value=1, max_value=10_000),  # large, stresses rounding
    )


def repetition_counts() -> st.SearchStrategy[int]:
    """A valid repetition count (>= 0), with 0 (the reset value) seeded."""
    return st.one_of(
        st.just(0),  # creation / post-"Again" reset value (Req 3.1)
        st.integers(min_value=0, max_value=500),
    )


# ---------------------------------------------------------------------------
# Composite: a complete, valid ProblemRecord
# ---------------------------------------------------------------------------


@st.composite
def problem_records(draw: st.DrawFn) -> ProblemRecord:
    """A complete, valid ``ProblemRecord`` representing an already-stored problem.

    Every field satisfies its stored-record invariant and the corresponding
    SQLite CHECK constraint: title is 1-200 chars with a non-empty trim,
    ease factor is a 2-dp ``Decimal`` >= 1.3, interval >= 1, repetition count
    >= 0, and ``status == derive_status(most_recent_rating)``. ``id`` may be
    ``None`` (not yet persisted) or a positive integer; ``time_taken_minutes``
    and ``last_reviewed_at`` may be ``None``. Edge cases (ease/interval floors,
    large intervals, empty optional text, week-boundary dates) are inherited
    from the field strategies above.
    """
    rating = draw(recall_ratings())
    return ProblemRecord(
        id=draw(st.none() | st.integers(min_value=1, max_value=2**63 - 1)),
        title=draw(titles()),
        url=draw(free_text()),
        difficulty=draw(difficulties()),
        pattern=draw(patterns()),
        company=draw(companies()),
        notes=draw(free_text(max_size=500)),
        time_taken_minutes=draw(st.none() | st.integers(min_value=0, max_value=100_000)),
        status=derive_status(rating),
        most_recent_rating=rating,
        ease_factor=draw(ease_factors()),
        interval_days=draw(intervals()),
        repetition_count=draw(repetition_counts()),
        next_review_date=draw(dates()),
        created_date=draw(dates()),
        last_reviewed_at=draw(st.none() | timestamps()),
    )


# ---------------------------------------------------------------------------
# Rating sequences for stateful SRS testing
# ---------------------------------------------------------------------------


def rating_sequences() -> st.SearchStrategy[list[RecallRating]]:
    """A finite chain of recall ratings (length 0-30) for stateful SRS tests.

    Driving ``schedule()`` repeatedly over such a chain exercises the invariant
    that, after every step, the ease factor stays >= 1.3, the interval stays
    >= 1, and the repetition count stays >= 0 (Requirements 3.12, 3.13), as well
    as the "Again" reset and the first-successful-review ladder along the way.
    """
    return st.lists(recall_ratings(), min_size=0, max_size=30)
