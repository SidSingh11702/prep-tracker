"""Property test for time-tracking import idempotence (Optional Property 18.5).

This module isolates the *idempotence* guarantee of
:meth:`~prep_tracker.services.time_import.TimeImportService.import_sessions`
(Requirement 18.5) so a failure here points squarely at re-import dedupe rather
than at entry validation (Req 18.4) or source-unavailability handling (Req 18.3),
both of which are covered by Task 21.5.

Optional Property (18.5) - *re-importing already-imported session data records
no duplicate*
    For any batch of **valid, keyed** session entries (every entry has a real
    calendar date, a whole-minute duration in 0-1440, and a non-``None``
    ``source_key``), importing the batch and then importing the *same* batch
    again any number of times leaves the recorded sessions identical to a single
    import. Concretely, after the first import the store holds exactly one row
    per *distinct* ``source_key``; every later import of the same batch persists
    nothing new (``imported == []``) and is reported entirely as duplicates, and
    the stored rows - their count, their ``source_key`` set, and their full
    values including store-assigned ``id`` - are unchanged::

        len(after_repeat) == len(after_first)
        {s.source_key for s in after_repeat} == {s.source_key for s in after_first}
        after_repeat == after_first

**Validates: Requirements 18.5** - when the user re-imports session data that has
already been imported, the recorded session data is left unchanged so that no
duplicate session is recorded.

How the property is exercised
    * The entry strategy makes ``source_key`` collisions *likely* on purpose:
      keys are drawn mostly from a small pool, so within a single batch (and
      across the repeated re-imports) the same key recurs and the dedupe path is
      taken often rather than by luck. A spread of arbitrary (but SQLite-safe)
      text keys mixes in genuinely-distinct keys so the "one stored row per
      distinct key" arithmetic is also exercised. Dates and durations are always
      drawn from their valid ranges (real ``date`` objects; ``0..1440`` inclusive,
      including the ``0`` boundary) so *every* generated entry is valid and keyed
      - the precondition of the idempotence property.
    * The batch is imported once and then re-imported twice. The first import is
      asserted to store exactly one row per distinct key (and to report the
      within-batch repeats as ``skipped_duplicates``); each re-import is asserted
      to import nothing and to report *every* entry as a duplicate; and finally
      the reloaded rows are asserted equal to the post-first-import rows (same
      count, same key set, same full values), which is the idempotence invariant.

Test-harness note (why a temp store is built inside the test body, not a fixture):
    Hypothesis runs the test body once per generated example. A single shared,
    function-scoped temp database would be reused across every example and
    Hypothesis would raise ``HealthCheck.function_scoped_fixture``. Instead a
    *fresh* SQLite database is created **inside the test body** for every example
    via :class:`tempfile.TemporaryDirectory`, isolating examples. ``deadline=None``
    disables the per-example deadline because the work is real disk I/O (create
    file + schema, three rounds of inserts and reads) whose timing this property
    does not assert.

``source_key`` alphabet:
    Keys avoid the NUL character (U+0000) and the surrogate range
    (U+D800..U+DFFF) - the two code-point regions that do not survive a UTF-8 /
    SQLite TEXT round-trip (see ``tests/strategies.py``). That keeps this test on
    the idempotence behaviour (Req 18.5) instead of incidentally probing the
    persistence round-trip's known boundary, while still stressing dedupe with
    full Unicode keys.

Deterministic companions pin the behaviour the property describes statistically:
:func:`test_reimport_of_distinct_keys_adds_no_rows` (positive control: distinct
keys are each stored once, then re-import is a no-op) and
:func:`test_within_batch_and_reimport_duplicates_are_skipped` (a concrete batch
with a repeated key).

Implemented in Task 21.4 of the implementation plan.
_Requirements: 18.5_
"""

from __future__ import annotations

import tempfile
from datetime import date
from pathlib import Path

from hypothesis import given, settings, strategies as st

from prep_tracker.persistence.store import DataStore
from prep_tracker.services.time_import import SessionEntry, TimeImportService

# ---------------------------------------------------------------------------
# Strategies: every generated entry is VALID and KEYED (the property's domain).
# ---------------------------------------------------------------------------

# Real calendar dates only, so the date is always valid (never missing/invalid).
_valid_dates = st.dates(min_value=date(2000, 1, 1), max_value=date(2100, 1, 1))

# Whole-minute durations always inside the inclusive 0-1440 range, including the
# 0 boundary (a zero-duration session is valid, Req 18.1/18.4).
_durations = st.integers(min_value=0, max_value=1440)

# SQLite-safe key characters: exclude NUL (U+0000) and the surrogate range
# (U+D800..U+DFFF), the two regions that do not survive a SQLite TEXT round-trip
# (see tests/strategies.py). Every other code point is fair game.
_key_char = st.one_of(
    st.characters(min_codepoint=0x1, max_codepoint=0xD7FF),
    st.characters(min_codepoint=0xE000, max_codepoint=0x10FFFF),
)

# A small pool makes within-batch and cross-import key collisions FREQUENT (so
# the dedupe path is taken often), while arbitrary safe text mixes in genuinely
# distinct keys. All keys are non-empty and non-``None`` so every entry is
# eligible for dedupe - keyless entries are never deduped and are out of scope
# for this idempotence property.
_source_keys = st.one_of(
    st.sampled_from(["s1", "s2", "s3", "s4", "s5"]),
    st.text(alphabet=_key_char, min_size=1, max_size=8),
)

# A valid, keyed entry. ``st.builds`` passes each strategy to the matching
# ``SessionEntry`` field by name.
_valid_keyed_entries = st.builds(
    SessionEntry,
    session_date=_valid_dates,
    duration_minutes=_durations,
    source_key=_source_keys,
)

