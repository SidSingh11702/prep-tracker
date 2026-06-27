"""Unit tests for submission and edit validation (Task 3.4).

Pins the worked examples and boundary cases for
:func:`prep_tracker.domain.validation.validate_submission` and
:func:`prep_tracker.domain.validation.validate_edit`. The functions are pure and
*total*: they never raise on bad input, they return a list of
:class:`~prep_tracker.domain.validation.ValidationError` (empty == valid). Every
error must identify the offending ``field`` ("title", "difficulty" or "rating"),
which these tests assert explicitly.

Note on exercising the ``invalid_enum`` branch: ``Submission.difficulty`` is
typed ``Difficulty | None`` and ``Submission.rating`` is typed ``RecallRating``,
so a raw invalid string cannot be a member at the type level. The dataclasses
are plain (non-frozen) and Python does not enforce annotations at runtime, so we
deliberately pass a wrong-typed sentinel (via :func:`typing.cast`) to drive the
runtime ``isinstance`` check that backs the ``invalid_enum`` reports.

Requirements covered:
- 1.3: absent/empty/whitespace title rejected, identifying the missing title.
- 1.4: invalid Problem_Difficulty rejected, identifying the difficulty.
- 1.5: missing/invalid Recall_Rating rejected, identifying the rating.
- 2.2: clearing a title to empty/whitespace on edit rejected, identifying title.
- 2.4: invalid Problem_Difficulty on edit rejected, identifying the difficulty.
Incidentally exercised: 1.2 (1-200 character title length bound).
"""

from __future__ import annotations

from typing import cast

import pytest

from prep_tracker.domain.models import (
    Difficulty,
    EditFields,
    RecallRating,
    Submission,
)
from prep_tracker.domain.validation import (
    ValidationError,
    validate_edit,
    validate_submission,
)


def _submission(**overrides: object) -> Submission:
    """Build a valid ``Submission``, overriding individual fields by keyword.

    The base is the canonical valid submission (title "Two Sum", rating Good,
    difficulty Easy); each test overrides only the field under test so the
    intent of every case stays obvious.
    """
    base: dict[str, object] = {
        "title": "Two Sum",
        "rating": RecallRating.Good,
        "difficulty": Difficulty.Easy,
    }
    base.update(overrides)
    return Submission(**base)  # type: ignore[arg-type]


def _error_for(errors: list[ValidationError], field: str) -> ValidationError | None:
    """Return the first error whose ``field`` matches, or ``None`` if absent."""
    for error in errors:
        if error.field == field:
            return error
    return None


class TestValidSubmission:
    """A well-formed submission produces no validation errors."""

    def test_valid_submission_has_no_errors(self) -> None:
        errors = validate_submission(_submission())

        assert errors == []

    @pytest.mark.parametrize("rating", list(RecallRating))
    @pytest.mark.parametrize("difficulty", list(Difficulty))
    def test_every_enum_combination_is_valid(
        self, rating: RecallRating, difficulty: Difficulty
    ) -> None:
        # Any real RecallRating + real Difficulty + non-empty title is valid.
        errors = validate_submission(
            _submission(rating=rating, difficulty=difficulty)
        )

        assert errors == []


class TestSubmissionTitle:
    """Title rules: required, trimmed, 1-200 characters (Req 1.3, 1.2)."""

    @pytest.mark.parametrize("title", ["", "   ", "\t\n", "          "])
    def test_absent_empty_or_whitespace_title_is_missing(self, title: str) -> None:
        # Req 1.3: a title that is empty or whitespace-only is rejected and the
        # error identifies the missing title.
        errors = validate_submission(_submission(title=title))

        assert any(e.field == "title" for e in errors)
        title_error = _error_for(errors, "title")
        assert title_error is not None
        assert title_error.code == "missing"

    def test_single_character_title_is_valid(self) -> None:
        # Req 1.2 lower bound: a 1-character title is allowed.
        errors = validate_submission(_submission(title="a"))

        assert _error_for(errors, "title") is None

    def test_title_of_exactly_200_chars_is_valid(self) -> None:
        # Req 1.2 upper bound (inclusive): 200 characters is still valid.
        errors = validate_submission(_submission(title="a" * 200))

        assert _error_for(errors, "title") is None

    def test_title_of_201_chars_is_out_of_range(self) -> None:
        # Req 1.2: one past the bound is rejected as out_of_range (not missing),
        # and the error identifies the title.
        errors = validate_submission(_submission(title="a" * 201))

        title_error = _error_for(errors, "title")
        assert title_error is not None
        assert title_error.field == "title"
        assert title_error.code == "out_of_range"

    def test_title_length_is_measured_after_trimming(self) -> None:
        # 200 non-space chars padded with surrounding whitespace trims back to
        # 200, so it stays valid even though the raw length exceeds 200.
        padded = "   " + ("a" * 200) + "   "
        errors = validate_submission(_submission(title=padded))

        assert _error_for(errors, "title") is None


class TestSubmissionDifficulty:
    """Difficulty rules: required, one of Easy/Medium/Hard (Req 1.4)."""

    def test_none_difficulty_is_missing(self) -> None:
        errors = validate_submission(_submission(difficulty=None))

        difficulty_error = _error_for(errors, "difficulty")
        assert difficulty_error is not None
        assert difficulty_error.field == "difficulty"
        assert difficulty_error.code == "missing"

    @pytest.mark.parametrize("bogus", ["Trivial", "Medium", "easy", 1])
    def test_non_difficulty_value_is_invalid_enum(self, bogus: object) -> None:
        # Req 1.4: a value that is not a Difficulty member is rejected as an
        # invalid enum. The dataclass typing is bypassed deliberately (see the
        # module docstring) to reach the runtime isinstance check. Note "Medium"
        # as a plain string is NOT Difficulty.Medium, so it is still invalid.
        errors = validate_submission(
            _submission(difficulty=cast(Difficulty, bogus))
        )

        difficulty_error = _error_for(errors, "difficulty")
        assert difficulty_error is not None
        assert difficulty_error.field == "difficulty"
        assert difficulty_error.code == "invalid_enum"


