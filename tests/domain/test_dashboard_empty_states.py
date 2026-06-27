"""Unit tests for the dashboard empty-state behaviours (Task 4.12).

Pins the empty/edge states that the dashboard property tests intentionally
exclude, where the *absence* of (usable) records changes the shape of the
result rather than just its values:

- **Pattern coverage (Req 8.7)** -- with no record carrying a non-empty
  Pattern, :func:`prep_tracker.domain.dashboard.pattern_coverage` reports empty
  ``counts``/``confidences`` and a ``None`` weak Pattern, so the presentation
  layer can render the "no pattern coverage yet" indication. This holds both for
  an empty record list and for a list whose records all have an empty Pattern
  (empty Patterns are excluded everywhere, Req 8.6).
- **Difficulty mix (Req 9.4)** -- with no records,
  :func:`prep_tracker.domain.dashboard.difficulty_mix` still reports all three
  difficulty counts as 0 but returns ``percentages = None`` (no percentage is
  displayed) rather than dividing by zero.
- **Readiness (Req 11.9)** -- with no records,
  :func:`prep_tracker.domain.dashboard.readiness` returns a score of 0 and an
  empty-state callout (``focus_kind == "none"``, ``focus_pattern is None``) in
  place of the "focus here next" recommendation.

Each empty-state case is paired with a small positive-contrast case (one usable
record) so the empty-state assertions are meaningful: they confirm the result
genuinely changes shape when records are present, rather than always looking
"empty".

Requirements covered:
- 8.7: empty pattern-coverage indication when no non-empty Pattern exists.
- 9.4: no-record difficulty mix displays no percentage (counts all 0).
- 11.9: no-record readiness is 0 with an empty-state callout.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from prep_tracker.domain.dashboard import (
    difficulty_mix,
    pattern_coverage,
    readiness,
)
from prep_tracker.domain.models import (
    Difficulty,
    ProblemRecord,
    RecallRating,
    Status,
)

# A fixed "today" for the readiness/volume window. 2024-01-01 is a Monday, so it
# anchors its own weekly-volume bucket cleanly; the empty-state tests do not
# depend on the exact value.
_TODAY = date(2024, 1, 1)


def make_record(
    *,
    pattern: str = "",
    difficulty: Difficulty = Difficulty.Easy,
    most_recent_rating: RecallRating = RecallRating.Good,
    status: Status = Status.Solved,
    created_date: date = date(2024, 1, 1),
) -> ProblemRecord:
    """Build a valid, already-stored ``ProblemRecord`` for these unit tests.

    Defaults describe a single solved Easy problem rated Good; each test
    overrides only the axis it exercises (``pattern`` to drive coverage,
    ``difficulty`` to drive the mix, ``most_recent_rating``/``status`` together
    to vary the rating). All other fields are fixed to valid values so the
    record satisfies every stored-record invariant.
    """
    return ProblemRecord(
        id=None,
        title="X",
        url="",
        difficulty=difficulty,
        pattern=pattern,
        company="",
        notes="",
        time_taken_minutes=None,
        status=status,
        most_recent_rating=most_recent_rating,
        ease_factor=Decimal("2.50"),
        interval_days=7,
        repetition_count=1,
        next_review_date=date(2024, 1, 8),
        created_date=created_date,
        last_reviewed_at=None,
    )


class TestPatternCoverageEmptyState:
    """Empty pattern-coverage indication (Req 8.7)."""

    def test_empty_record_list_has_no_coverage(self) -> None:
        # Req 8.7: with no records at all, coverage is empty and there is no
        # weak Pattern to surface.
        result = pattern_coverage([])

        assert result.counts == {}
        assert result.confidences == {}
        assert result.weak_pattern is None

    @pytest.mark.parametrize("count", [1, 2, 3])
    def test_records_with_only_empty_patterns_have_no_coverage(
        self, count: int
    ) -> None:
        # Req 8.6 + 8.7: empty Patterns are excluded everywhere, so even when
        # records exist the coverage is empty when none of them name a Pattern.
        records = [make_record(pattern="") for _ in range(count)]

        result = pattern_coverage(records)

        assert result.counts == {}
        assert result.confidences == {}
        assert result.weak_pattern is None

    def test_positive_contrast_single_named_pattern(self) -> None:
        # Contrast: one record with a non-empty Pattern DOES produce coverage,
        # so the empty-state checks above are meaningful. A single Good rating
        # maps to confidence 67 (Req 8.2), and the only Pattern is the weak one.
        result = pattern_coverage(
            [make_record(pattern="DP", most_recent_rating=RecallRating.Good)]
        )

        assert result.counts == {"DP": 1}
        assert result.confidences == {"DP": 67}
        assert result.weak_pattern == "DP"


class TestDifficultyMixEmptyState:
    """No-record difficulty mix displays no percentage (Req 9.4)."""

    def test_no_records_has_zero_counts_and_no_percentages(self) -> None:
        # Req 9.4: with no records, all three counts are present and 0, and
        # percentages is None specifically (no percentage is displayed) rather
        # than an empty dict or a divide-by-zero.
        result = difficulty_mix([])

        assert result.percentages is None
        assert result.counts == {
            Difficulty.Easy: 0,
            Difficulty.Medium: 0,
            Difficulty.Hard: 0,
        }

    def test_positive_contrast_single_easy_record(self) -> None:
        # Contrast: one Easy record yields real percentages that sum to exactly
        # 100, confirming the None above is the no-record case and not the norm.
        result = difficulty_mix([make_record(difficulty=Difficulty.Easy)])

        assert result.counts == {
            Difficulty.Easy: 1,
            Difficulty.Medium: 0,
            Difficulty.Hard: 0,
        }
        assert result.percentages == {
            Difficulty.Easy: 100,
            Difficulty.Medium: 0,
            Difficulty.Hard: 0,
        }
        assert sum(result.percentages.values()) == 100


class TestReadinessEmptyState:
    """No-record readiness is 0 with an empty-state callout (Req 11.9)."""

    def test_no_records_scores_zero_with_empty_callout(self) -> None:
        # Req 11.9: with no records the score is 0 and the "focus here next"
        # callout is replaced by an empty-state indication.
        result = readiness([], _TODAY)

        assert result.score == 0
        assert result.focus_kind == "none"
        assert result.focus_pattern is None

    def test_no_records_components_are_zero(self) -> None:
        # The three components underlying the score are each 0 in the empty
        # state (nothing to average, no challenging records, no recent volume).
        result = readiness([], _TODAY)

        assert result.coverage == Decimal(0)
        assert result.difficulty == Decimal(0)
        assert result.volume == Decimal(0)

    def test_positive_contrast_single_record_scores_and_has_focus(self) -> None:
        # Contrast: a single record yields a bounded score and a real focus
        # callout (never the "none" empty state), so the empty-state assertions
        # above are meaningful rather than vacuous.
        result = readiness(
            [
                make_record(
                    pattern="DP",
                    difficulty=Difficulty.Easy,
                    most_recent_rating=RecallRating.Good,
                    created_date=_TODAY,
                )
            ],
            _TODAY,
        )

        assert 0 <= result.score <= 100
        assert result.focus_kind != "none"
        assert result.focus_kind in {"coverage", "difficulty", "volume"}
