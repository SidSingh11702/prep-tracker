"""One-click log entry point (browser-extension capability, Requirement 17).

The browser extension pre-fills a problem's title and URL from the page the
candidate is looking at, the candidate confirms with a single Recall_Rating, and
this service turns that into a logged Problem_Record. It is deliberately a thin
adapter: it reuses :meth:`~prep_tracker.services.problem_logger.ProblemLogger.create`
unchanged so a one-click log is logged through *exactly* the Requirement 1
validation, scheduling, status-derivation and persistence path as a manual log
(Req 17.2). The extension is just another caller of the same service boundary --
the design's stated seam for this optional capability.

What this module adds on top of ``create`` is the two boundary rules that are
specific to extracting a log from a web page:

* **Extraction check (Req 17.3).** Unlike a manual submission, where the URL is
  optional and defaults to "" (Req 1.6), a one-click log *must* have both a
  title and a URL extracted from the page. If either could not be extracted --
  the caller passes ``None`` or an empty/whitespace string -- the log is
  rejected with an :class:`ExtractionError` that names *which* field
  (``"title"`` or ``"url"``) could not be extracted, and **no record is
  created**. This check runs *before* :meth:`ProblemLogger.create` is ever
  called, so an extraction failure can never persist anything. The title is
  checked first, then the URL, so when both are missing the title error is
  reported. (An empty extracted title is treated as an *extraction* failure
  here, distinct from the Req 1.3 validation error a manual submit would raise
  for an empty title.)

* **Omitted attributes default to empty (Req 17.4).** ``pattern``, ``company``
  and ``notes`` default to ``""`` and ``time_taken_minutes`` to ``None`` -- the
  same truly-empty defaults the manual flow uses (Req 1.6). ``difficulty`` is
  the one tension: Req 17.4 says an omitted attribute is set to an "empty value",
  but :class:`~prep_tracker.domain.models.Difficulty` has no empty member and
  ``create`` requires a valid Difficulty (Req 1.4). Because a one-click log must
  stay on the single ``create`` path, an omitted difficulty is defaulted to a
  neutral :data:`DEFAULT_DIFFICULTY` (``Difficulty.Medium``) rather than left
  unset. ``Medium`` is the deliberate "neutral/empty" difficulty for one-click
  logs: it is the midpoint label and keeps the create path valid; the candidate
  can always correct it later via :meth:`ProblemLogger.edit`.

Rating validation is *not* duplicated here: the submitted ``rating`` is handed
to ``create``, whose validation rejects a non-``RecallRating`` value with a
``ValidationError`` identifying the ``"rating"`` field and persists nothing
(Req 17.5, reusing Req 1.5). Reusing ``create``'s validation is what makes
"passes the validation rules defined in Requirement 1" (Req 17.2) literally true
rather than re-implemented.

Error channel (see design.md, "Error Handling"): expected, business-rule
rejections are returned as values on the
:class:`~prep_tracker.services.result.Result` error channel, never raised. A
one-click log is rejected either because a field could not be *extracted* (an
:class:`ExtractionError`, Req 17.3) or because the confirmed submission failed
Requirement 1 *validation* -- chiefly an invalid rating (a
``list[ValidationError]``, Req 17.5). The channel is therefore
``OneClickError = ExtractionError | list[ValidationError]``. A persistence
failure remains *exceptional* and propagates as
:class:`~prep_tracker.persistence.store.StoreWriteError` out of ``create``,
exactly as for the manual flow.

Implemented in Task 20.1 of the implementation plan.
_Requirements: 17.1, 17.2, 17.3, 17.4, 17.5_
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from prep_tracker.domain.models import (
    Difficulty,
    ProblemRecord,
    RecallRating,
    Submission,
)
from prep_tracker.domain.validation import ValidationError
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.problem_logger import ProblemLogger
from prep_tracker.services.result import Result

__all__ = [
    "ExtractionError",
    "OneClickError",
    "OneClickLogger",
    "DEFAULT_DIFFICULTY",
]


# The neutral difficulty used when a one-click log omits the difficulty (Req 17.4).
# Difficulty has no "empty" member and ProblemLogger.create requires a valid
# Difficulty (Req 1.4), so an omitted difficulty is defaulted to Medium -- the
# midpoint label -- to keep the one-click log on the single create() path. See the
# module docstring for the full rationale.
DEFAULT_DIFFICULTY = Difficulty.Medium


@dataclass(frozen=True)
class ExtractionError:
    """A one-click log could not extract the title or the URL from the page (Req 17.3).

    Returned (never raised) on the :class:`~prep_tracker.services.result.Result`
    error channel so a failed extraction is an explicit, handled outcome that
    creates **no** Problem_Record -- it is a business-rule rejection, not an I/O
    failure (see design.md, "Error Handling"). It is distinct from a
    :class:`~prep_tracker.domain.validation.ValidationError`: a ``ValidationError``
    reports that a *submitted* value broke a Requirement 1 rule, whereas an
    ``ExtractionError`` reports that the extension could not obtain the value from
    the page at all. Frozen so it is an immutable value object that compares and
    hashes by its contents.

    Attributes:
        field: Which value could not be extracted -- ``"title"`` or ``"url"`` --
            so the caller can tell the candidate exactly what is missing (Req 17.3).
        message: A human-readable description of the extraction failure.
    """

    field: str
    message: str


# The error channel of ``OneClickLogger.log``: a one-click log is rejected either
# because a field could not be extracted from the page (an :class:`ExtractionError`,
# Req 17.3) or because the confirmed submission failed Requirement 1 validation --
# chiefly an invalid Recall_Rating (a ``list[ValidationError]``, Req 17.5, reusing
# the shape ``ProblemLogger.create`` produces for Req 1.5). Naming both shapes here
# lets each ``log`` call site discriminate "couldn't read it off the page" from
# "the value you confirmed is invalid".
OneClickError = ExtractionError | list[ValidationError]


class OneClickLogger:
    """Logs a problem from a pre-filled one-click submission (Requirement 17).

    A thin adapter over :class:`~prep_tracker.services.problem_logger.ProblemLogger`:
    it enforces the extraction rule (Req 17.3) and the omitted-attribute defaults
    (Req 17.4) that are specific to a page-extracted log, then delegates to
    ``ProblemLogger.create`` so the log goes through the very same Requirement 1
    validation, scheduling, status derivation and persistence as a manual log
    (Req 17.2). It owns no scheduling or validation logic of its own.
    """

    def __init__(self, store: DataStore) -> None:
        """Construct the one-click logger over a Data_Store.

        A :class:`~prep_tracker.services.problem_logger.ProblemLogger` is
        constructed over the same store so creation reuses the single, shared
        create path (Req 17.2) rather than re-implementing it.

        Args:
            store: The persistence adapter the underlying ``ProblemLogger`` writes
                through.
        """
        self._logger = ProblemLogger(store)

    def log(
        self,
        title: str | None,
        url: str | None,
        rating: RecallRating,
        *,
        difficulty: Difficulty | None = None,
        pattern: str = "",
        company: str = "",
        notes: str = "",
        time_taken_minutes: int | None = None,
        today: date,
    ) -> Result[ProblemRecord, OneClickError]:
        """Log a confirmed one-click submission, or reject it (Requirement 17).

        The ``title`` and ``url`` are the values the extension extracted from the
        problem page (Req 17.1); ``rating`` is the single rating the candidate
        confirmed. Everything else is optional and defaults to an empty value
        (Req 17.4).

        Flow:

        1. **Extraction check (Req 17.3).** If ``title`` could not be extracted
           (``None`` or empty/whitespace) the log is rejected with
           ``ExtractionError("title", ...)``; otherwise if ``url`` could not be
           extracted it is rejected with ``ExtractionError("url", ...)``. Either
           way **no record is created** -- this check runs before
           :meth:`ProblemLogger.create`. Title is checked before URL, so a log
           missing both reports the title.
        2. **Defaults (Req 17.4).** An omitted ``difficulty`` (``None``) becomes
           the neutral :data:`DEFAULT_DIFFICULTY` so the create path stays valid
           (Req 1.4); ``pattern``/``company``/``notes`` stay ``""`` and
           ``time_taken_minutes`` stays ``None`` -- truly empty.
        3. **Delegate (Req 17.2, 17.5).** A :class:`~prep_tracker.domain.models.Submission`
           is built from the extracted title and URL plus the confirmed rating and
           defaults, and handed to :meth:`ProblemLogger.create`. ``create``
           validates the rating (rejecting a non-``RecallRating`` with a
           ``ValidationError`` naming ``"rating"`` and persisting nothing, Req 17.5)
           and, on success, schedules the first rating, derives the status,
           persists the record and returns it.

        Args:
            title: The title extracted from the page; ``None`` or empty means it
                could not be extracted (Req 17.3).
            url: The URL extracted from the page; ``None`` or empty means it could
                not be extracted (Req 17.3). Required for a one-click log, unlike
                the optional URL of a manual submission.
            rating: The Recall_Rating the candidate confirmed. Validated by
                ``create``; a non-``RecallRating`` value is rejected (Req 17.5).
            difficulty: The problem difficulty, or ``None`` to use the neutral
                :data:`DEFAULT_DIFFICULTY` (Req 17.4).
            pattern: The Pattern tag; defaults to ``""`` when omitted (Req 17.4).
            company: The company tag; defaults to ``""`` when omitted (Req 17.4).
            notes: Free-text notes; default ``""`` when omitted (Req 17.4).
            time_taken_minutes: Minutes spent, or ``None`` when omitted (Req 17.4).
            today: The creation date; passed through to ``create`` as the date the
                first rating is recorded and the record's ``created_date``.

        Returns:
            ``Result.ok(record)`` with the persisted record on success;
            ``Result.err(ExtractionError(...))`` when the title or URL could not be
            extracted (Req 17.3); or ``Result.err(list[ValidationError])`` when the
            confirmed submission fails Requirement 1 validation -- chiefly an
            invalid rating (Req 17.5). On either rejection nothing is persisted.

        Raises:
            prep_tracker.persistence.store.StoreWriteError: If the underlying write
                fails inside ``create``. This infrastructure error propagates rather
                than being returned on the error channel; the last committed store
                state is left intact (Req 7.5).
        """
        # Req 17.3 -- EXTRACTION CHECK, before any create()/persistence so a failed
        # extraction creates nothing. The title and URL are pre-filled by the
        # extension from the page; reject when either is absent or empty/whitespace
        # and name which one could not be extracted. Title is checked first.
        if title is None or not title.strip():
            return Result.err(
                ExtractionError(
                    "title",
                    "Could not extract the problem title from the page.",
                )
            )
        if url is None or not url.strip():
            return Result.err(
                ExtractionError(
                    "url",
                    "Could not extract the problem URL from the page.",
                )
            )

        # Req 17.4 -- omitted attributes default to an empty value. pattern,
        # company and notes are "" and time taken is None via the parameter
        # defaults (truly empty). Difficulty has no empty member and create()
        # requires a valid Difficulty (Req 1.4), so an omitted difficulty defaults
        # to the neutral DEFAULT_DIFFICULTY (see module docstring).
        difficulty_value = DEFAULT_DIFFICULTY if difficulty is None else difficulty

        # Req 17.2 / 17.5 -- delegate to ProblemLogger.create so the one-click log
        # passes exactly the Requirement 1 validation rules and stays on the single
        # create path. create() validates the rating (Req 17.5) and difficulty
        # (Req 1.4); on an invalid rating it returns Result.err(list[ValidationError])
        # naming the "rating" field and persists nothing. Its list[ValidationError]
        # error fits the OneClickError channel.
        submission = Submission(
            title=title,
            rating=rating,
            difficulty=difficulty_value,
            url=url,
            pattern=pattern,
            company=company,
            notes=notes,
            time_taken_minutes=time_taken_minutes,
        )
        return self._logger.create(submission, today)
