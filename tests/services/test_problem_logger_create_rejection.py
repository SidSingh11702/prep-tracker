"""Property test: invalid submissions never create a record (Property 10).

This module isolates **Property 10** from the design's correctness properties so
a failure here points squarely at :meth:`ProblemLogger.create`'s validation gate
(``services/problem_logger.py``) rather than at the pure validation rules (which
have their own unit tests in ``tests/domain/test_validation.py``) or the store
round-trip (``tests/persistence/test_store_roundtrip.py``).

Property 10 - *Invalid submissions never create a record*
    For any submission that is invalid in one of the three validated fields -
    an absent/empty/whitespace title (Req 1.3), a Problem_Difficulty outside
    {Easy, Medium, Hard} (Req 1.4), or a Recall_Rating outside
    {Again, Hard, Good, Easy} (Req 1.5) - ``create`` returns ``Result.err`` whose
    errors identify the offending field, and the store's record set is left
    exactly as it was; nothing is persisted (Req 1.10).

**Validates: Requirements 1.3, 1.4, 1.5, 1.10.**

How the property is exercised
    A ``@st.composite`` strategy (:func:`_invalid_submissions`) corrupts exactly
    one field of an otherwise-valid submission and reports which field it
    corrupted, so the three offending-field families (title / difficulty /
    rating) are all generated and the expected offending field is known per
    example. Because exactly one field is corrupted, the rejection must name
    that field and no other.

    The store is *pre-seeded* with 0-3 genuinely valid submissions that DO
    persist. This doubles as a positive control - it proves the create/persist
    path actually writes, so "the record set is unchanged after a rejected
    create" is a real invariant and not an artifact of a store that never writes.
    The rejected create must then leave that seeded set byte-for-byte identical.

Test harness note (why no pytest fixture):
    Hypothesis runs the test body once per generated example. A single shared,
    function-scoped temp database would be reused across every example and
    Hypothesis would raise ``HealthCheck.function_scoped_fixture``. Instead a
    *fresh* SQLite database is created **inside the test body** for every example
    via :class:`tempfile.TemporaryDirectory`, which isolates examples and
    sidesteps the health check. The per-example deadline is disabled because the
    work is real disk I/O (create file + schema, a few inserts, two reloads)
    whose timing is not what this property asserts.

Note on constructing invalid enum values: ``Submission.difficulty`` is typed
``Difficulty | None`` and ``Submission.rating`` is typed ``RecallRating``, so a
raw string or ``None`` is not a member at the type level. ``Submission`` is a
plain (non-frozen) dataclass and Python does not enforce annotations at runtime,
so we deliberately pass wrong-typed sentinels (via :func:`typing.cast`) to drive
the runtime ``isinstance`` checks that back validation's ``invalid_enum`` /
``missing`` reports - the same technique used in ``tests/domain/test_validation.py``.

Implemented in Task 8.2 of the implementation plan.
"""

from __future__ import annotations

import tempfile
from datetime import date
from pathlib import Path
from typing import cast

from hypothesis import given, settings, strategies as st

from prep_tracker.domain.models import Difficulty, RecallRating, Submission
from prep_tracker.domain.validation import ValidationError
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.problem_logger import ProblemLogger
from tests.strategies import (
    companies,
    difficulties,
    free_text,
    patterns,
    recall_ratings,
    titles,
)

# A fixed creation date; the value is irrelevant to validation (the gate runs
# before any scheduling), so any date works and a constant keeps examples cheap.
_TODAY = date(2024, 1, 1)


# ---------------------------------------------------------------------------
# Strategies for each family of invalidity (one corrupted field at a time)
# ---------------------------------------------------------------------------


def _invalid_titles() -> st.SearchStrategy[str]:
    """A title that fails validation: empty/whitespace-only (Req 1.3) or > 200.

    Whitespace-only titles (including the empty string) trim to empty and are
    reported as a *missing* title; oversized titles are built from non-whitespace
    letters so trimming cannot shrink them back under the 200-char bound, leaving
    them unambiguously *out_of_range*. Either way the offending field is "title".
    """
    whitespace_only = st.text(
        alphabet=" \t\n\r\x0b\x0c\u00a0\u2009\u2028\u2029\u3000",
        min_size=0,
        max_size=8,
    )
    # Pure letters => str.strip() is a no-op => trimmed length stays >= 201 > 200.
    oversized = st.integers(min_value=201, max_value=260).map(lambda n: "a" * n)
    return st.one_of(
        st.sampled_from(["", "   ", "\t\n", " " * 5, "\u00a0\u2009\u3000"]),
        whitespace_only,
        oversized,
    )


def _invalid_difficulties() -> st.SearchStrategy[object]:
    """A difficulty that fails validation (Req 1.4): ``None`` or a non-member.

    ``None`` is reported as *missing*; any non-``Difficulty`` value (a plain
    string - even one spelling a member name - or an int) is *invalid_enum*,
    because validation checks ``isinstance(value, Difficulty)`` and a plain
    ``str`` is not an enum member.
    """
    return st.one_of(
        st.none(),
        st.sampled_from(
            ["Trivial", "Insane", "Medium", "medium", "easy", "Difficulty.Easy", 0, 1, 2]
        ),
    )


