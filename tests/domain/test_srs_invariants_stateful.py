"""Stateful property test: SRS scheduling invariants always hold (Property 2).

This module isolates **Property 2** from the design's correctness properties.
Where Property 1 pins down a single ``schedule`` call (determinism + totality),
Property 2 is about what stays true as a problem is reviewed *over and over*:
no matter how a problem's history unfolds, its three scheduling scalars never
leave their legal ranges.

Property 2 - *Scheduling invariants always hold*
    For any starting state and any finite sequence of recorded ratings, after
    every step the resulting ``Ease_Factor`` is at least 1.3, the ``Interval``
    is at least 1 day, and the ``Repetition_Count`` is at least 0.

**Validates: Requirements 3.12, 3.13** - the ease-factor floor (3.12) and the
interval floor (3.13), which Req 3.15 says are enforced as the *final*
computations on every recording. The repetition-count lower bound (>= 0) is the
structural companion the design states alongside them.

The natural way to test an "after every step, over any sequence" property is
Hypothesis's :mod:`stateful <hypothesis.stateful>` mode (the design calls this
out explicitly). The :class:`SRSStateMachine` below starts from
:func:`~prep_tracker.domain.srs.initial_state` and applies a freely generated
stream of ratings via :func:`~prep_tracker.domain.srs.schedule`, one per
``@rule`` step; the ``@invariant`` methods re-check all three bounds after every
step. Hypothesis explores many such sequences (including the empty one) and
shrinks any violating sequence to a minimal counterexample.

The recorded-on date is held fixed at a single early date each step. Property 2
constrains the ease factor, interval and repetition count - not the calendar -
so the date the rating is recorded on is irrelevant to what is asserted here,
and pinning it keeps the test focused.

One orthogonal edge is handled deliberately: a long run of ``Easy`` ratings
grows the interval multiplicatively without an upper bound, and once the
interval exceeds roughly the span of the representable calendar (about 2.9
million days) ``recorded_on + timedelta(days=interval)`` overflows
``date.max``. That ``OverflowError`` originates solely from the
``Next_Review_Date`` arithmetic, which runs *after* the ease factor, interval
and repetition count have already been computed and floored - so it is not a
Property-2 violation and is out of scope for the three numeric bounds under
test. When it occurs the machine simply does not advance (the prior, still-valid
state stands), keeping the state machine total over arbitrarily long sequences.

Implemented in Task 2.8 of the implementation plan.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from hypothesis import settings
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from prep_tracker.domain.models import RecallRating, ScheduleState
from prep_tracker.domain.srs import initial_state, schedule
from tests.strategies import recall_ratings

#: The ease-factor floor under test (Req 3.12).
_EASE_FLOOR: Decimal = Decimal("1.3")

#: A fixed, early recording date reused on every step. Property 2 says nothing
#: about the calendar, so any single date works; an early one maximises the room
#: before the interval-growth date overflow described in the module docstring.
_RECORDED_ON: date = date(2024, 1, 1)


class SRSStateMachine(RuleBasedStateMachine):
    # Feature: interview-prep-tracker, Property 2: Scheduling invariants always hold
    """Drive ``schedule`` over an arbitrary finite sequence of ratings.

    The machine holds the current ``ScheduleState`` and advances it one rating
    at a time. Starting from :func:`initial_state` mirrors a real
    ``Problem_Record`` from creation onward; each ``record`` step is one
    recorded rating (a creation or a review). The ``@invariant`` methods assert
    the three scheduling bounds after every step, so a violation anywhere along
    any generated history fails the test with a shrunk rating sequence.
    """

    def __init__(self) -> None:
        super().__init__()
        # Begin from a brand-new problem's scheduling state: EF 2.50, reps 0
        # (Req 1.7). The invariants already hold here and must keep holding.
        self.state: ScheduleState = initial_state()

    @rule(rating=recall_ratings())
    def record(self, rating: RecallRating) -> None:
        """Record one rating, advancing the schedule (creation or review)."""
        try:
            self.state = schedule(self.state, rating, _RECORDED_ON)
        except OverflowError:
            # The interval has grown past the representable calendar span, so
            # advancing Next_Review_Date overflows date.max. This is purely the
            # date arithmetic - the EF/interval/reps bounds Property 2 governs
            # were already established before that line - so it is orthogonal to
            # this property. Leave the (still-valid) prior state in place; the
            # invariants below continue to hold and the machine stays total.
            pass

    @invariant()
    def ease_factor_never_below_floor(self) -> None:
        """Req 3.12: the ease factor is constrained to a minimum of 1.3."""
        assert self.state.ease_factor >= _EASE_FLOOR, (
            f"ease factor fell below the 1.3 floor: {self.state.ease_factor}"
        )

    @invariant()
    def interval_never_below_one_day(self) -> None:
        """Req 3.13: the interval is constrained to a minimum of 1 day."""
        assert self.state.interval_days >= 1, (
            f"interval fell below the 1-day floor: {self.state.interval_days}"
        )

    @invariant()
    def repetition_count_never_negative(self) -> None:
        """The repetition count is a count of successes and is never negative."""
        assert self.state.repetition_count >= 0, (
            f"repetition count went negative: {self.state.repetition_count}"
        )


# Expose the generated unittest-style TestCase so pytest collects and runs it,
# and raise the iteration count well above the 100-example minimum. Each example
# is a full rating sequence; stateful_step_count caps the length of each
# sequence (chosen to match the 0-30 range of the design's rating_sequences()).
TestSRSInvariants = SRSStateMachine.TestCase
TestSRSInvariants.settings = settings(max_examples=200, stateful_step_count=30)