# A batch of valid keyed entries; keys may collide within the list (fine - they
# dedupe). The empty batch is included (max_size only) as a degenerate case.
_entry_batches = st.lists(_valid_keyed_entries, max_size=20)


# ---------------------------------------------------------------------------
# Optional Property (18.5)
# ---------------------------------------------------------------------------


# Feature: interview-prep-tracker, Optional Property (18.5): re-importing already-imported session data records no duplicates
@settings(max_examples=200, deadline=None)
@given(entries=_entry_batches)
def test_reimporting_the_same_batch_records_no_duplicates(
    entries: list[SessionEntry],
) -> None:
    """Validates: Requirements 18.5.

    Importing a batch of valid, keyed entries and then re-importing the *same*
    batch twice leaves the recorded sessions identical to the single import: the
    first import stores one row per distinct ``source_key``, each re-import
    persists nothing and reports every entry as a duplicate, and the stored rows
    (count, key set, and full values incl. ``id``) never change.
    """
    distinct_keys = {entry.source_key for entry in entries}

    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "import_idempotence.db")
        service = TimeImportService(store)

        # --- First import: one stored row per distinct source_key -----------
        first = service.import_sessions(entries)
        assert first.is_ok, "an available source (entries is not None) returns ok"
        first_summary = first.value
        assert first_summary is not None
        # All entries are valid, so none are rejected.
        assert first_summary.rejected == []
        # Within-batch repeats of a key are skipped; the rest are imported.
        assert first_summary.skipped_duplicates == len(entries) - len(distinct_keys)

        after_first = service.list_sessions()
        keys_after_first = {session.source_key for session in after_first}

        # Exactly one stored row per distinct key (all entries valid + keyed).
        assert len(after_first) == len(distinct_keys)
        assert keys_after_first == distinct_keys
        # The sessions reported as imported are exactly what was stored
        # (list_sessions orders by id; inserts append in id order).
        assert first_summary.imported == after_first

        # --- Re-import the SAME batch twice: each is a no-op -----------------
        for _ in range(2):
            again = service.import_sessions(entries)
            assert again.is_ok
            again_summary = again.value
            assert again_summary is not None
            # Every entry's key is already stored, so nothing new is imported and
            # every entry is counted as a skipped duplicate (Req 18.5).
            assert again_summary.imported == []
            assert again_summary.rejected == []
            assert again_summary.skipped_duplicates == len(entries)

        after_repeat = service.list_sessions()

    # --- IDEMPOTENCE INVARIANT (Req 18.5): the recorded data is unchanged ----
    assert len(after_repeat) == len(after_first), "re-import must not grow the store"
    assert {s.source_key for s in after_repeat} == keys_after_first
    # Full value equality (incl. store-assigned id): re-import inserts nothing,
    # so every stored row is identical to the post-first-import row.
    assert after_repeat == after_first


# ---------------------------------------------------------------------------
# Deterministic companions
# ---------------------------------------------------------------------------


def test_reimport_of_distinct_keys_adds_no_rows() -> None:
    """Distinct keys are each stored once, then re-import is a no-op (Req 18.5).

    A positive control proving the dedupe is not an artifact of a store that
    never writes: three distinct-key entries are all stored on the first import,
    and re-importing the identical batch imports nothing and leaves the stored
    rows byte-for-byte unchanged.
    """
    entries = [
        SessionEntry(session_date=date(2024, 1, 1), duration_minutes=25, source_key="a"),
        SessionEntry(session_date=date(2024, 1, 2), duration_minutes=0, source_key="b"),
        SessionEntry(session_date=date(2024, 1, 3), duration_minutes=1440, source_key="c"),
    ]

    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "import_distinct.db")
        service = TimeImportService(store)

        first = service.import_sessions(entries)
        assert first.is_ok
        assert first.value is not None
        assert first.value.imported_count == 3
        assert first.value.skipped_duplicates == 0
        after_first = service.list_sessions()
        assert len(after_first) == 3
        assert {s.source_key for s in after_first} == {"a", "b", "c"}

        again = service.import_sessions(entries)
        assert again.is_ok
        assert again.value is not None
        assert again.value.imported == []
        assert again.value.skipped_duplicates == 3
        after_repeat = service.list_sessions()

    assert after_repeat == after_first


def test_within_batch_and_reimport_duplicates_are_skipped() -> None:
    """A repeated key stores once within a batch and stays single on re-import.

    Concretely pins both dedupe paths the property samples: the second entry
    repeats the first entry's ``source_key`` and is skipped within the batch
    (one row stored), and re-importing the whole batch skips every entry (still
    one row, unchanged).
    """
    entries = [
        SessionEntry(session_date=date(2024, 6, 1), duration_minutes=30, source_key="dup"),
        SessionEntry(session_date=date(2024, 6, 2), duration_minutes=45, source_key="dup"),
    ]

    with tempfile.TemporaryDirectory() as tmp_dir:
        store = DataStore(Path(tmp_dir) / "import_within_batch.db")
        service = TimeImportService(store)

        first = service.import_sessions(entries)
        assert first.is_ok
        assert first.value is not None
        # One distinct key -> one stored row; the repeat is skipped.
        assert first.value.imported_count == 1
        assert first.value.skipped_duplicates == 1
        after_first = service.list_sessions()
        assert len(after_first) == 1
        # The stored row is the FIRST occurrence of the key (date 2024-06-01).
        assert after_first[0].source_key == "dup"
        assert after_first[0].session_date == date(2024, 6, 1)
        assert after_first[0].duration_minutes == 30

        again = service.import_sessions(entries)
        assert again.is_ok
        assert again.value is not None
        assert again.value.imported == []
        assert again.value.skipped_duplicates == 2
        after_repeat = service.list_sessions()

    assert after_repeat == after_first
