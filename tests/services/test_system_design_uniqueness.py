"""Property test for system-design topic name uniqueness (Optional Property 12.6).

This module isolates the *uniqueness* guarantee of
:meth:`~prep_tracker.services.system_design.SystemDesignTopicService.add`
(Requirement 12.6) so a failure here points squarely at duplicate-name handling
rather than at confidence-range validation (Req 12.7, covered by Task 15.4) or
the persistence round-trip (covered for problems by
``tests/persistence/test_store_roundtrip.py``).

Optional Property (12.6) - *no two stored topics share a case-insensitive,
trimmed name*
    For any sequence of ``add(name)`` calls with arbitrary names - including
    names that differ only by case and/or surrounding whitespace, and including
    empty/whitespace-only names - the set of *successfully stored* topics never
    contains two whose ``name.strip().casefold()`` are equal. Concretely, for the
    stored topics ``S``::

        len({t.name.strip().casefold() for t in S}) == len(S)

    Moreover each ``add`` that *would* duplicate an already-stored topic is
    rejected with a ``"name"`` / ``"duplicate"`` validation error and stores
    nothing, and each ``add`` of a missing/whitespace-only name is rejected with
    a ``"name"`` / ``"missing"`` error and stores nothing.

**Validates: Requirements 12.6** - adding a topic whose name matches an existing
topic's name, ignoring case and leading/trailing whitespace, is rejected with a
validation error identifying the duplicate name (and, as a guard, the missing-name
rejection of Req 12.5 that the same generated sequence exercises).

How the property is exercised
    * The candidate-name strategy makes collisions *likely* on purpose: most
      names are drawn from a small pool of system-design topics, then wrapped in
      random leading/trailing whitespace and re-cased (UPPER / lower / Title /
      unchanged). Many candidates are therefore duplicates-modulo-strip-casefold
      of an earlier candidate, so the duplicate branch is taken often rather than
      by luck. Genuinely-empty / whitespace-only names and arbitrary short text
      are mixed in so the missing-name branch and unique-name branch are exercised
      too.
    * The check is *incremental and exact* (the strongest form): walking the
      generated sequence, the test predicts each ``add``'s outcome from a running
      set of already-stored keys - missing -> ``"missing"`` error, key already
      present -> ``"duplicate"`` error, otherwise accepted - and asserts the actual
      ``Result`` matches at every step. This pins not just the final invariant but
      *which* adds are accepted and *why* each rejection happens.
    * Finally the persisted set is reloaded from a real temporary
      :class:`~prep_tracker.persistence.store.DataStore` and asserted to contain
      exactly the predicted keys, with the uniqueness invariant holding and every
      stored name trimmed and initialized to confidence 0.

Test harness note (why no pytest fixture):
    Hypothesis runs the test body once per generated example. A single shared,
    function-scoped temp database would be reused across every example and
    Hypothesis would raise ``HealthCheck.function_scoped_fixture``. Instead a
    *fresh* SQLite database is created **inside the test body** for every example
    via :class:`tempfile.TemporaryDirectory`, isolating examples. ``deadline=None``
    disables the per-example deadline because the work is real disk I/O (create
    file + schema, a string of inserts and reads) whose timing this property does
    not assert.

Deterministic companions pin the exact behaviour the property describes
statistically: :func:`test_case_and_whitespace_variants_are_rejected_as_duplicates`
and :func:`test_distinct_names_are_all_stored`.

Implemented in Task 15.3 of the implementation plan.
_Requirements: 12.6_
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import given, settings, strategies as st

from prep_tracker.domain.validation import CODE_MISSING, ValidationError
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.system_design import (
    CODE_DUPLICATE,
    SystemDesignTopicService,
)

# ---------------------------------------------------------------------------
# Candidate-name strategy: collisions are made LIKELY on purpose.
# ---------------------------------------------------------------------------

# A small pool so that, across a list of candidates, the same topic recurs and
# duplicates (modulo strip + casefold) are frequent rather than rare.
_BASE_NAMES = ["Caching", "Sharding", "Load Balancing", "CAP", "Queues"]

# Re-casers applied to a pool name: all four leave the name equal under casefold,
# so an UPPER/lower/Title/unchanged variant of a pool name collides with any
# other variant of the same name.
_CASERS = [str.upper, str.lower, str.title, lambda s: s]

# A pool name wrapped in random leading/trailing whitespace and re-cased, e.g.
# "  CACHING\t", "caching", " Load Balancing". Stripping + casefolding any of
# these yields the same key as the bare pool name, so they are duplicates of one
# another.
_perturbed_names = st.sampled_from(_BASE_NAMES).flatmap(
    lambda name: st.builds(
        lambda lead, trail, caser: f"{lead}{caser(name)}{trail}",
        st.text(" \t", max_size=3),
        st.text(" \t", max_size=3),
        st.sampled_from(_CASERS),
    )
)

# The full candidate list mixes perturbed pool names (frequent duplicates),
# explicitly empty / whitespace-only names (missing-name rejections), and short
# arbitrary text (unique names and the occasional incidental collision).
_candidate_names = st.lists(
    st.one_of(
        _perturbed_names,
        st.just(""),
        st.just("  "),
        st.text(max_size=10),
    ),
    max_size=20,
)


def _assert_name_error(error: object, expected_code: str) -> None:
    """Assert ``error`` is the ``add`` error channel naming the ``"name"`` field.

    ``add`` returns ``Result.err([ValidationError(...)])``; this checks the payload
    is a non-empty list of :class:`ValidationError`, every error blames the
    ``"name"`` field, and the expected ``code`` ("missing" or "duplicate") is
    present.
    """
    assert isinstance(error, list) and error, "rejection carries a non-empty error list"
    assert all(isinstance(e, ValidationError) for e in error)
    assert all(e.field == "name" for e in error), "the offending field must be 'name'"
    assert any(e.code == expected_code for e in error), (
        f"expected a {expected_code!r} code; got {[e.code for e in error]}"
    )


# ---------------------------------------------------------------------------
# Optional Property (12.6)
# ---------------------------------------------------------------------------


# Feature: interview-prep-tracker, Optional Property (12.6): no two stored topics share a case-insensitive, trimmed name
@settings(max_examples=200, deadline=None)
@given(names=_candidate_names)
def test_stored_topics_have_unique_case_insensitive_trimmed_names(
    names: list[str],
) -> None:
    """Validates: Requirements 12.6.

    For an arbitrary sequence of ``add`` calls (with many case/whitespace
    duplicates and some empty names mixed in), every add's outcome matches the
    rule "missing -> reject(missing); already-stored key -> reject(duplicate);
    otherwise accept", and the topics actually persisted are exactly the accepted
    ones - no two of which share a trimmed, case-folded name.
    """
    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "topics_uniqueness.db")
        service = SystemDesignTopicService(store)

        # The running oracle: the set of trimmed-casefold keys that *should* be
        # stored so far. It changes only when an add is (correctly) accepted.
        expected_keys: set[str] = set()

        for name in names:
            result = service.add(name)
            trimmed = name.strip()

            if not trimmed:
                # Missing/whitespace-only name (Req 12.5) -> rejected, nothing stored.
                assert result.is_err, f"empty/whitespace name {name!r} must be rejected"
                _assert_name_error(result.error, CODE_MISSING)
            elif trimmed.casefold() in expected_keys:
                # Duplicate ignoring case + surrounding whitespace (Req 12.6) ->
                # rejected, nothing stored.
                assert result.is_err, f"duplicate name {name!r} must be rejected"
                _assert_name_error(result.error, CODE_DUPLICATE)
            else:
                # A genuinely new name -> accepted and stored with the trimmed
                # name and the initial confidence of 0 (Req 12.1).
                assert result.is_ok, f"new name {name!r} must be accepted"
                topic = result.value
                assert topic is not None
                assert topic.name == trimmed, "the stored name is the trimmed input"
                assert topic.confidence == 0, "a new topic starts at confidence 0"
                expected_keys.add(trimmed.casefold())

        # Reload exactly what was persisted from the real store.
        stored = service.list()

    # CORE UNIQUENESS INVARIANT (Req 12.6): no two stored topics share a
    # case-insensitive, trimmed name.
    keys = [topic.name.strip().casefold() for topic in stored]
    assert len(keys) == len(set(keys)), "stored topics must have unique trimmed keys"

    # The persisted set is exactly the adds the oracle accepted - nothing extra
    # was written and nothing accepted was dropped.
    assert set(keys) == expected_keys
    assert len(stored) == len(expected_keys)

    # Every stored name is trimmed and every confidence is the initial 0.
    for topic in stored:
        assert topic.name == topic.name.strip(), "stored names are trimmed"
        assert topic.confidence == 0


# ---------------------------------------------------------------------------
# Deterministic companions
# ---------------------------------------------------------------------------


def test_case_and_whitespace_variants_are_rejected_as_duplicates() -> None:
    """Case- and whitespace-only variants of a stored name are duplicates (Req 12.6).

    The first ``add`` is accepted; every later variant that differs only by case
    and/or surrounding whitespace is rejected with a ``"name"`` / ``"duplicate"``
    error, and only the first topic remains stored.
    """
    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "topics_dup.db")
        service = SystemDesignTopicService(store)

        assert service.add("Caching").is_ok

        for variant in ["caching", "  Caching", "CACHING ", "\tcaching\t", "CaChInG"]:
            duplicate = service.add(variant)
            assert duplicate.is_err, f"{variant!r} must be rejected as a duplicate"
            _assert_name_error(duplicate.error, CODE_DUPLICATE)

        stored = service.list()

    assert len(stored) == 1
    assert stored[0].name == "Caching"


def test_distinct_names_are_all_stored() -> None:
    """Distinct names are all accepted and persisted (positive control, Req 12.1).

    Proves the duplicate gate is not over-rejecting: five genuinely different
    names all persist, so "rejected as duplicate" is a real difference from
    "accepted" rather than an artifact of a store that never writes.
    """
    names = ["Caching", "Sharding", "Load Balancing", "CAP", "Queues"]
    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "topics_distinct.db")
        service = SystemDesignTopicService(store)

        for name in names:
            assert service.add(name).is_ok, f"{name!r} must be accepted"

        stored = service.list()

    assert len(stored) == len(names)
    assert {topic.name.strip().casefold() for topic in stored} == {
        name.casefold() for name in names
    }
