"""Property test that a reviewed problem leaves today's queue (Property 15).

This module isolates **Property 15** from the design's correctness properties so
a failure here points squarely at the post-review effect of
:meth:`~prep_tracker.services.review_queue.ReviewQueue.review` on the due-today
queue, rather than at the due-set membership/count (Property 12), the queue's
ordering (Property 13), its weak-pattern hint (Property 14), the SRS scheduling
math (Properties 1-7), or the persistence round-trip (each of which has its own
test module).

Property 15 - *A reviewed problem leaves today's queue*
    For any Due_Problem, once ``review(id, rating, now)`` succeeds, the problem
    is no longer a member of the current set of Due_Problems for the **same**
    ``today``: ``due_today(now.date())`` no longer contains that id. The cause
    is structural -- a successful review reschedules the record to
    ``today + interval`` with ``interval >= 1``, so its new ``next_review_date``
    is strictly after today and it falls outside the "on or before today" cutoff.

**Validates: Requirements 5.5** - "WHEN the user submits a valid Recall_Rating
for a Due_Problem, THE Review_Queue SHALL remove the reviewed Problem_Record from
the current set of Due_Problems."

Test design notes:
    * The property is checked against the **service layer with a real, fresh
      temporary** :class:`~prep_tracker.persistence.store.DataStore` per example
      (no mocks), exercising the genuine ``review`` -> ``update`` /
      ``append_review_event`` -> ``load_all`` -> filter path the CLI uses.
    * A *fresh* SQLite database is created **inside the test body** for every
      example (``tempfile.TemporaryDirectory``) rather than via a pytest
      fixture, which isolates examples and avoids the
      ``HealthCheck.function_scoped_fixture`` warning. The per-example deadline
      is disabled (``deadline=None``) because the work is real disk I/O whose
      timing this property does not assert.
    * **Guaranteeing due-ness without filtering.** Rather than generating records
      and discarding examples where nothing is due (which would waste examples
      and risk under-running), the target record is *constructed* due: a base is
      drawn from :func:`~tests.strategies.problem_records` and its
      ``next_review_date`` is replaced with a date on or before ``today``
      (``today - due_offset`` days, including the ``due_offset == 0`` boundary
      where the date equals ``today`` exactly -- the inclusive "on or before"
      edge). Every example therefore has a genuinely due target to review, with
      no ``assume`` filtering.
    * **A clock that agrees with the cutoff.** ``now`` is built as
      ``datetime(today.year, today.month, today.day, 12, 0, 0)`` so
      ``now.date() == today``. ``review`` uses ``now.date()`` as both the due
      cutoff and the date it records the rating, so the "today" the review reasons
      about is the same ``today`` passed to ``due_today`` -- the property compares
      like with like.
    * **Extra records as a backdrop.** A list of additional records is inserted
      alongside the target so the queue is not a singleton. Because
      ``DataStore.insert`` assigns a fresh unique id to every record (it ignores
      the record's own ``id``), the target's store-assigned id is distinct from
      every other, and id-set comparisons are exact.
    * **Isolation of the effect.** Reviewing one record mutates only that record
      (its row plus a new review event); no other record's ``next_review_date``
      changes. So the due id-set after the review must equal the due id-set
      before **minus exactly the reviewed id**, and the count must drop by one.
      This pins both directions: the reviewed problem leaves *and* nothing else
      is disturbed.
    * **Why it leaves.** The reviewed record is reloaded and its new
      ``next_review_date`` asserted to be strictly after ``today`` -- the
      structural reason it is excluded from the "on or before today" set
      (Req 4.2 cutoff), making the Req 5.5 removal a consequence rather than a
      coincidence.

Implemented in Task 9.6 of the implementation plan.
"""

from __future__ import annotations

import tempfile
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

from hypothesis import given, settings, strategies as st

from prep_tracker.domain.models import ProblemRecord, RecallRating
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.review_queue import ReviewQueue
from tests.strategies import dates, problem_records, recall_ratings


@settings(max_examples=200, deadline=None)
@given(
    target=problem_records(),
    extras=st.lists(problem_records(), max_size=20),
    rating=recall_ratings(),
    today=dates(),
    due_offset=st.integers(min_value=0, max_value=365),
)
def test_reviewed_problem_leaves_todays_queue(
    target: ProblemRecord,
    extras: list[ProblemRecord],
    rating: RecallRating,
    today: date,
    due_offset: int,
) -> None:
    # Feature: interview-prep-tracker, Property 15: A reviewed problem leaves today's queue
    """Validates: Requirements 5.5.

    After ``review`` succeeds for a due record, ``due_today(today)`` no longer
    contains that record's id, the due set shrinks by exactly that id, and the
    reviewed record's new ``next_review_date`` is strictly after ``today``.
    """
    # A fresh database per example keeps examples isolated and avoids the
    # function-scoped-fixture health check (see the module docstring).
    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "review_leaves.db")

        # Backdrop: other records (due or not) so the queue is not a singleton.
        for extra in extras:
            store.insert(extra)

        # Construct a record GUARANTEED to be due on `today` (next_review_date on
        # or before today), so the review always applies -- no `assume` filtering.
        # due_offset == 0 hits the inclusive boundary (next_review_date == today).
        due_record = replace(
            target, id=None, next_review_date=today - timedelta(days=due_offset)
        )
        target_id = store.insert(due_record).id  # store-assigned, unique id

        # now.date() == today, so the review's cutoff/record date is the SAME
        # today used by due_today -- the property compares like with like.
        now = datetime(today.year, today.month, today.day, 12, 0, 0)

        queue = ReviewQueue(store)

        # Sanity: the target is genuinely a Due_Problem before the review (Req 4.1).
        view_before = queue.due_today(today)
        due_before_ids = {r.id for r in view_before.due}
        assert target_id in due_before_ids

        # A due record reviewed with a valid rating must succeed (Req 5.1).
        result = queue.review(target_id, rating, now)
        assert result.is_ok

        # The reviewed problem has left today's queue (Req 5.5).
        view_after = queue.due_today(today)
        due_after_ids = {r.id for r in view_after.due}
        assert target_id not in due_after_ids

        # Reviewing one record touches only that record, so the due set shrinks by
        # exactly the reviewed id and every other record's due-ness is unchanged.
        assert due_after_ids == due_before_ids - {target_id}
        assert view_after.count == view_before.count - 1

        # WHY it left: the new next_review_date is strictly after today
        # (interval >= 1), placing it outside the "on or before today" cutoff.
        reloaded = store.get(target_id)
        assert reloaded is not None
        assert reloaded.next_review_date > today
