"""Property test: editing preserves scheduling, invalid edits change nothing (Property 11).

This module isolates **Property 11** from the design's correctness properties so
a failure here points squarely at :meth:`ProblemLogger.edit`
(``services/problem_logger.py``) -- its validation gate (Req 2.2, 2.4) and its
"non-scheduling attributes only" update (Req 2.1, 2.3) -- rather than at the pure
validation rules (covered by ``tests/domain/test_validation.py``) or the store
round-trip (covered by ``tests/persistence/test_store_roundtrip.py``).

Property 11 - *Editing metadata preserves scheduling state, and invalid edits change nothing*
    For any existing record and any edit to its non-scheduling attributes, a
    **valid** edit persists exactly the provided (non-``None``) attribute values
    while leaving Status, Ease_Factor, Interval, Repetition_Count and
    Next_Review_Date - along with the id, most-recent rating, created date and
    last-reviewed timestamp - unchanged (Req 2.1, 2.3); an **invalid** edit (a
    title cleared to empty/whitespace, Req 2.2, or a Problem_Difficulty outside
    {Easy, Medium, Hard}, Req 2.4) is rejected with a validation error that names
    the offending field and leaves the entire stored record unchanged.

**Validates: Requirements 2.1, 2.2, 2.3, 2.4.**

How the property is exercised
    The property splits cleanly into two universally-quantified halves, each its
    own test so a failure isolates to one behaviour:

    * :func:`test_valid_edit_preserves_scheduling_state` (Req 2.1, 2.3) seeds a
      record via :meth:`ProblemLogger.create`, applies a generated *valid*
      ``EditFields`` (each field independently "leave unchanged" (``None``) or a
      valid new value), and asserts every scheduling/identity field is preserved
      while every provided metadata field took the edited value and every omitted
      field kept the original.
    * :func:`test_invalid_edit_changes_nothing` (Req 2.2, 2.4) seeds a record and
      applies a generated *invalid* ``EditFields`` that corrupts exactly one
      validated field (title -> whitespace-only/empty, or difficulty -> a
      non-``Difficulty`` value), then asserts the edit is rejected with that one
      field named and the stored record - read both before and after, and across
      ``load_all`` - is byte-for-byte identical.

    The two tests are complementary controls: the valid-edit test proves the
    edit/persist path genuinely *writes* (so the invalid-edit test's "unchanged"
    assertion is a real invariant, not an artifact of a store that never
    updates), and the invalid-edit test proves rejection truly writes *nothing*.

Capturing the baseline through the store
    Both the "original" and the post-edit "reloaded" records are read back via
    :meth:`DataStore.get`, so each passes through identical serialization. That
    makes the Ease_Factor comparison exact at two decimal places (Req 7.7) and
    lets the unchanged-record check use plain dataclass equality.

Test harness note (why no pytest fixture):
    Hypothesis runs the test body once per generated example, so a single
    shared, function-scoped temp database would be reused across every example
    and Hypothesis would raise ``HealthCheck.function_scoped_fixture``. Instead a
    *fresh* SQLite database is created **inside the test body** for every example
    via :class:`tempfile.TemporaryDirectory`, which isolates each example and
    sidesteps the health check; the context manager cleans up the database file
    afterwards. The per-example deadline is disabled because the work is real
    disk I/O (create file + schema, one insert, an edit, a couple of reads) whose
    timing is not what this property asserts.

Note on constructing an invalid difficulty: ``EditFields.difficulty`` is typed
``Difficulty | None``, so a raw string is not a member at the type level.
``EditFields`` is a plain (non-frozen) dataclass and Python does not enforce
annotations at runtime, so we deliberately pass a wrong-typed sentinel (via
:func:`typing.cast`) to drive the runtime ``isinstance`` check that backs
validation's ``invalid_enum`` report - the same technique used in
``tests/services/test_problem_logger_create_rejection.py``.

Implemented in Task 8.4 of the implementation plan.
"""

from __future__ import annotations

import tempfile
from datetime import date
from pathlib import Path
from typing import cast

from hypothesis import given, settings, strategies as st

from prep_tracker.domain.models import Difficulty, EditFields, ProblemRecord, Submission
from prep_tracker.domain.rounding import quantize_ease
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

# A fixed creation date for the seeded record; the value is irrelevant to the
# property (an edit never touches scheduling), so a constant keeps examples
# cheap and the seeded record's scheduling state reproducible.
_TODAY = date(2024, 1, 1)

# Titles that fail edit validation: empty or whitespace-only, which trim to
# empty and are reported as a *missing* title (Req 2.2). The offending field is
# always "title".
_INVALID_TITLES = st.sampled_from(
    ["", "  ", "\t\n", " " * 4, "\u00a0\u2009", "\r\n\t", "\u3000"]
)

