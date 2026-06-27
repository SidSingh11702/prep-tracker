"""Unit tests for the half-up rounding helpers.

Pins the worked examples and boundary cases for
:func:`prep_tracker.domain.rounding.round_half_up` and
:func:`prep_tracker.domain.rounding.quantize_ease`.

The whole point of these helpers is that they use ``ROUND_HALF_UP`` rather than
Python's built-in banker's (half-to-even) rounding, so the exact-half cases are
the most important thing to lock down here (e.g. ``2.5 -> 3``, not ``2``).

Requirements covered:
- 3.7: Hard non-first review interval = previous * 1.2, half-up rounded.
- 3.8: Good non-first review interval = previous * Ease_Factor, half-up rounded.
- 3.9: Easy non-first review interval = previous * Ease_Factor * 1.3, half-up
  rounded.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from prep_tracker.domain.rounding import quantize_ease, round_half_up


class TestRoundHalfUpExactHalves:
    """Exact ``.5`` values must round UP, never to-even (banker's rounding)."""

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (Decimal("0.5"), 1),
            (Decimal("1.5"), 2),
            # CRITICAL: banker's rounding would give 2 here; half-up gives 3.
            (Decimal("2.5"), 3),
            (Decimal("3.5"), 4),
            (Decimal("17.5"), 18),
            (Decimal("100.5"), 101),
        ],
    )
    def test_positive_exact_halves_round_up(self, value: Decimal, expected: int) -> None:
        assert round_half_up(value) == expected

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            # ROUND_HALF_UP on Decimal rounds away from zero for exact halves.
            (Decimal("-0.5"), -1),
            (Decimal("-1.5"), -2),
            (Decimal("-2.5"), -3),
        ],
    )
    def test_negative_exact_halves_round_away_from_zero(
        self, value: Decimal, expected: int
    ) -> None:
        # Intervals/percentages are always non-negative in this app, but this
        # pins the helper's actual ROUND_HALF_UP behavior for negatives.
        assert round_half_up(value) == expected


class TestRoundHalfUpBelowAndAboveHalf:
    """Values not on an exact half round to the nearer integer."""

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (Decimal("2.4"), 2),
            (Decimal("2.6"), 3),
            (Decimal("0.4"), 0),
            (Decimal("0.49"), 0),
            (Decimal("0.51"), 1),
            (Decimal("0.499999"), 0),
            (Decimal("0.500001"), 1),
        ],
    )
    def test_rounds_to_nearest(self, value: Decimal, expected: int) -> None:
        assert round_half_up(value) == expected


class TestRoundHalfUpWholeValues:
    """Integers and whole Decimals are returned unchanged (as ints)."""

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (7, 7),
            (0, 0),
            (1, 1),
            (Decimal("10"), 10),
            (Decimal("0"), 0),
            (Decimal("1"), 1),
        ],
    )
    def test_whole_values_unchanged(self, value: Decimal | int, expected: int) -> None:
        assert round_half_up(value) == expected


class TestRoundHalfUpReturnType:
    """The helper always returns a plain ``int``."""

    @pytest.mark.parametrize(
        "value",
        [Decimal("0.5"), Decimal("2.5"), Decimal("17.5"), 7, 0, Decimal("10")],
    )
    def test_returns_int(self, value: Decimal | int) -> None:
        result = round_half_up(value)
        assert isinstance(result, int)
        # bool is a subclass of int; make sure we never leak one through.
        assert not isinstance(result, bool)


class TestRoundHalfUpIntervalGrowth:
    """Realistic interval-growth values from the SRS scheduling rules.

    These mirror the multiplications the SRS_Engine performs for non-first
    successful reviews (Requirements 3.7-3.9).
    """

    def test_good_review_of_interval_7_at_ease_2_5(self) -> None:
        # Req 3.8: previous interval 7 * ease 2.5 = 17.5 -> half-up 18.
        assert round_half_up(Decimal("7") * Decimal("2.5")) == 18
        assert round_half_up(Decimal("17.5")) == 18

    def test_hard_review_growth_by_1_2(self) -> None:
        # Req 3.7: previous interval 7 * 1.2 = 8.4 -> 8.
        assert round_half_up(Decimal("7") * Decimal("1.2")) == 8
        assert round_half_up(Decimal("8.4")) == 8

    def test_easy_review_growth_by_ease_and_1_3(self) -> None:
        # Req 3.9: previous interval 7 * 2.5 * 1.3 = 22.75 -> 23.
        assert round_half_up(Decimal("7") * Decimal("2.5") * Decimal("1.3")) == 23
        assert round_half_up(Decimal("22.75")) == 23

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (Decimal("17.5"), 18),  # 7 * 2.5
            (Decimal("8.4"), 8),  # 7 * 1.2
            (Decimal("22.75"), 23),  # 7 * 2.5 * 1.3
            (Decimal("3.6"), 4),  # 3 * 1.2
            (Decimal("1.2"), 1),  # 1 * 1.2 (interval floor handled elsewhere)
        ],
    )
    def test_interval_growth_examples(self, value: Decimal, expected: int) -> None:
        assert round_half_up(value) == expected


class TestQuantizeEaseAtMultiplesOfFiveHundredths:
    """Ease factors land on multiples of 0.05; quantizing keeps 2 dp exactly."""

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (Decimal("2.5"), Decimal("2.50")),
            (Decimal("1.3"), Decimal("1.30")),
            (Decimal("2.65"), Decimal("2.65")),
            (Decimal("2.35"), Decimal("2.35")),
            (Decimal("2.30"), Decimal("2.30")),
            (Decimal("3.0"), Decimal("3.00")),
        ],
    )
    def test_quantizes_to_two_places(self, value: Decimal, expected: Decimal) -> None:
        result = quantize_ease(value)
        assert result == expected
        # Result must carry an explicit 2-dp format (exponent -2), e.g. 2.50.
        assert result.as_tuple().exponent == -2

    def test_numeric_equality_independent_of_format(self) -> None:
        # Decimal compares numerically: 2.50 == 2.5 is True.
        assert quantize_ease(Decimal("2.5")) == Decimal("2.5")
        # But the quantized result is specifically the 2-dp form.
        assert str(quantize_ease(Decimal("2.5"))) == "2.50"


class TestQuantizeEaseHalfUpAtThirdDecimal:
    """A digit at the 3rd decimal place rounds half-up at the 2nd place."""

    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            # Exact halves at the 3rd place round up (string inputs avoid
            # binary-float error that a float literal would introduce).
            (Decimal("1.305"), Decimal("1.31")),
            (Decimal("2.675"), Decimal("2.68")),
            (Decimal("1.234"), Decimal("1.23")),
            (Decimal("1.236"), Decimal("1.24")),
            (Decimal("2.6749"), Decimal("2.67")),
            (Decimal("2.6751"), Decimal("2.68")),
        ],
    )
    def test_rounds_half_up_to_two_places(
        self, value: Decimal, expected: Decimal
    ) -> None:
        result = quantize_ease(value)
        assert result == expected
        assert result.as_tuple().exponent == -2
