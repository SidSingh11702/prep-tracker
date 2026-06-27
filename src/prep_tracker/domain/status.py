"""Status derivation.

The single source of truth that maps the most recent ``RecallRating`` to a
``Status`` (Again -> Failed, Hard -> Needs_Work, Good|Easy -> Solved).

Keeping this mapping in one pure function guarantees the derived ``Status`` can
never drift out of sync with the rating wherever a rating is recorded -- at
creation (Req 1.9) and on every review (Req 5.2).

Placeholder created during project scaffolding (Task 1.1). Implemented in
Task 3.1 of the implementation plan.
_Requirements: 1.9, 5.2_
"""

from __future__ import annotations

from .models import RecallRating, Status

__all__ = ["derive_status"]


# Single source of truth for the rating -> status mapping (Req 1.9, 5.2).
# Again -> Failed; Hard -> Needs_Work; Good|Easy -> Solved.
_RATING_TO_STATUS: dict[RecallRating, Status] = {
    RecallRating.Again: Status.Failed,
    RecallRating.Hard: Status.Needs_Work,
    RecallRating.Good: Status.Solved,
    RecallRating.Easy: Status.Solved,
}


def derive_status(rating: RecallRating) -> Status:
    """Derive the summary ``Status`` from the most recent ``RecallRating``.

    This is the only place ``Status`` is produced, so every caller -- problem
    creation (Req 1.9) and the review action (Req 5.2) -- stays consistent.

    Mapping: ``Again -> Failed``; ``Hard -> Needs_Work``; ``Good`` and ``Easy``
    both ``-> Solved``.

    Args:
        rating: The most recent :class:`~prep_tracker.domain.models.RecallRating`
            recorded for a problem.

    Returns:
        The :class:`~prep_tracker.domain.models.Status` derived from ``rating``.

    Raises:
        ValueError: If ``rating`` is not a recognized ``RecallRating`` member.
            The mapping is total over the four defined members; this guard only
            trips on an unexpected value.
    """
    try:
        return _RATING_TO_STATUS[rating]
    except KeyError as exc:  # defensive: unreachable for valid RecallRating members
        raise ValueError(f"Unknown RecallRating: {rating!r}") from exc
