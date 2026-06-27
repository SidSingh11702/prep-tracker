"""Time-Tracking Import service (optional capability, Requirement 18).

Imports study-session data from an external time-tracking source (a separate
Pomodoro project) into the Data_Store so the Dashboard's Study_Streak and volume
can reflect actual study time. The service exposes one primary operation plus a
thin provider convenience:

* :meth:`TimeImportService.import_sessions` -- given the session entries already
  fetched from the source, persist each *valid* session (its calendar date and
  whole-minute duration, Req 18.1), reject entries with a missing/invalid date or
  an out-of-range duration while still importing the rest (Req 18.4), and skip
  entries whose ``source_key`` was already imported so a re-import records no
  duplicate (Req 18.5). Passing ``entries=None`` models the source being
  unavailable: the call returns an error and persists nothing, leaving previously
  recorded sessions untouched (Req 18.3).
* :meth:`TimeImportService.import_from_source` -- a convenience for callers that
  hold a *provider* (a zero-argument callable that fetches the entries and may
  raise :class:`SourceUnavailableError` when the source cannot be reached). It
  catches that signal and converts it to the same source-unavailable error, then
  delegates to :meth:`import_sessions`. This is sugar over the ``entries``-based
  method; both share one code path.

Functional shell over the Data_Store
-------------------------------------
Like the other services, this is a thin orchestration layer. Its only I/O is via
the :class:`~prep_tracker.persistence.store.DataStore` session methods
(``existing_source_keys`` for dedupe, ``insert_session`` per valid+new entry,
and ``list_sessions`` for callers that want the recorded set). Per-entry
validation (date and duration) lives here so rejections are returned as values,
and the schema's ``CHECK (duration_minutes BETWEEN 0 AND 1440)`` and the
``source_key`` UNIQUE constraint are backstops rather than the source of the
Req 18.4 / 18.5 behaviour.

The import INPUT
----------------
The source yields a collection of :class:`SessionEntry` values. An entry's
``session_date`` may be a :class:`datetime.date` *or* an ISO ``YYYY-MM-DD``
string (parsed and validated here) or ``None`` (missing); ``duration_minutes`` is
a whole number of minutes; ``source_key`` is the optional dedupe key the source
should supply so re-imports are idempotent.

Error and outcome channels
--------------------------
Two distinct outcomes, mirroring the design's "Error Handling":

* **Source unavailable (Req 18.3)** is returned on the
  :class:`~prep_tracker.services.result.Result` error channel as a
  :class:`SourceUnavailableError` -- a typed domain error -- and *nothing* is
  written. This is the only failure that aborts the whole import.
* **A successful call** (the source was available) returns ``Result.ok`` with an
  :class:`ImportSummary` describing what happened to each entry: the
  :class:`~prep_tracker.domain.models.ImportedSession` values actually persisted,
  the count of entries skipped as duplicates (Req 18.5), and the
  :class:`RejectedEntry` list identifying every entry rejected by validation
  (Req 18.4). Per-entry rejection does **not** abort the import -- valid entries
  in the same batch are still persisted.

A persistence failure is *exceptional*: the Data_Store raises
:class:`~prep_tracker.persistence.store.StoreWriteError` /
:class:`~prep_tracker.persistence.store.StoreLoadError`, which propagate rather
than being folded into the ``Result`` (matching the other services). Already
committed inserts from earlier in the batch are retained (each insert commits on
success), consistent with Req 7.5.

Design decisions
----------------
* **Date coercion.** A real :class:`datetime.date` is accepted as-is; a
  :class:`datetime.datetime` is normalized to its date (so the stored value stays
  an ISO ``YYYY-MM-DD`` string and round-trips cleanly); an ISO string is parsed
  with :meth:`datetime.date.fromisoformat`; ``None`` is "missing" and any other
  type or an unparseable string is "invalid". Both rejections identify the
  ``"session_date"`` field (Req 18.4).
* **Duration is int-only.** A valid duration is a Python ``int`` (booleans
  excluded -- ``bool`` is an ``int`` subclass but not a minute count) in the
  inclusive range 0-1440, where 0 is allowed (Req 18.1). ``None``, a non-``int``
  such as a float (including a whole-valued float like ``25.0``) or string, and
  out-of-range ints are all rejected on the ``"duration_minutes"`` field with
  code ``out_of_range`` (Req 18.4).
* **Dedupe by source_key.** Before inserting, the service loads the stored
  ``source_key`` set once and skips any entry whose key is already present; it
  also tracks keys inserted earlier in the *same* batch so a batch that repeats a
  key inserts it only once (and never trips the UNIQUE constraint). Entries with
  ``source_key=None`` are **never** deduped -- each keyless entry is distinct and
  always inserted -- because dedupe is impossible without a key; an idempotent
  source should therefore supply a key for every session (Req 18.5).

Implemented in Task 21.2 of the implementation plan.
_Requirements: 18.1, 18.3, 18.4, 18.5_
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date, datetime

from prep_tracker.domain.models import ImportedSession
from prep_tracker.domain.validation import (
    CODE_MISSING,
    CODE_OUT_OF_RANGE,
    ValidationError,
)
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.result import Result

__all__ = [
    "MIN_DURATION_MINUTES",
    "MAX_DURATION_MINUTES",
    "CODE_INVALID",
    "SessionEntry",
    "RejectedEntry",
    "ImportSummary",
    "SourceUnavailableError",
    "TimeImportService",
]


# A session's duration is a whole number of minutes in this inclusive range,
# where 0 is allowed (Req 18.1, 18.4). Mirrors the table's
# ``CHECK (duration_minutes BETWEEN 0 AND 1440)``.
MIN_DURATION_MINUTES = 0
MAX_DURATION_MINUTES = 1440

# Stable code for a session_date that is present but not a real calendar date
# (an unparseable ISO string or an unsupported type). The shared
# ``domain.validation`` codes cover "missing" (an absent date) and
# "out_of_range" (a bad duration); "invalid" is the natural code for a value
# that is present yet cannot be read as a date, and lets callers tell it apart
# from a missing date (both carry field "session_date").
CODE_INVALID = "invalid"


@dataclass(frozen=True)
class SessionEntry:
    """One study session as fetched from the external time-tracking source.

    Attributes:
        session_date: The session's calendar date. Accepts a
            :class:`datetime.date` (or :class:`datetime.datetime`, normalized to
            its date), an ISO ``YYYY-MM-DD`` string (parsed and validated), or
            ``None`` to mean the date is missing.
        duration_minutes: The session length as a whole number of minutes; a
            valid value is an ``int`` in 0-1440 inclusive (0 allowed).
        source_key: The source's stable identifier for this session, used to
            dedupe re-imports (Req 18.5). ``None`` means the entry carries no
            key and is therefore never deduped (always inserted).
    """

    session_date: date | str | None
    duration_minutes: int | None
    source_key: str | None = None


@dataclass(frozen=True)
class RejectedEntry:
    """A session entry rejected by validation, with the reason(s) (Req 18.4).

    Frozen so it is an immutable value object. Carries the original
    :class:`SessionEntry` so the caller can identify exactly which entry was
    rejected, alongside the field-level :class:`ValidationError` list explaining
    why (a single entry may fail on both its date and its duration, in which case
    both errors are present).

    Attributes:
        entry: The offending entry, preserved verbatim for identification.
        errors: Every :class:`ValidationError` found for ``entry`` (each
            identifies the offending ``"session_date"`` or ``"duration_minutes"``
            field); always non-empty.
    """

    entry: SessionEntry
    errors: list[ValidationError]


@dataclass
class ImportSummary:
    """The outcome of an import whose source was available.

    Returned on the success channel of :meth:`TimeImportService.import_sessions`.
    Every entry is accounted for in exactly one of three buckets: it was
    persisted (``imported``), skipped as a duplicate (``skipped_duplicates``), or
    rejected by validation (``rejected``).

    Attributes:
        imported: The sessions actually persisted this call, each carrying its
            store-assigned ``id`` (Req 18.1). Empty when nothing new was written.
        skipped_duplicates: How many entries were skipped because their
            ``source_key`` was already recorded (or repeated within this batch),
            so no duplicate session is recorded (Req 18.5).
        rejected: The entries excluded by validation, each identified with its
            reason(s) (Req 18.4). Empty when every entry was valid.
    """

    imported: list[ImportedSession]
    skipped_duplicates: int
    rejected: list[RejectedEntry]

    @property
    def imported_count(self) -> int:
        """How many new sessions were persisted this call."""
        return len(self.imported)

    @property
    def rejected_count(self) -> int:
        """How many entries were rejected by validation."""
        return len(self.rejected)


class SourceUnavailableError(Exception):
    """The external time-tracking source could not be reached during import.

    Models Req 18.3: when the source is unavailable the import returns this error
    and persists nothing, so previously recorded session data is retained. It is
    returned on the :class:`~prep_tracker.services.result.Result` error channel
    by :meth:`TimeImportService.import_sessions` (when the caller passes
    ``entries=None``) and may also be *raised* by a fetch provider passed to
    :meth:`TimeImportService.import_from_source`, which catches it and converts
    it to the same returned error. Being an ``Exception`` subclass lets a
    provider raise it naturally while still serving as the typed error value.
    """

    def __init__(self, message: str = "") -> None:
        resolved = message or "The external time-tracking source is unavailable."
        super().__init__(resolved)
        self.message = resolved


class TimeImportService:
    """Imports external study sessions into the Data_Store (Req 18).

    A thin shell over the :class:`~prep_tracker.persistence.store.DataStore`
    session methods. Per-entry date/duration validation and ``source_key``
    dedupe live here; source unavailability is returned as a
    :class:`SourceUnavailableError` value rather than raised (the pure
    business-rule outcome), while a genuine persistence failure propagates as a
    store exception.
    """

    def __init__(self, store: DataStore) -> None:
        """Construct the service over a Data_Store.

        Args:
            store: The persistence adapter used to read existing source keys and
                insert/list imported sessions.
        """
        self._store = store

    def import_sessions(
        self, entries: Iterable[SessionEntry] | None
    ) -> Result[ImportSummary, SourceUnavailableError]:
        """Import a batch of session entries from the external source (Req 18).

        Flow:

        1. **Source unavailable (Req 18.3).** ``entries is None`` means the
           external source could not be reached: return
           ``Result.err(SourceUnavailableError(...))`` and persist nothing, so
           the previously recorded sessions are retained unchanged.
        2. **Per-entry validation (Req 18.4).** For each entry, validate the
           calendar date (present and a real date) and the duration (a whole
           number of minutes in 0-1440). An entry that fails either check is
           collected into ``rejected`` (identified with its reason) and excluded;
           it does *not* stop the other entries from importing.
        3. **Dedupe (Req 18.5).** Among valid entries, skip any whose
           ``source_key`` is already stored or was already inserted earlier in
           this batch, counting it under ``skipped_duplicates`` so a re-import
           records no duplicate. Keyless entries (``source_key is None``) are
           never deduped and are always inserted.
        4. **Persist (Req 18.1).** Each remaining valid, non-duplicate entry is
           persisted with its calendar date and whole-minute duration, and the
           stored session (now carrying its ``id``) is added to ``imported``.

        Args:
            entries: The session entries fetched from the source, or ``None`` to
                signal the source was unavailable.

        Returns:
            ``Result.ok(ImportSummary)`` when the source was available (even if
            some entries were rejected or skipped), or
            ``Result.err(SourceUnavailableError)`` when ``entries is None``.

        Raises:
            prep_tracker.persistence.store.StoreWriteError: If persisting a valid
                session fails; propagated rather than returned. Entries committed
                earlier in the batch are retained (Req 7.5).
            prep_tracker.persistence.store.StoreLoadError: If reading the existing
                source keys for dedupe fails.
        """
        # Req 18.3 -- the source is unavailable; return an error and write
        # nothing so previously recorded session data is retained.
        if entries is None:
            return Result.err(
                SourceUnavailableError(
                    "The external time-tracking source was unavailable; "
                    "no session data was imported and prior data is retained."
                )
            )

        # Load the already-stored dedupe keys once (Req 18.5). ``seen_keys``
        # additionally tracks keys inserted earlier in this same batch so a batch
        # that repeats a key inserts it only once and never trips UNIQUE.
        existing_keys = self._store.existing_source_keys()
        seen_keys: set[str] = set(existing_keys)

        imported: list[ImportedSession] = []
        rejected: list[RejectedEntry] = []
        skipped_duplicates = 0

        for entry in entries:
            session_date, errors = self._validate_entry(entry)
            if errors:
                # Req 18.4 -- reject THIS entry, identify it, and keep going.
                rejected.append(RejectedEntry(entry=entry, errors=errors))
                continue

            # Req 18.5 -- skip an already-recorded (or in-batch repeated) key so
            # no duplicate session is recorded. Keyless entries are never deduped.
            key = entry.source_key
            if key is not None and key in seen_keys:
                skipped_duplicates += 1
                continue

            # Req 18.1 -- persist the valid session and record what was stored.
            assert session_date is not None  # guaranteed when errors is empty
            persisted = self._store.insert_session(
                ImportedSession(
                    id=None,
                    session_date=session_date,
                    duration_minutes=entry.duration_minutes,  # validated int
                    source_key=key,
                )
            )
            imported.append(persisted)
            if key is not None:
                seen_keys.add(key)

        return Result.ok(
            ImportSummary(
                imported=imported,
                skipped_duplicates=skipped_duplicates,
                rejected=rejected,
            )
        )

    def import_from_source(
        self, source: Callable[[], Iterable[SessionEntry]]
    ) -> Result[ImportSummary, SourceUnavailableError]:
        """Import from a fetch ``source`` that may signal unavailability (Req 18.3).

        Convenience for callers holding a provider rather than a ready list:
        ``source`` is a zero-argument callable that returns the session entries,
        or raises :class:`SourceUnavailableError` when the external source cannot
        be reached. The raise is caught and converted to the same returned
        ``Result.err(SourceUnavailableError)`` as :meth:`import_sessions`,
        persisting nothing (Req 18.3); otherwise the fetched entries are imported
        via :meth:`import_sessions`.

        Args:
            source: A callable that fetches the entries or raises
                :class:`SourceUnavailableError`.

        Returns:
            The same result shape as :meth:`import_sessions`.

        Raises:
            prep_tracker.persistence.store.StoreWriteError: As in
                :meth:`import_sessions`.
            prep_tracker.persistence.store.StoreLoadError: As in
                :meth:`import_sessions`.
        """
        try:
            entries = source()
        except SourceUnavailableError as exc:
            return Result.err(exc)
        return self.import_sessions(entries)

    def list_sessions(self) -> list[ImportedSession]:
        """Return every recorded imported session, in insertion order.

        Provided for callers and tests that want to inspect the recorded set
        (for example to assert idempotence). Reads via the store.

        Returns:
            All stored sessions (empty when none exist).

        Raises:
            prep_tracker.persistence.store.StoreLoadError: If the database cannot
                be read.
        """
        return self._store.list_sessions()

    # -- per-entry validation (Req 18.4) ----------------------------------

    @staticmethod
    def _validate_entry(
        entry: SessionEntry,
    ) -> tuple[date | None, list[ValidationError]]:
        """Validate one entry, returning its parsed date and any violations.

        Collects *all* violations for the entry (so a bad date and a bad duration
        are reported together) and, when the date is valid, returns the coerced
        :class:`datetime.date` so the caller need not re-parse. When ``errors`` is
        non-empty the returned date is unreliable and the entry must be rejected.

        Args:
            entry: The session entry to validate.

        Returns:
            ``(session_date, errors)`` where ``session_date`` is the coerced date
            (or ``None`` if the date was missing/invalid) and ``errors`` lists
            every :class:`ValidationError` found.
        """
        errors: list[ValidationError] = []
        session_date = TimeImportService._coerce_date(entry.session_date, errors)
        TimeImportService._check_duration(entry.duration_minutes, errors)
        return session_date, errors

    @staticmethod
    def _coerce_date(
        value: date | str | None, errors: list[ValidationError]
    ) -> date | None:
        """Coerce ``value`` to a calendar date, appending any violation (Req 18.4).

        A :class:`datetime.datetime` is normalized to its date (checked before
        :class:`datetime.date` because ``datetime`` is a ``date`` subclass); a
        plain ``date`` is returned as-is; a string is parsed with
        :meth:`datetime.date.fromisoformat`. ``None`` is reported as missing and
        any other type or an unparseable string as invalid; both identify the
        ``"session_date"`` field.
        """
        if value is None:
            errors.append(
                ValidationError(
                    "session_date",
                    CODE_MISSING,
                    "Session date is required and was missing.",
                )
            )
            return None

        if isinstance(value, datetime):
            # A datetime is a date subclass; keep only the calendar date so the
            # stored value is an ISO 'YYYY-MM-DD' string that round-trips.
            return value.date()
        if isinstance(value, date):
            return value

        if isinstance(value, str):
            try:
                return date.fromisoformat(value)
            except ValueError:
                errors.append(
                    ValidationError(
                        "session_date",
                        CODE_INVALID,
                        f"Session date {value!r} is not a valid ISO calendar "
                        "date (expected 'YYYY-MM-DD').",
                    )
                )
                return None

        errors.append(
            ValidationError(
                "session_date",
                CODE_INVALID,
                "Session date must be a calendar date or an ISO 'YYYY-MM-DD' "
                f"string; got {type(value).__name__}.",
            )
        )
        return None

    @staticmethod
    def _check_duration(value: object, errors: list[ValidationError]) -> None:
        """Validate a duration, appending any violation (Req 18.4).

        A valid duration is a Python ``int`` (booleans excluded) in the inclusive
        range 0-1440. ``None``, a ``bool``, any non-``int`` (e.g. a float -- even a
        whole-valued one like ``25.0`` -- or a string), and out-of-range ints are
        all rejected on the ``"duration_minutes"`` field with code
        ``out_of_range``.
        """
        if (
            value is None
            or isinstance(value, bool)
            or not isinstance(value, int)
            or value < MIN_DURATION_MINUTES
            or value > MAX_DURATION_MINUTES
        ):
            errors.append(
                ValidationError(
                    "duration_minutes",
                    CODE_OUT_OF_RANGE,
                    "Duration must be a whole number of minutes from "
                    f"{MIN_DURATION_MINUTES} to {MAX_DURATION_MINUTES} "
                    f"inclusive; got {value!r}.",
                )
            )