# Difficulty values that fail edit validation (Req 2.4): plain (non-enum)
# values. ``isinstance(value, Difficulty)`` is False for every one of these -
# even the strings spelling a member name - so each is reported as
# *invalid_enum* with the offending field "difficulty".
_INVALID_DIFFICULTIES = st.sampled_from(
    ["Trivial", "Insane", "Medium", "medium", "easy", "HARD", "Difficulty.Easy", ""]
)


# ---------------------------------------------------------------------------
# Strategies
# ---------------------------------------------------------------------------


@st.composite
def _seed_submissions(draw: st.DrawFn) -> Submission:
    """A fully valid ``Submission`` used to seed a stored record to edit.

    The title is a valid 1-200 char title, the difficulty and rating are real
    enum members, and the optional fields are arbitrary (validation ignores
    them), so :meth:`ProblemLogger.create` always accepts it and persists a
    record whose scheduling state and id the edit must then preserve.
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


@st.composite
def _valid_edits(draw: st.DrawFn) -> EditFields:
    """A valid ``EditFields``: each field independently ``None`` or a new value.

    ``None`` means "leave this attribute unchanged"; a non-``None`` value is a
    valid replacement (a non-whitespace title from :func:`titles`, a real
    ``Difficulty``, arbitrary text for the free-text fields, an int or ``None``
    for the time taken). Because every supplied title is valid and every supplied
    difficulty is a real member, the edit as a whole always passes validation.
    """
    return EditFields(
        title=draw(st.none() | titles()),
        url=draw(st.none() | free_text()),
        difficulty=draw(st.none() | difficulties()),
        pattern=draw(st.none() | patterns()),
        company=draw(st.none() | companies()),
        notes=draw(st.none() | free_text(max_size=300)),
        time_taken_minutes=draw(st.none() | st.integers(min_value=0, max_value=100_000)),
    )


@st.composite
def _invalid_edits(draw: st.DrawFn) -> tuple[EditFields, str]:
    """Build an invalid ``EditFields`` plus the single field it is invalid in.

    Exactly one validated field is corrupted - the title (cleared to
    empty/whitespace, Req 2.2) or the difficulty (set to a non-``Difficulty``
    value, Req 2.4) - while the *other* validated field is left valid or
    ``None`` (unchanged), so the returned ``(edit, field)`` pair has a known,
    unique offending field. The unvalidated fields (url/pattern/company/notes/
    time taken) are arbitrary; they cannot affect validation.
    """
    which = draw(st.sampled_from(("title", "difficulty")))

    if which == "title":
        return (
            EditFields(
                title=draw(_INVALID_TITLES),
                url=draw(st.none() | free_text()),
                # valid or unchanged, so it never adds a second error:
                difficulty=draw(st.none() | difficulties()),
                pattern=draw(st.none() | patterns()),
                company=draw(st.none() | companies()),
                notes=draw(st.none() | free_text(max_size=300)),
                time_taken_minutes=draw(
                    st.none() | st.integers(min_value=0, max_value=100_000)
                ),
            ),
            "title",
        )

    # which == "difficulty"
    return (
        EditFields(
            # valid or unchanged, so it never adds a second error:
            title=draw(st.none() | titles()),
            url=draw(st.none() | free_text()),
            difficulty=cast(Difficulty, draw(_INVALID_DIFFICULTIES)),
            pattern=draw(st.none() | patterns()),
            company=draw(st.none() | companies()),
            notes=draw(st.none() | free_text(max_size=300)),
            time_taken_minutes=draw(
                st.none() | st.integers(min_value=0, max_value=100_000)
            ),
        ),
        "difficulty",
    )


# ---------------------------------------------------------------------------
# Assertion helper
# ---------------------------------------------------------------------------


def _assert_metadata_field(
    reloaded: ProblemRecord, original: ProblemRecord, name: str, edit_value: object
) -> None:
    """Assert one edited attribute: it took ``edit_value`` or stayed unchanged.

    A ``None`` ``edit_value`` means the field was not supplied, so the reloaded
    record must keep the original value (Req 2.1/2.3 "leave unchanged"); any
    other value means the field was supplied and the reloaded record must carry
    exactly it.
    """
    actual = getattr(reloaded, name)
    if edit_value is None:
        assert actual == getattr(original, name), (
            f"{name!r} was not supplied and must be left unchanged"
        )
    else:
        assert actual == edit_value, f"{name!r} must equal the supplied edited value"


# ---------------------------------------------------------------------------
# Property 11 - part A: a valid edit preserves scheduling state (Req 2.1, 2.3)
# ---------------------------------------------------------------------------


@settings(max_examples=150, deadline=None)
@given(submission=_seed_submissions(), edit=_valid_edits())
def test_valid_edit_preserves_scheduling_state(
    submission: Submission, edit: EditFields
) -> None:
    # Feature: interview-prep-tracker, Property 11: Editing metadata preserves scheduling state, and invalid edits change nothing
    """Validates: Requirements 2.1, 2.3.

    A valid edit updates exactly the provided (non-``None``) non-scheduling
    fields and preserves all scheduling state (Status, Ease_Factor, Interval,
    Repetition_Count, Next_Review_Date) along with id, most-recent rating,
    created date and last-reviewed timestamp.
    """
    # A fresh database per example keeps examples isolated and avoids the
    # function-scoped-fixture health check (see the module docstring).
    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "edit_valid.db")
        logger = ProblemLogger(store)

        created = logger.create(submission, _TODAY)
        assert created.is_ok and created.value is not None, "seed create must succeed"
        problem_id = created.value.id
        assert problem_id is not None

        # Capture the stored baseline through the store so the Ease_Factor and
        # date serialization matches the post-edit reload exactly.
        original = store.get(problem_id)
        assert original is not None

        result = logger.edit(problem_id, edit)
        assert result.is_ok, "a valid edit must be accepted"
        assert result.error is None

        reloaded = store.get(problem_id)
    assert reloaded is not None, "the edited record must still be stored"

    # --- scheduling state + identity preserved (Req 2.3) -----------------
    assert reloaded.status == original.status
    assert quantize_ease(reloaded.ease_factor) == quantize_ease(original.ease_factor)
    assert reloaded.interval_days == original.interval_days
    assert reloaded.repetition_count == original.repetition_count
    assert reloaded.next_review_date == original.next_review_date
    assert reloaded.most_recent_rating == original.most_recent_rating
    assert reloaded.created_date == original.created_date
    assert reloaded.last_reviewed_at == original.last_reviewed_at
    assert reloaded.id == original.id

    # --- metadata updated for provided fields, preserved otherwise (Req 2.1)
    _assert_metadata_field(reloaded, original, "title", edit.title)
    _assert_metadata_field(reloaded, original, "url", edit.url)
    _assert_metadata_field(reloaded, original, "difficulty", edit.difficulty)
    _assert_metadata_field(reloaded, original, "pattern", edit.pattern)
    _assert_metadata_field(reloaded, original, "company", edit.company)
    _assert_metadata_field(reloaded, original, "notes", edit.notes)
    _assert_metadata_field(
        reloaded, original, "time_taken_minutes", edit.time_taken_minutes
    )

    # The returned record equals the reloaded record (the edit returns what it
    # persisted), so callers see exactly what is stored.
    assert result.value == reloaded


# ---------------------------------------------------------------------------
# Property 11 - part B: an invalid edit changes nothing (Req 2.2, 2.4)
# ---------------------------------------------------------------------------


@settings(max_examples=150, deadline=None)
@given(submission=_seed_submissions(), case=_invalid_edits())
def test_invalid_edit_changes_nothing(
    submission: Submission, case: tuple[EditFields, str]
) -> None:
    # Feature: interview-prep-tracker, Property 11: Editing metadata preserves scheduling state, and invalid edits change nothing
    """Validates: Requirements 2.2, 2.4.

    An invalid edit (whitespace-only title, or an invalid difficulty when
    provided) is rejected with a validation error that identifies the offending
    field, and the stored record is left byte-for-byte unchanged.
    """
    invalid_edit, expected_field = case

    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "edit_invalid.db")
        logger = ProblemLogger(store)

        created = logger.create(submission, _TODAY)
        assert created.is_ok and created.value is not None, "seed create must succeed"
        problem_id = created.value.id
        assert problem_id is not None

        before = store.get(problem_id)
        before_all = store.load_all()
        assert before is not None and len(before_all) == 1

        result = logger.edit(problem_id, invalid_edit)

        after = store.get(problem_id)
        after_all = store.load_all()

    # --- the edit is rejected with validation errors (Req 2.2, 2.4) ------
    assert result.is_err, "an invalid edit must be rejected"
    assert result.value is None, "a rejected edit carries no record"

    errors = result.error
    assert isinstance(errors, list) and errors, "rejection carries a non-empty error list"
    assert all(isinstance(e, ValidationError) for e in errors)

    # --- the offending field is identified, and only it (Req 2.2 / 2.4) --
    offending_fields = {e.field for e in errors}
    assert offending_fields == {expected_field}, (
        f"only the {expected_field!r} error must be reported; got {offending_fields}"
    )

    # --- the stored record is left entirely unchanged (Req 2.2, 2.4) -----
    assert after == before, "a rejected edit must leave the stored record unchanged"
    assert after_all == before_all, "a rejected edit must not change the record set"