class TestSubmissionRating:
    """Rating rules: required, one of Again/Hard/Good/Easy (Req 1.5)."""

    def test_none_rating_is_missing(self) -> None:
        errors = validate_submission(_submission(rating=cast(RecallRating, None)))

        rating_error = _error_for(errors, "rating")
        assert rating_error is not None
        assert rating_error.field == "rating"
        assert rating_error.code == "missing"

    @pytest.mark.parametrize("bogus", ["Good", "good", "Maybe", 3])
    def test_non_rating_value_is_invalid_enum(self, bogus: object) -> None:
        # Req 1.5: a value that is not a RecallRating member is rejected as an
        # invalid enum (the plain string "Good" is not RecallRating.Good).
        errors = validate_submission(_submission(rating=cast(RecallRating, bogus)))

        rating_error = _error_for(errors, "rating")
        assert rating_error is not None
        assert rating_error.field == "rating"
        assert rating_error.code == "invalid_enum"


class TestSubmissionCollectsAllViolations:
    """Validation reports every violation; it never short-circuits (Req 1.3-1.5)."""

    def test_empty_title_none_difficulty_none_rating_reports_all_three(self) -> None:
        sub = _submission(
            title="",
            difficulty=None,
            rating=cast(RecallRating, None),
        )

        errors = validate_submission(sub)

        # All three offending fields are identified together.
        assert {e.field for e in errors} == {"title", "difficulty", "rating"}
        # Each is reported as missing in this case.
        assert _error_for(errors, "title").code == "missing"  # type: ignore[union-attr]
        assert _error_for(errors, "difficulty").code == "missing"  # type: ignore[union-attr]
        assert _error_for(errors, "rating").code == "missing"  # type: ignore[union-attr]

    def test_oversized_title_and_bogus_difficulty_reported_together(self) -> None:
        sub = _submission(
            title="a" * 201,
            difficulty=cast(Difficulty, "Trivial"),
        )

        errors = validate_submission(sub)

        assert _error_for(errors, "title").code == "out_of_range"  # type: ignore[union-attr]
        assert _error_for(errors, "difficulty").code == "invalid_enum"  # type: ignore[union-attr]
        # Rating was valid, so no rating error.
        assert _error_for(errors, "rating") is None


class TestValidateEdit:
    """Edit fields are optional (None == leave unchanged) (Req 2.2, 2.4)."""

    def test_all_none_edit_is_valid(self) -> None:
        # Nothing supplied means nothing to validate.
        assert validate_edit(EditFields()) == []

    def test_edit_with_valid_fields_is_valid(self) -> None:
        edit = EditFields(title="Valid Title", difficulty=Difficulty.Hard)

        assert validate_edit(edit) == []

    @pytest.mark.parametrize("title", ["", "  ", "\t", "\n  "])
    def test_clearing_title_to_empty_or_whitespace_is_missing(self, title: str) -> None:
        # Req 2.2: clearing the title to empty/whitespace on edit is rejected and
        # the error identifies the missing title.
        errors = validate_edit(EditFields(title=title))

        title_error = _error_for(errors, "title")
        assert title_error is not None
        assert title_error.field == "title"
        assert title_error.code == "missing"

    def test_edit_title_over_200_chars_is_out_of_range(self) -> None:
        # The same 1-200 length bound applies when a title is supplied on edit.
        errors = validate_edit(EditFields(title="a" * 201))

        title_error = _error_for(errors, "title")
        assert title_error is not None
        assert title_error.code == "out_of_range"

    def test_edit_valid_difficulty_is_valid(self) -> None:
        assert validate_edit(EditFields(difficulty=Difficulty.Medium)) == []

    @pytest.mark.parametrize("bogus", ["Trivial", "Easy", 0])
    def test_edit_bogus_difficulty_is_invalid_enum(self, bogus: object) -> None:
        # Req 2.4: an invalid difficulty supplied on edit is rejected and the
        # error identifies the difficulty.
        errors = validate_edit(EditFields(difficulty=cast(Difficulty, bogus)))

        difficulty_error = _error_for(errors, "difficulty")
        assert difficulty_error is not None
        assert difficulty_error.field == "difficulty"
        assert difficulty_error.code == "invalid_enum"

    def test_edit_does_not_validate_omitted_difficulty(self) -> None:
        # A None difficulty on edit means "leave unchanged" and is NOT flagged
        # as missing (unlike a create), even when the title is being changed.
        errors = validate_edit(EditFields(title="Still Valid"))

        assert errors == []


class TestValidationErrorShape:
    """Every returned error is a ValidationError identifying its field."""

    def test_errors_are_validation_error_instances(self) -> None:
        errors = validate_submission(
            _submission(title="", difficulty=None, rating=cast(RecallRating, None))
        )

        assert errors  # non-empty
        for error in errors:
            assert isinstance(error, ValidationError)
            # The offending field is always identified and the message is human
            # readable (non-empty).
            assert error.field in {"title", "difficulty", "rating"}
            assert error.message
