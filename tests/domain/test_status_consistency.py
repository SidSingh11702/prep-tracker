"""Property test for status-derivation consistency (Property 8).

Property 8 - *Status is always consistent with the most recent rating*:

    For any ``RecallRating``, :func:`derive_status` maps it to the correct
    ``Status``; and (the design's "one source of truth for derived values"
    modeling decision) a ``ProblemRecord``'s stored ``status`` always equals
    ``derive_status(most_recent_rating)``.

**Validates: Requirements 1.9, 5.2.**

The module pins Property 8 from two complementary angles:

* **Direct mapping** (:func:`test_derive_status_matches_independent_oracle`) -
  over every ``RecallRating``, ``derive_status`` returns a ``Status`` member and
  agrees with an *independent* oracle (a by-hand restatement of the mapping kept
  separate from the production table in ``prep_tracker.domain.status``). This is
  what gives the check teeth: the function is compared against a second source
  of truth, not against itself. The codomain (always a ``Status``) and the exact
  per-rating outcomes - ``Again -> Failed``, ``Hard -> Needs_Work``, and ``Good``
  and ``Easy`` both ``-> Solved`` (Req 1.9, 5.2) - are asserted explicitly.

* **Record-level consistency**
  (:func:`test_record_status_is_consistent_with_most_recent_rating`) - for any
  generated ``ProblemRecord``, the stored ``status`` equals
  ``derive_status(most_recent_rating)``. This pins the invariant that the
  redundant stored ``status`` column (kept queryable for the Status filter,
  Req 6.5) never drifts from the rating it is derived from - the guarantee that
  makes storing both fields safe.

Implemented in Task 3.2 of the implementation plan.
"""

from __future__ import annotations

from hypothesis import given, settings, strategies as st

from prep_tracker.domain.models import ProblemRecord, RecallRating, Status
from prep_tracker.domain.status import derive_status
from tests.strategies import problem_records, recall_ratings

# An INDEPENDENT oracle: a second, by-hand statement of the rating -> status
# mapping (Req 1.9, 5.2), kept deliberately separate from the production mapping
# in prep_tracker.domain.status. Asserting against this rather than re-importing
# the production table means the property checks the function against an
# independent source of truth instead of against itself.
_EXPECTED_STATUS: dict[RecallRating, Status] = {
    RecallRating.Again: Status.Failed,
    RecallRating.Hard: Status.Needs_Work,
    RecallRating.Good: Status.Solved,
    RecallRating.Easy: Status.Solved,
}


@settings(max_examples=200)
@given(rating=recall_ratings())
def test_derive_status_matches_independent_oracle(rating: RecallRating) -> None:
    # Feature: interview-prep-tracker, Property 8: Status is always consistent with the most recent rating
    """Validates: Requirements 1.9, 5.2.

    ``derive_status`` maps every ``RecallRating`` to the ``Status`` an
    independent oracle expects, the result is always a ``Status`` member, and
    the exact per-rating outcomes hold (Again -> Failed, Hard -> Needs_Work,
    Good and Easy both -> Solved).
    """
    result = derive_status(rating)

    # Codomain: the result is always a Status member.
    assert isinstance(result, Status)

    # Agrees with the independent oracle for every rating.
    assert result == _EXPECTED_STATUS[rating]

    # Explicit per-branch restatement of the mapping (Req 1.9, 5.2).
    if rating is RecallRating.Again:
        assert result is Status.Failed
    elif rating is RecallRating.Hard:
        assert result is Status.Needs_Work
    else:  # Good or Easy both collapse to Solved
        assert rating in (RecallRating.Good, RecallRating.Easy)
        assert result is Status.Solved


@settings(max_examples=200)
@given(record=problem_records())
def test_record_status_is_consistent_with_most_recent_rating(
    record: ProblemRecord,
) -> None:
    # Feature: interview-prep-tracker, Property 8: Status is always consistent with the most recent rating
    """Validates: Requirements 1.9, 5.2.

    A ``ProblemRecord``'s stored ``status`` always equals
    ``derive_status(most_recent_rating)`` - the redundant stored column never
    drifts from the rating it is derived from (design: "one source of truth for
    derived values").
    """
    # The stored status equals the status derived from the most recent rating.
    assert record.status == derive_status(record.most_recent_rating)

    # And it matches the independent oracle, so the invariant is pinned against
    # a source of truth separate from the production derivation function.
    assert record.status == _EXPECTED_STATUS[record.most_recent_rating]
