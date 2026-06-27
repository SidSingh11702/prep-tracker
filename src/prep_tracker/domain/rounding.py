"""Rounding helpers with ROUND_HALF_UP semantics.

Isolates the half-up rounding shared by interval growth, percentages, pattern
confidence and the readiness score (Python's built-in ``round`` uses banker's
rounding and would be wrong here).

Placeholder created during project scaffolding (Task 1.1). Implemented in
Task 1.3 of the implementation plan.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal


def round_half_up(value: Decimal | int) -> int:
    """Round to the nearest integer; an exact ``.5`` always rounds up.

    Used for interval growth and percentage computations. Unlike the built-in
    :func:`round` (which uses banker's / half-to-even rounding), this uses
    ``ROUND_HALF_UP`` so e.g. ``17.5 -> 18``, ``0.5 -> 1`` and ``2.5 -> 3``.

    Args:
        value: A :class:`~decimal.Decimal` or :class:`int`. Callers should pass
            ``Decimal``/``int`` rather than ``float``: constructing a ``Decimal``
            from a ``float`` carries binary-floating-point error (e.g.
            ``Decimal(2.675)`` is not ``2.675``), which would defeat the exact
            half-up guarantee.

    Returns:
        The value rounded to the nearest integer with halves rounded up.
    """
    return int(Decimal(value).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def quantize_ease(value: Decimal) -> Decimal:
    """Quantize an ease factor to 2 decimal places using ``ROUND_HALF_UP``.

    Args:
        value: A :class:`~decimal.Decimal` ease factor (callers should avoid
            passing ``float`` for the same exactness reason as
            :func:`round_half_up`).

    Returns:
        ``value`` quantized to 2 decimal places, e.g. ``Decimal("2.5") ->
        Decimal("2.50")``.
    """
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
