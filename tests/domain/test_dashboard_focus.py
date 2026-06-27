"""Property test for the "focus here next" recommendation (Property 23).

Property 23 - *"Focus here next" names the smallest weighted contribution with
the specified tie-break*:

    For any set of records containing at least one record, the "focus here next"
    subject corresponds to the component with the smallest weighted contribution
    (its weight times its 0-to-100 value), resolving ties in the order coverage,
    then difficulty, then volume; when coverage is selected and at least one
    Pattern has a record, the weak Pattern is named instead. With no records at
    all there is no callout (``focus_kind == "none"`` and no Pattern).

**Validates: Requirements 11.6, 11.7, 11.8.** (The Req 11.9 empty-state branch
is asserted here too as the precondition that makes the non-empty property
well-defined; it is owned as a property by the readiness-score test and as an
example by the empty-state unit tests.)

The oracle for the *selection* is computed **independently** of the engine's
internal helper, but it is deliberately fed the component values *from the
result* (``result.coverage``, ``result.difficulty``, ``result.volume``). Those
are the unrounded ``Decimal`` components the engine computed; Property 22
already pins that they are correct, so this test isolates the **selection**
logic given those components -- exactly the "smallest weighted contribution,
ties coverage > difficulty > volume" rule (Req 11.6, 11.7). The oracle applies
the three weights (0.5, 0.3, 0.2) itself and picks the minimum by
``(contribution, priority_index)`` so an exact tie is resolved by the priority
order independently of any iteration order.

The weak-Pattern substitution (Req 11.8) is checked against the shared
``weak_pattern`` definition (which also backs ``pattern_coverage().weak_pattern``
and the Review_Queue hint): when coverage is the chosen focus and a weak Pattern
exists, ``focus_pattern`` is that Pattern; in every other case it is ``None``.

The shared :func:`tests.strategies.problem_records` strategy draws Patterns and
difficulties from small fixed pools and seeds week-boundary ``created_date``
values, so lists naturally produce a spread of coverage/difficulty/volume
balances -- including ties between contributions and cases where coverage is the
weakest component with a weak Pattern present -- and :func:`tests.strategies.dates`
seeds Monday/Sunday values for ``today`` that drive the trailing-4-week volume
window.

Implemented in Task 4.11 of the implementation plan.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from hypothesis import given, settings, strategies as st

from prep_tracker.domain.dashboard import pattern_coverage, readiness, weak_pattern
from prep_tracker.domain.models import ProblemRecord
from tests.strategies import dates, problem_records

# Independent copies of the Req 11.6 component weights. Declared here rather than
# imported from the implementation so the oracle genuinely re-derives the
# weighted contributions instead of reusing the values under test.
_COVERAGE_WEIGHT = Decimal("0.5")
_DIFFICULTY_WEIGHT = Decimal("0.3")
_VOLUME_WEIGHT = Decimal("0.2")


@settings(max_examples=200)
@given(records=st.lists(problem_records(), max_size=30), today=dates())
def test_focus_here_next_is_smallest_weighted_contribution_with_tiebreak(
    records: list[ProblemRecord],
    today: date,
) -> None:
    # Feature: interview-prep-tracker, Property 23: "Focus here next" names the smallest weighted contribution with the specified tie-break
    """Validates: Requirements 11.6, 11.7, 11.8.

    The focus names the component with the smallest weighted contribution
    (weight * value); ties are broken coverage, then difficulty, then volume; and
    when coverage is chosen and a weak Pattern exists, that Pattern is named.
    """
    result = readiness(records, today)

    # --- EMPTY STATE (Req 11.9) ----------------------------------------
    # With no records there is no "focus here next" callout: focus_kind is the
    # sentinel "none" and no Pattern is named. This makes the non-empty property
    # below well-defined.
    if not records:
        assert result.focus_kind == "none"
        assert result.focus_pattern is None
        return

    # --- SELECTION (Req 11.6, 11.7) ------------------------------------
    # Independent oracle, fed the engine's own (unrounded) component values --
    # Property 22 already validates those are correct, so here we test only the
    # selection given them. Re-derive each weighted contribution from scratch.
    cov_c = _COVERAGE_WEIGHT * result.coverage
    dif_c = _DIFFICULTY_WEIGHT * result.difficulty
    vol_c = _VOLUME_WEIGHT * result.volume

    # The smallest contribution wins; an exact tie is resolved by the priority
    # index (coverage 0 < difficulty 1 < volume 2), Req 11.7.
    contributions = [
        ("coverage", cov_c, 0),
        ("difficulty", dif_c, 1),
        ("volume", vol_c, 2),
    ]
    expected_kind = min(contributions, key=lambda item: (item[1], item[2]))[0]

    # For a non-empty record set the focus is always one of the three real
    # components (never the "none" sentinel).
    assert result.focus_kind in {"coverage", "difficulty", "volume"}
    assert result.focus_kind == expected_kind

    # The chosen contribution really is the minimum: it is <= each of the other
    # two weighted contributions.
    chosen = {"coverage": cov_c, "difficulty": dif_c, "volume": vol_c}[result.focus_kind]
    assert chosen <= cov_c
    assert chosen <= dif_c
    assert chosen <= vol_c

    # --- WEAK-PATTERN SUBSTITUTION (Req 11.8) --------------------------
    # The shared weak-Pattern definition; it also backs pattern_coverage().
    wp = weak_pattern(records)
    assert wp == pattern_coverage(records).weak_pattern  # the two never diverge

    if result.focus_kind == "coverage" and wp is not None:
        # Coverage is the weakest component and a Pattern exists: the callout
        # names that weak Pattern instead of the coverage component (Req 11.8).
        assert result.focus_pattern == wp
    else:
        # focus_pattern is set only when coverage is chosen AND a weak Pattern
        # exists; in every other case it is None.
        assert result.focus_pattern is None
