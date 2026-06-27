"""Property test for the due-today queue's membership and count (Property 12).

This module isolates **Property 12** from the design's correctness properties so
a failure here points squarely at the
:class:`~prep_tracker.services.review_queue.ReviewQueue.due_today` membership and
count logic rather than at the queue's ordering (Property 13), its weak-pattern
hint (Property 14), the persistence round-trip, or any domain computation (each
of which has its own test module).

Property 12 - *The due set is exactly the records due on or before today, and
the count matches*
    For any set of stored ``ProblemRecord`` and any current date ``today``,
    ``due_today`` returns **exactly** the records whose ``next_review_date`` is
    on or before ``today``:

    * **soundness** - every record in ``view.due`` has ``next_review_date
      <= today`` (Req 4.1), so none dated after today leaks in (Req 4.2);
    * **completeness + exclusion** - the set of returned record ids equals the
      set of stored record ids that are due, which captures both the Req 4.1
      inclusion of every due record and the Req 4.2 exclusion of every
      future-dated one in a single equality;
    * **count** - ``view.count`` equals both ``len(view.due)`` and the number
      of due records (Req 4.4), and ``view.is_empty`` is exactly
      ``view.count == 0`` (the empty-queue indication, Req 4.5).

**Validates: Requirements 4.1, 4.2, 4.4** - the "display every record due on or
before today" rule, the "exclude every record dated after today" rule, and the
"display the total count of due problems" rule, consolidated into one
universally-quantified property.

Test design notes:
    * The property is checked against the **service layer with a real, fresh
      temporary** :class:`~prep_tracker.persistence.store.DataStore` per example
      (no mocks), so it exercises the genuine ``load_all`` -> filter -> count
      path that the CLI uses.
    * A *fresh* SQLite database is created **inside the test body** for every
      example (``tempfile.TemporaryDirectory``) rather than via a pytest
      fixture, which isolates examples and avoids the
      ``HealthCheck.function_scoped_fixture`` warning. The per-example deadline
      is disabled (``deadline=None``) because the work is real disk I/O whose
      timing this property does not assert.
    * The expected result is computed by an **independent oracle** that restates
      Requirement 4.1/4.2 directly (``next_review_date <= today``), evaluated
      over the records **as loaded from the store** so the comparison is by
      store-assigned id. ``DataStore.insert`` assigns a fresh unique id to every
      record (it ignores the record's own ``id``), so comparing id *sets* is an
      exact membership check even when two generated records are otherwise
      identical.
    * ``today`` and every record's ``next_review_date`` are drawn from the same
      :func:`~tests.strategies.dates` window, so examples routinely include
      records dated before, exactly on, and after ``today`` -- in particular the
      boundary case ``next_review_date == today``, which must be **included**
      because the cutoff is "on or before" (``<=``). An explicit assertion below
      pins that boundary so a regression to a strict ``<`` cutoff is caught.

Implemented in Task 9.2 of the implementation plan.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

from prep_tracker.domain.models import ProblemRecord
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.review_queue import ReviewQueue
from tests.strategies import dates, problem_records


@settings(
    max_examples=200,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
@given(records=st.lists(problem_records(), max_size=30), today=dates())
def test_due_set_is_exactly_due_records_and_count_matches(
    records: list[ProblemRecord], today: object
) -> None:
    # Feature: interview-prep-tracker, Property 12: The due set is exactly the records due on or before today, and the count matches
    """Validates: Requirements 4.1, 4.2, 4.4."""
    # A fresh database per example keeps examples isolated and avoids the
    # function-scoped-fixture health check (see the module docstring).
    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "due_set.db")
        for record in records:
            store.insert(record)
        # Load the canonical stored set once for the oracle (store-assigned,
        # unique ids), then exercise the service.
        loaded = store.load_all()
        view = ReviewQueue(store).due_today(today)

    # Independent oracle over the records AS STORED: a record is due iff its
    # next_review_date is on or before today (Req 4.1 inclusion / Req 4.2
    # exclusion). ids are store-assigned and unique, so set comparison is exact.
    expected_due_ids = {r.id for r in loaded if r.next_review_date <= today}

    # SOUNDNESS (Req 4.1, 4.2): every record the queue returns is genuinely due
    # on or before today -- nothing dated after today leaks in.
    assert all(r.next_review_date <= today for r in view.due)

    # COMPLETENESS + EXCLUSION (Req 4.1, 4.2): the returned ids are exactly the
    # due ids -- every due record is present and every future-dated one absent.
    assert {r.id for r in view.due} == expected_due_ids

    # COUNT (Req 4.4): the displayed count equals the number of due records, and
    # is consistent with the returned list length.
    assert view.count == len(view.due) == len(expected_due_ids)

    # Empty-queue indication is exactly "nothing is due" (Req 4.5 consistency).
    assert view.is_empty == (view.count == 0)

    # BOUNDARY (Req 4.1, "on or before"): a record whose next_review_date is
    # EXACTLY today must be included -- the cutoff is <=, not <. Pin it directly
    # so a regression to a strict cutoff is caught even on examples where no
    # record happens to be future-dated.
    due_ids = {r.id for r in view.due}
    for r in loaded:
        if r.next_review_date == today:
            assert r.id in due_ids