def _invalid_ratings() -> st.SearchStrategy[object]:
    """A recall rating that fails validation (Req 1.5): ``None`` or a non-member.

    ``None`` is reported as *missing*; any non-``RecallRating`` value is
    *invalid_enum* (the plain string "Good" is not ``RecallRating.Good``).
    """
    return st.one_of(
        st.none(),
        st.sampled_from(["Good", "good", "Maybe", "Again ", "RecallRating.Good", 0, 3, 5]),
    )


@st.composite
def _invalid_submissions(draw: st.DrawFn) -> tuple[Submission, str]:
    """Build an invalid ``Submission`` plus the single field it is invalid in.

    Exactly one of the three validated fields is corrupted while the other two
    are drawn from their valid strategies, so the returned ``(submission,
    field)`` pair has a known, unique offending field. The optional, unvalidated
    fields (url/pattern/company/notes/time taken) are left at their defaults
    here; they cannot affect validation.
    """
    which = draw(st.sampled_from(("title", "difficulty", "rating")))

    if which == "title":
        return (
            Submission(
                title=draw(_invalid_titles()),
                rating=draw(recall_ratings()),
                difficulty=draw(difficulties()),
            ),
            "title",
        )
    if which == "difficulty":
        return (
            Submission(
                title=draw(titles()),
                rating=draw(recall_ratings()),
                difficulty=cast(Difficulty, draw(_invalid_difficulties())),
            ),
            "difficulty",
        )
    # which == "rating"
    return (
        Submission(
            title=draw(titles()),
            rating=cast(RecallRating, draw(_invalid_ratings())),
            difficulty=draw(difficulties()),
        ),
        "rating",
    )


@st.composite
def _valid_submissions(draw: st.DrawFn) -> Submission:
    """A fully valid ``Submission`` (passes validation, so ``create`` persists it).

    Used to pre-seed the store: the title is a valid 1-200 char title, the
    difficulty and rating are real enum members, and the optional fields are
    arbitrary (validation ignores them). Such a submission is always accepted.
    """
    return Submission(
        title=draw(titles()),
        rating=draw(recall_ratings()),
        difficulty=draw(difficulties()),
        url=draw(free_text()),
        pattern=draw(patterns()),
        company=draw(companies()),
        notes=draw(free_text(max_size=300)),
        time_taken_minutes=draw(st.none() | st.integers(min_value=0, max_value=100_000)),
    )


# ---------------------------------------------------------------------------
# Property 10
# ---------------------------------------------------------------------------


@settings(max_examples=200, deadline=None)
@given(case=_invalid_submissions(), seed=st.lists(_valid_submissions(), max_size=3))
def test_invalid_submission_never_creates_a_record(
    case: tuple[Submission, str], seed: list[Submission]
) -> None:
    # Feature: interview-prep-tracker, Property 10: Invalid submissions never create a record
    """Validates: Requirements 1.3, 1.4, 1.5, 1.10.

    An invalid submission is rejected with a validation error that identifies the
    offending field, and the store's record set is left unchanged - nothing is
    persisted. The store is pre-seeded with valid records (which DO persist) so
    the "unchanged" check guards against any write, not merely against an
    always-empty store.
    """
    submission, expected_field = case

    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "create_rejection.db")
        logger = ProblemLogger(store)

        # Positive control / baseline: valid submissions are accepted and stored.
        for valid in seed:
            seeded = logger.create(valid, _TODAY)
            assert seeded.is_ok, "a valid submission must be accepted and persisted"

        before = store.load_all()
        assert len(before) == len(seed), "every valid seed must have persisted"

        # The system under test: attempt to create an invalid submission.
        result = logger.create(submission, _TODAY)

        after = store.load_all()

    # --- the submission is rejected (Req 1.10) ---------------------------
    assert result.is_err, "an invalid submission must be rejected"
    assert result.value is None, "a rejected create carries no record"

    errors = result.error
    assert isinstance(errors, list) and errors, "rejection carries a non-empty error list"
    assert all(isinstance(e, ValidationError) for e in errors)

    # --- the offending field is identified (Req 1.3 / 1.4 / 1.5) ---------
    offending_fields = {e.field for e in errors}
    assert expected_field in offending_fields, (
        f"the {expected_field!r} error must be reported; got {offending_fields}"
    )
    # Exactly one field was corrupted, so it is the only field reported.
    assert offending_fields == {expected_field}

    # --- nothing was persisted: the record set is unchanged (Req 1.10) ---
    assert after == before, "a rejected create must not change the stored records"
    assert len(after) == len(seed)


# ---------------------------------------------------------------------------
# Positive control (deterministic): a valid submission persists exactly one record
# ---------------------------------------------------------------------------


def test_valid_submission_persists_exactly_one_record() -> None:
    """A valid submission is accepted and adds exactly one stored record.

    A deterministic counterpart to the rejection property: it pins that the
    create/persist path genuinely writes, so a rejection is a real difference
    from acceptance (not a store that never persists). This keeps the "nothing
    persisted" assertion in the property test meaningful.
    """
    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "create_accept.db")
        logger = ProblemLogger(store)

        assert store.load_all() == [], "store starts empty"

        result = logger.create(
            Submission(
                title="Two Sum",
                rating=RecallRating.Good,
                difficulty=Difficulty.Easy,
            ),
            _TODAY,
        )

        assert result.is_ok, "a valid submission must be accepted"
        stored = store.load_all()

    assert len(stored) == 1, "exactly one record is persisted"
    assert stored[0].title == "Two Sum"
    assert stored[0].difficulty is Difficulty.Easy
    assert stored[0].most_recent_rating is RecallRating.Good
