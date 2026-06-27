"""Validation of submissions and edits.

Pure functions that check a :class:`~prep_tracker.domain.models.Submission`
(problem creation) or :class:`~prep_tracker.domain.models.EditFields` (problem
edit) and return a list of :class:`ValidationError`. An empty list means the
input is valid; this keeps the domain core total -- it never raises on bad
input, it reports every violation it finds as a value (see design.md, "Error
Handling").

Rules implemented here:

* Title (Req 1.3, 1.10, 2.2): required on create, optional on edit. Whitespace
  is trimmed *before* measuring, so a whitespace-only title is rejected, and the
  trimmed length must be 1-200 characters (Req 1.2).
* Difficulty (Req 1.4, 2.4): must be one of ``Easy``, ``Medium`` or ``Hard``;
  required on create, validated only when present on edit.
* Recall rating (Req 1.5): required on create and must be one of ``Again``,
  ``Hard``, ``Good`` or ``Easy``.

Every error identifies the offending ``field`` ("title", "difficulty" or
"rating") as the requirements demand.

Implemented in Task 3.3 of the implementation plan.
_Requirements: 1.3, 1.4, 1.5, 1.10, 2.2, 2.4_
"""

from __future__ import annotations

from dataclasses import dataclass

from .models import Difficulty, EditFields, RecallRating, Submission

__all__ = [
    "ValidationError",
    "validate_submission",
    "validate_edit",
]


# Title length bounds (Req 1.2: "a text value of 1 to 200 characters"),
# measured on the whitespace-trimmed title.
MIN_TITLE_LENGTH = 1
MAX_TITLE_LENGTH = 200

# Stable codes for ValidationError.code (see design.md, "Error Handling").
CODE_MISSING = "missing"
CODE_INVALID_ENUM = "invalid_enum"
CODE_OUT_OF_RANGE = "out_of_range"


@dataclass(frozen=True)
class ValidationError:
    """A single validation failure that identifies the offending field.

    Returned (never raised) so callers must handle invalid input explicitly and
    the pure core stays total. Frozen so errors are immutable value objects that
    compare and hash by their contents.

    Attributes:
        field: The offending input field -- "title", "difficulty" or "rating".
        code: A stable machine-readable reason: ``"missing"``,
            ``"invalid_enum"`` or ``"out_of_range"``.
        message: A human-readable description of the violation.
    """

    field: str
    code: str
    message: str


def validate_submission(sub: Submission) -> list[ValidationError]:
    """Validate a new-problem submission, returning every violation found.

    Checks the title (Req 1.3, 1.10 and the 1-200 length bound of Req 1.2),
    the difficulty (Req 1.4) and the recall rating (Req 1.5). All violations are
    collected rather than short-circuiting at the first, so the caller can
    surface them together.

    Args:
        sub: The :class:`~prep_tracker.domain.models.Submission` to validate.

    Returns:
        A list of :class:`ValidationError`; an empty list means the submission
        is valid and a :class:`~prep_tracker.domain.models.ProblemRecord` may be
        created (Req 1.10).
    """
    errors: list[ValidationError] = []

    _check_title(sub.title, required=True, errors=errors)
    _check_difficulty(sub.difficulty, required=True, errors=errors)
    _check_rating(sub.rating, errors=errors)

    return errors


def validate_edit(edit: EditFields) -> list[ValidationError]:
    """Validate an edit to an existing problem, returning every violation found.

    Edit fields are optional: a field left as ``None`` means "leave unchanged"
    and is not validated. When the title is provided it must not be cleared to
    an empty or whitespace-only value (Req 2.2), and when the difficulty is
    provided it must be one of ``Easy``, ``Medium`` or ``Hard`` (Req 2.4).

    Args:
        edit: The :class:`~prep_tracker.domain.models.EditFields` to validate.

    Returns:
        A list of :class:`ValidationError`; an empty list means the edit is
        valid. On any violation the caller must leave the stored record
        unchanged (Req 2.2, 2.4).
    """
    errors: list[ValidationError] = []

    if edit.title is not None:
        _check_title(edit.title, required=True, errors=errors)
    if edit.difficulty is not None:
        _check_difficulty(edit.difficulty, required=True, errors=errors)

    return errors


# ---------------------------------------------------------------------------
# Field checks (shared by submission and edit validation)
# ---------------------------------------------------------------------------


def _check_title(
    title: object, *, required: bool, errors: list[ValidationError]
) -> None:
    """Validate a title value, appending any violation to ``errors``.

    The title is trimmed before measuring, so a whitespace-only value is treated
    as empty (Req 1.3, 2.2). A present, non-empty title must be at most
    ``MAX_TITLE_LENGTH`` characters once trimmed (Req 1.2).

    Args:
        title: The candidate title (``None`` means absent).
        required: Whether an absent/empty title is itself an error. Callers pass
            ``True`` once they have decided the title is in play (always for a
            create; for an edit only when a value was supplied).
        errors: The accumulator list to append a :class:`ValidationError` to.
    """
    if title is None or not isinstance(title, str) or not title.strip():
        if required:
            errors.append(
                ValidationError(
                    "title",
                    CODE_MISSING,
                    "Title is required and must not be empty or whitespace only.",
                )
            )
        return

    trimmed_length = len(title.strip())
    if trimmed_length > MAX_TITLE_LENGTH:
        errors.append(
            ValidationError(
                "title",
                CODE_OUT_OF_RANGE,
                f"Title must be at most {MAX_TITLE_LENGTH} characters; "
                f"got {trimmed_length}.",
            )
        )


def _check_difficulty(
    difficulty: object, *, required: bool, errors: list[ValidationError]
) -> None:
    """Validate a difficulty value, appending any violation to ``errors``.

    A valid difficulty is a :class:`~prep_tracker.domain.models.Difficulty`
    member (``Easy``, ``Medium`` or ``Hard``). An absent value is reported as
    missing when ``required`` (Req 1.4); any non-``Difficulty`` value is reported
    as an invalid enum (Req 1.4, 2.4).

    Args:
        difficulty: The candidate difficulty (``None`` means absent).
        required: Whether an absent difficulty is itself an error.
        errors: The accumulator list to append a :class:`ValidationError` to.
    """
    if difficulty is None:
        if required:
            errors.append(
                ValidationError(
                    "difficulty",
                    CODE_MISSING,
                    "Problem difficulty is required; choose one of "
                    "Easy, Medium, or Hard.",
                )
            )
        return

    if not isinstance(difficulty, Difficulty):
        errors.append(
            ValidationError(
                "difficulty",
                CODE_INVALID_ENUM,
                "Problem difficulty must be one of Easy, Medium, or Hard.",
            )
        )


def _check_rating(rating: object, *, errors: list[ValidationError]) -> None:
    """Validate a recall rating value, appending any violation to ``errors``.

    A valid rating is a :class:`~prep_tracker.domain.models.RecallRating` member
    (``Again``, ``Hard``, ``Good`` or ``Easy``). An absent rating is reported as
    missing and any non-``RecallRating`` value as an invalid enum (Req 1.5).

    Args:
        rating: The candidate rating (``None`` means absent).
        errors: The accumulator list to append a :class:`ValidationError` to.
    """
    if rating is None:
        errors.append(
            ValidationError(
                "rating",
                CODE_MISSING,
                "Recall rating is required; choose one of "
                "Again, Hard, Good, or Easy.",
            )
        )
        return

    if not isinstance(rating, RecallRating):
        errors.append(
            ValidationError(
                "rating",
                CODE_INVALID_ENUM,
                "Recall rating must be one of Again, Hard, Good, or Easy.",
            )
        )
