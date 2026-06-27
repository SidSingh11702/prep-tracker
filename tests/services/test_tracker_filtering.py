"""Property test for list/filter (Property 16).

This module isolates **Property 16** from the design's correctness properties so
a failure here points squarely at the
:class:`~prep_tracker.services.tracker.Tracker` filtering logic rather than at
the persistence round-trip or any domain computation (which have their own
modules under ``tests/persistence`` and ``tests/domain``).

Property 16 - *Filtering is sound and complete under the AND of active filters*
    For any set of stored ``ProblemRecord`` and any combination of active and
    inactive filters, ``Tracker.list`` returns **exactly** the records that
    satisfy every *active* filter:

    * **soundness** - every returned record matches all active filters;
    * **completeness** - every stored record that matches all active filters is
      returned.

    Pattern and company are matched case-insensitively (``casefold``); Problem_
    Difficulty and Status are matched exactly; multiple active filters combine
    with AND. A ``None`` filter field is inactive, so when no field is active
    every stored record is returned.

**Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5, 6.6** - the no-filter "show
all" rule, the case-insensitive pattern/company match, the exact difficulty/
status match, and the AND-of-active-filters combination, all consolidated into
one universally-quantified property.

Test design notes:
    * The property is checked against the **service layer with a real, fresh
      temporary** :class:`~prep_tracker.persistence.store.DataStore` per example
      (no mocks), so it exercises the genuine ``load_all`` -> filter path.
    * A *fresh* SQLite database is created **inside the test body** for every
      example (``tempfile.TemporaryDirectory``) rather than via a pytest
      fixture, which isolates examples and avoids the
      ``HealthCheck.function_scoped_fixture`` warning. The per-example deadline
      is disabled because the work is real disk I/O whose timing this property
      does not assert.
    * Filters are built from :func:`hypothesis.strategies.data` so each field
      is independently inactive (``None``), drawn from the generated records'
      own values (frequently re-cased, to exercise case-insensitive matching),
      or an arbitrary value (which usually matches nothing, exercising the
      empty-result path). Drawing from the records keeps the active filters
      hitting real data instead of matching nothing almost every time.
    * The expected result is computed by an **independent oracle**
      (:func:`_matches`) that restates Requirement 6 directly, evaluated over
      the records **as loaded from the store** so the comparison is record-for-
      record equal (same ids, same field values) and order-stable (``load_all``
      orders by id).

Implemented in Task 10.2 of the implementation plan.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path

from hypothesis import HealthCheck, given, settings, strategies as st

from prep_tracker.domain.models import Difficulty, ProblemRecord, Status
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.tracker import Filters, Tracker
from tests.strategies import problem_records

# Case transforms used to perturb a filter value drawn from a record so the
# case-insensitive pattern/company match (Req 6.2, 6.4) is genuinely exercised:
# identity (still matches), plus upper/lower/swapcase (must still match).
_RECASERS: tuple[Callable[[str], str], ...] = (
    lambda s: s,
    lambda s: s.upper(),
    lambda s: s.lower(),
    lambda s: s.swapcase(),
)


def _matches(record: ProblemRecord, filters: Filters) -> bool:
    """Independent oracle: does ``record`` satisfy every *active* filter?

    Restates Requirement 6 directly rather than calling production code: pattern
    and company are compared case-insensitively via ``casefold`` (Req 6.2, 6.4),
    difficulty and status are compared exactly (Req 6.3, 6.5), and the active
    filters are combined with AND (Req 6.6). A ``None`` field is inactive and is
    skipped, so an all-``None`` ``Filters`` matches every record (Req 6.1).
    """
    if (
        filters.pattern is not None
        and record.pattern.casefold() != filters.pattern.casefold()
    ):
        return False
    if (
        filters.company is not None
        and record.company.casefold() != filters.company.casefold()
    ):
        return False
    if filters.difficulty is not None and record.difficulty != filters.difficulty:
        return False
    if filters.status is not None and record.status != filters.status:
        return False
    return True


def _draw_text_filter(data: st.DataObject, present: Sequence[str]) -> str | None:
    """Draw a pattern/company filter value.

    Inactive (``None``) about half the time; otherwise either a value drawn from
    the records' own pattern/company values -- frequently re-cased so the
    case-insensitive match is exercised -- or arbitrary text (which usually
    matches nothing, exercising the empty-result path, Req 6.7). The empty
    string is a valid *active* filter and is reachable both from a record whose
    field is ``""`` and from arbitrary text.
    """
    if not data.draw(st.booleans()):
        return None
    if present and data.draw(st.booleans()):
        value = data.draw(st.sampled_from(list(present)))
        recase = data.draw(st.sampled_from(_RECASERS))
        return recase(value)
    return data.draw(st.text(max_size=40))


def _draw_enum_filter(
    data: st.DataObject,
    all_values: Sequence[object],
    present: Sequence[object],
) -> object | None:
    """Draw a difficulty/status filter value.

    Inactive (``None``) about half the time; otherwise either a value drawn from
    the records' own values (so the active filter frequently matches real data)
    or any value from the full enum (so values absent from the records are also
    exercised, driving the empty-result path).
    """
    if not data.draw(st.booleans()):
        return None
    if present and data.draw(st.booleans()):
        return data.draw(st.sampled_from(list(present)))
    return data.draw(st.sampled_from(list(all_values)))


@settings(
    max_examples=200,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
@given(records=st.lists(problem_records(), max_size=25), data=st.data())
def test_filtering_sound_and_complete(
    records: list[ProblemRecord], data: st.DataObject
) -> None:
    # Feature: interview-prep-tracker, Property 16: Filtering is sound and complete under the AND of active filters
    """Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5, 6.6."""
    # Build a Filters whose active fields often hit real record values (and are
    # often re-cased) so matching is meaningful, while still reaching the
    # all-inactive (show-all) case and the matches-nothing case.
    filters = Filters(
        pattern=_draw_text_filter(data, [r.pattern for r in records]),
        difficulty=_draw_enum_filter(
            data, list(Difficulty), [r.difficulty for r in records]
        ),
        company=_draw_text_filter(data, [r.company for r in records]),
        status=_draw_enum_filter(data, list(Status), [r.status for r in records]),
    )

    # A fresh database per example keeps examples isolated and avoids the
    # function-scoped-fixture health check (see the module docstring).
    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "filtering.db")
        for record in records:
            store.insert(record)
        # Load the canonical stored set once for the oracle, then exercise the
        # service. Both loads order by id, so order is comparable.
        loaded = store.load_all()
        result = Tracker(store).list(filters)

    # Independent oracle over the records AS STORED (same ids/fields/order).
    expected = [record for record in loaded if _matches(record, filters)]

    # EXACT RESULT: same records, same order -> soundness + completeness at once
    # (Req 6.6 AND-combination of the active filters).
    assert result == expected

    # SOUNDNESS (Req 6.2-6.6): every returned record satisfies every active
    # filter.
    assert all(_matches(record, filters) for record in result)

    # COMPLETENESS (Req 6.2-6.6): every stored record that matches is returned.
    # Store-assigned ids are unique, so comparing id sets is exact.
    assert {record.id for record in result} == {
        record.id for record in loaded if _matches(record, filters)
    }

    # NO-FILTER case (Req 6.1): with every field inactive, the full stored set
    # is returned unchanged.
    if filters == Filters():
        assert result == loaded
