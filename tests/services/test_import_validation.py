"""Unit tests for time-import entry validation and source unavailability (Task 21.5).

Example-based unit tests for :class:`TimeImportService`
(``services/time_import.py``), the time-tracking import capability
(Requirement 18). They pin the two boundary behaviours this task targets:

* **Source unavailable (Req 18.3).** ``import_sessions(None)`` models the
  external source being unreachable: the call returns an error
  (:class:`SourceUnavailableError`) on the ``Result`` error channel, persists
  nothing, and leaves the previously recorded session data untouched.
* **Per-entry validation (Req 18.4).** An entry with a missing/invalid calendar
  date or an out-of-range / non-whole-number duration is rejected, *identified*
  (its offending :class:`SessionEntry` is carried on the returned
  :class:`RejectedEntry` along with the field-level :class:`ValidationError`),
  and **excluded** from the recorded data -- while the valid entries in the same
  batch are still imported. Date errors land on the ``"session_date"`` field
  (``missing`` for ``None``, ``invalid`` for an unparseable value) and duration
  errors on the ``"duration_minutes"`` field (``out_of_range``). A duration of 0
  is valid; the inclusive range is 0-1440.

Each test builds a real :class:`DataStore` over a fresh per-test SQLite file
(pytest's function-scoped ``tmp_path``) plus a :class:`TimeImportService`, so
every behaviour is exercised through the genuine validate -> dedupe -> persist
path -- no mocks. ``TimeImportService.list_sessions()`` confirms exactly what was
(and was not) recorded.

_Requirements: 18.3, 18.4_
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import cast

import pytest

from prep_tracker.domain.validation import (
    CODE_MISSING,
    CODE_OUT_OF_RANGE,
    ValidationError,
)
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.time_import import (
    CODE_INVALID,
    ImportSummary,
    RejectedEntry,
    SessionEntry,
    SourceUnavailableError,
    TimeImportService,
)


@pytest.fixture
def store(tmp_path: Path) -> DataStore:
    """A Data_Store backed by a fresh SQLite file under the per-test tmp dir."""
    return DataStore(tmp_path / "prep.db")


@pytest.fixture
def service(store: DataStore) -> TimeImportService:
    """A time-import service writing through the per-test :func:`store`."""
    return TimeImportService(store)


# ---------------------------------------------------------------------------
# Req 18.3 -- source unavailable returns an error and preserves prior data
# ---------------------------------------------------------------------------


def test_source_unavailable_returns_error_and_preserves_prior_data(
    service: TimeImportService,
) -> None:
    """``import_sessions(None)`` errors and leaves prior session data intact (Req 18.3).

    First a valid session is imported so there *is* prior data. Then an import
    with ``entries=None`` (the source was unavailable) must return
    ``Result.err(SourceUnavailableError)`` and write nothing, so the recorded
    set is unchanged -- same length, same session.
    """
    # Seed prior data: one valid session is recorded.
    seeded = service.import_sessions([SessionEntry(date(2024, 1, 1), 30, "k1")])
    assert seeded.is_ok, "the seeding import should succeed"
    before = service.list_sessions()
    assert len(before) == 1, "exactly one session should be recorded before"

    # The source is unavailable.
    result = service.import_sessions(None)

    assert result.is_err, "an unavailable source must be reported as an error"
    assert result.value is None, "an errored import carries no summary"
    assert isinstance(result.error, SourceUnavailableError)

    # Prior data is retained, unchanged.
    after = service.list_sessions()
    assert len(after) == 1, "no session may be added or removed when the source is down"
    assert after == before, "the previously recorded session must be preserved verbatim"
    assert after[0].source_key == "k1"
    assert after[0].session_date == date(2024, 1, 1)
    assert after[0].duration_minutes == 30


def test_source_unavailable_on_empty_store_persists_nothing(
    service: TimeImportService,
) -> None:
    """An unavailable source with no prior data still errors and writes nothing (Req 18.3)."""
    result = service.import_sessions(None)

    assert result.is_err
    assert isinstance(result.error, SourceUnavailableError)
    assert service.list_sessions() == [], "nothing may be persisted on an unavailable source"


# ---------------------------------------------------------------------------
# Req 18.4 -- a missing/invalid date rejects (and identifies) only that entry
# ---------------------------------------------------------------------------


def test_invalid_date_entries_rejected_while_valid_one_imports(
    service: TimeImportService,
) -> None:
    """Bad-date entries are rejected and identified; the valid entry still imports (Req 18.4).

    The batch mixes a missing date (``None``), an unparseable date string, and a
    valid entry. The source is available, so the call succeeds; the two bad
    entries are rejected on the ``"session_date"`` field (``missing`` for the
    ``None`` date, ``invalid`` for the bad string) and excluded, while the valid
    entry is imported. Each :class:`RejectedEntry` carries the offending
    :class:`SessionEntry` so it is identifiable.
    """
    missing = SessionEntry(None, 30, "kbad1")
    bad_string = SessionEntry("not-a-date", 30, "kbad2")
    good = SessionEntry(date(2024, 1, 2), 30, "kgood")

    result = service.import_sessions([missing, bad_string, good])

    assert result.is_ok, "an available source returns Ok even with rejected entries"
    summary = result.value
    assert summary is not None

    # Two rejected, one imported.
    assert summary.rejected_count == 2
    assert summary.imported_count == 1
    sessions = service.list_sessions()
    assert len(sessions) == 1, "only the valid entry is recorded"
    assert sessions[0].source_key == "kgood", "the rejected entries are excluded"

    by_key: dict[str | None, RejectedEntry] = {
        r.entry.source_key: r for r in summary.rejected
    }
    assert set(by_key) == {"kbad1", "kbad2"}

    # The None date is reported as missing on session_date.
    assert any(
        e.field == "session_date" and e.code == CODE_MISSING
        for e in by_key["kbad1"].errors
    ), "a None date must be flagged missing on session_date"
    # The unparseable string is reported as invalid on session_date.
    assert any(
        e.field == "session_date" and e.code == CODE_INVALID
        for e in by_key["kbad2"].errors
    ), "an unparseable date string must be flagged invalid on session_date"

    # The rejected entries are identifiable: each carries its offending input.
    assert by_key["kbad1"].entry == missing
    assert by_key["kbad2"].entry == bad_string


@pytest.mark.parametrize(
    "bad_date",
    [None, "not-a-date", "2024-13-01", "01/01/2024", 20240101, cast(date, object())],
)
def test_various_bad_dates_are_rejected_on_session_date_field(
    service: TimeImportService, bad_date: object
) -> None:
    """Missing, unparseable, and wrong-type dates all reject on ``session_date`` (Req 18.4).

    Covers ``None`` (missing), several malformed strings, an ``int``, and an
    arbitrary object (wrong type). In every case nothing is recorded and the
    sole error names ``session_date``.
    """
    entry = SessionEntry(cast("date | str | None", bad_date), 30, "k")

    result = service.import_sessions([entry])

    assert result.is_ok
    summary = result.value
    assert summary is not None
    assert summary.imported_count == 0
    assert service.list_sessions() == [], "an invalid-date entry must not be recorded"
    assert summary.rejected_count == 1
    rejected = summary.rejected[0]
    assert rejected.entry == entry, "the offending entry must be identifiable"
    assert rejected.errors, "a rejected entry always carries at least one error"
    assert all(e.field == "session_date" for e in rejected.errors), (
        "a sole date violation must be reported on session_date"
    )


# ---------------------------------------------------------------------------
# Req 18.4 -- an out-of-range / non-whole-number duration rejects only that entry
# ---------------------------------------------------------------------------


def test_invalid_duration_entries_rejected_while_valid_one_imports(
    service: TimeImportService,
) -> None:
    """Bad-duration entries are rejected and identified; the valid one imports (Req 18.4).

    The batch mixes the five ways a duration can be invalid -- below range
    (``-1``), above range (``1441``), a non-integer float (``25.0``), missing
    (``None``), and a ``bool`` (``True``; a ``bool`` is not a minute count even
    though it is an ``int`` subclass) -- alongside one valid entry. All five are
    rejected on the ``"duration_minutes"`` field with code ``out_of_range`` and
    excluded; the valid entry is imported. ``cast`` lets the float pass through
    the ``int``-annotated field to simulate malformed source data.
    """
    below = SessionEntry(date(2024, 1, 3), -1, "kd1")
    above = SessionEntry(date(2024, 1, 4), 1441, "kd2")
    floaty = SessionEntry(date(2024, 1, 5), cast(int, 25.0), "kd3")
    missing = SessionEntry(date(2024, 1, 6), None, "kd4")
    boolean = SessionEntry(date(2024, 1, 7), cast(int, True), "kd5")
    good = SessionEntry(date(2024, 1, 8), 30, "kok")

    result = service.import_sessions([below, above, floaty, missing, boolean, good])

    assert result.is_ok
    summary = result.value
    assert summary is not None

    # Five rejected, one imported.
    assert summary.rejected_count == 5
    assert summary.imported_count == 1
    sessions = service.list_sessions()
    assert len(sessions) == 1, "only the valid-duration entry is recorded"
    assert sessions[0].source_key == "kok", "the bad-duration entries are excluded"

    by_key: dict[str | None, RejectedEntry] = {
        r.entry.source_key: r for r in summary.rejected
    }
    assert set(by_key) == {"kd1", "kd2", "kd3", "kd4", "kd5"}

    # Each bad-duration entry's sole violation names duration_minutes / out_of_range.
    bad_entries = {"kd1": below, "kd2": above, "kd3": floaty, "kd4": missing, "kd5": boolean}
    for key, original in bad_entries.items():
        rejected = by_key[key]
        assert rejected.entry == original, f"{key} must be identifiable by its entry"
        assert any(
            e.field == "duration_minutes" and e.code == CODE_OUT_OF_RANGE
            for e in rejected.errors
        ), f"{key} must be rejected on duration_minutes with out_of_range"
        # The date is valid for these, so duration is the only field at fault.
        assert all(e.field == "duration_minutes" for e in rejected.errors), (
            f"{key} should have no spurious non-duration error"
        )


def test_zero_duration_is_valid_and_imported(service: TimeImportService) -> None:
    """A zero-minute session is valid and is recorded (Req 18.1 / 18.4 boundary)."""
    result = service.import_sessions([SessionEntry(date(2024, 1, 9), 0, "kzero")])

    assert result.is_ok
    summary = result.value
    assert summary is not None
    assert summary.imported_count == 1
    assert summary.rejected_count == 0
    sessions = service.list_sessions()
    assert len(sessions) == 1
    assert sessions[0].duration_minutes == 0
    assert sessions[0].source_key == "kzero"


def test_duration_boundaries_accept_0_and_1440_reject_neighbours(
    service: TimeImportService,
) -> None:
    """0 and 1440 are accepted; -1 and 1441 are rejected (Req 18.4 inclusive range)."""
    entries = [
        SessionEntry(date(2024, 2, 1), 0, "b0"),  # accepted (lower bound)
        SessionEntry(date(2024, 2, 2), 1440, "b1440"),  # accepted (upper bound)
        SessionEntry(date(2024, 2, 3), -1, "bneg"),  # rejected (below)
        SessionEntry(date(2024, 2, 4), 1441, "bover"),  # rejected (above)
    ]

    result = service.import_sessions(entries)

    assert result.is_ok
    summary = result.value
    assert summary is not None

    imported_keys = {s.source_key for s in service.list_sessions()}
    assert imported_keys == {"b0", "b1440"}, "only the in-range boundaries are recorded"

    rejected_keys = {r.entry.source_key for r in summary.rejected}
    assert rejected_keys == {"bneg", "bover"}, "the out-of-range neighbours are rejected"
    for rejected in summary.rejected:
        assert any(
            e.field == "duration_minutes" and e.code == CODE_OUT_OF_RANGE
            for e in rejected.errors
        )


# ---------------------------------------------------------------------------
# Req 18.4 -- combined violations, identification, and the empty batch
# ---------------------------------------------------------------------------


def test_entry_with_bad_date_and_bad_duration_reports_both_errors(
    service: TimeImportService,
) -> None:
    """An entry bad on both fields carries a session_date AND a duration error (Req 18.4).

    A single entry with an unparseable date and an out-of-range duration is
    rejected once, but its :class:`RejectedEntry` lists *both* field violations.
    A valid entry in the same batch is still imported, and the rejected entry is
    identifiable by its carried :class:`SessionEntry`.
    """
    both_bad = SessionEntry("nope", 5000, "kboth")
    good = SessionEntry(date(2024, 3, 1), 45, "kfine")

    result = service.import_sessions([both_bad, good])

    assert result.is_ok
    summary = result.value
    assert summary is not None
    assert summary.imported_count == 1
    assert summary.rejected_count == 1

    rejected = summary.rejected[0]
    assert rejected.entry == both_bad, "the offending entry must be identifiable"
    assert rejected.entry.source_key == "kboth"

    fields = {e.field for e in rejected.errors}
    assert "session_date" in fields, "the bad date must be reported"
    assert "duration_minutes" in fields, "the bad duration must be reported"
    assert any(
        e.field == "session_date" and e.code == CODE_INVALID for e in rejected.errors
    )
    assert any(
        e.field == "duration_minutes" and e.code == CODE_OUT_OF_RANGE
        for e in rejected.errors
    )

    # Only the valid entry is recorded.
    sessions = service.list_sessions()
    assert len(sessions) == 1
    assert sessions[0].source_key == "kfine"


def test_every_rejected_error_is_a_validation_error(
    service: TimeImportService,
) -> None:
    """Rejected entries carry genuine :class:`ValidationError` values (Req 18.4)."""
    result = service.import_sessions(
        [SessionEntry(None, -1, "kx"), SessionEntry(date(2024, 4, 1), 10, "ky")]
    )

    assert result.is_ok
    summary = result.value
    assert summary is not None
    assert summary.rejected_count == 1
    rejected = summary.rejected[0]
    assert isinstance(rejected, RejectedEntry)
    assert rejected.errors, "a rejected entry always has at least one error"
    assert all(isinstance(e, ValidationError) for e in rejected.errors)


def test_empty_batch_imports_and_rejects_nothing(service: TimeImportService) -> None:
    """An empty batch succeeds, persists nothing, and rejects nothing (Req 18.4)."""
    result = service.import_sessions([])

    assert result.is_ok
    summary = result.value
    assert summary is not None
    assert isinstance(summary, ImportSummary)
    assert summary.imported == []
    assert summary.rejected == []
    assert summary.skipped_duplicates == 0
    assert service.list_sessions() == [], "an empty batch persists nothing"
