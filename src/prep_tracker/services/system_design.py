"""System-Design Topic Checklist service (optional capability, Requirement 12).

Tracks system-design topics, each carrying a confidence rating, so a candidate
can prepare the system-design pillar. The service supports three operations:

* :meth:`SystemDesignTopicService.add` -- add a topic by name, initializing its
  confidence to 0 and persisting it (Req 12.1). Rejects a missing/whitespace-only
  name (Req 12.5) and a name that duplicates an existing topic, ignoring case and
  leading/trailing whitespace (Req 12.6).
* :meth:`SystemDesignTopicService.set_confidence` -- set a topic's confidence to a
  whole number in the inclusive range 0-5 (Req 12.2, 12.3). Rejects a confidence
  that is not a whole number in 0-5 (Req 12.7) and an unknown topic id.
* :meth:`SystemDesignTopicService.list` -- list every topic with its name and
  confidence for the checklist display (Req 12.4).

Functional shell over the Data_Store
-------------------------------------
Like the other services, this is a thin orchestration layer: its only I/O is via
the :class:`~prep_tracker.persistence.store.DataStore` topic methods
(``insert_topic``, ``list_topics``, ``get_topic``, ``update_topic_confidence``).
The validation rules (name presence, duplicate detection, confidence range) live
here in the service so the rejections are returned as values, never raised, and
the database's ``CHECK (confidence BETWEEN 0 AND 5)`` constraint is a backstop
rather than the source of the Req 12.7 error.

Error channel (expected, returned as values)
---------------------------------------------
Business-rule rejections are returned on the
:class:`~prep_tracker.services.result.Result` error channel, mirroring the core
services (see design.md, "Error Handling", whose ``ValidationError`` examples
explicitly include the ``"confidence"`` field):

* a missing/whitespace-only name returns ``[ValidationError("name", "missing", ...)]``
  (Req 12.5);
* a duplicate name returns ``[ValidationError("name", "duplicate", ...)]`` (Req 12.6);
* an invalid confidence returns ``[ValidationError("confidence", "out_of_range", ...)]``
  (Req 12.7);
* an unknown topic id on ``set_confidence`` returns
  :class:`~prep_tracker.services.problem_logger.NotFoundError`, reused from the
  logger so a "not found" outcome keeps a single shape across services.

A persistence failure is *exceptional*: the Data_Store raises
:class:`~prep_tracker.persistence.store.StoreWriteError` /
:class:`~prep_tracker.persistence.store.StoreLoadError`, which propagate rather
than being folded into the ``Result`` (matching create/edit/review).

Design decisions
----------------
* **Stored name is trimmed.** ``add`` stores ``name.strip()`` (leading/trailing
  whitespace removed) so the persisted value matches what duplicate detection
  compares, and two names differing only by surrounding whitespace can never
  both be stored. Inner whitespace and the original casing are preserved.
* **Duplicate comparison.** Two names collide when ``name.strip().casefold()``
  are equal (case-insensitive via Unicode-aware ``casefold``, and trimmed),
  exactly as Req 12.6 specifies.
* **Confidence is int-only.** A valid confidence is a Python ``int`` in 0-5.
  Booleans are rejected (``bool`` is an ``int`` subclass but is not a confidence
  rating), and non-``int`` types -- including whole-valued floats like ``3.0``
  and strings -- are rejected as "not a whole number" (Req 12.7).
* **Display order.** ``list`` returns topics ordered by name ascending
  (case-insensitive) for a friendly, deterministic checklist; the store itself
  returns insertion order.

Implemented in Task 15.2 of the implementation plan.
_Requirements: 12.1, 12.2, 12.3, 12.4, 12.5, 12.6, 12.7_
"""

from __future__ import annotations

from dataclasses import replace

from prep_tracker.domain.models import SystemDesignTopic
from prep_tracker.domain.validation import (
    CODE_MISSING,
    CODE_OUT_OF_RANGE,
    ValidationError,
)
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.problem_logger import NotFoundError
from prep_tracker.services.result import Result

__all__ = [
    "CODE_DUPLICATE",
    "MIN_CONFIDENCE",
    "MAX_CONFIDENCE",
    "SetConfidenceError",
    "SystemDesignTopicService",
]


# Confidence is a whole number in this inclusive range; 0 means "no confidence"
# (Req 12.3). Mirrors the table's ``CHECK (confidence BETWEEN 0 AND 5)``.
MIN_CONFIDENCE = 0
MAX_CONFIDENCE = 5

# Stable code for a duplicate-name rejection (Req 12.6). The design's
# ValidationError.code list ("missing", "out_of_range", "invalid_enum") is given
# by example; "duplicate" is the natural code for this distinct rejection and
# lets callers tell it apart from a missing name (both carry field "name").
CODE_DUPLICATE = "duplicate"


# The error channel of :meth:`SystemDesignTopicService.set_confidence`: a set is
# rejected by an invalid confidence (a list of field-level errors, Req 12.7) or
# because no topic carries the id (:class:`NotFoundError`, reused from the
# logger). ``add`` rejects only with ``list[ValidationError]`` (name errors), so
# it does not need this union.
SetConfidenceError = list[ValidationError] | NotFoundError


class SystemDesignTopicService:
    """Adds, rates, and lists system-design checklist topics (Req 12).

    A thin shell over the :class:`~prep_tracker.persistence.store.DataStore`
    topic methods. All validation (name presence, case/whitespace-insensitive
    duplicate detection, confidence range) lives here and is returned as a
    :class:`~prep_tracker.services.result.Result` value rather than raised.
    """

    def __init__(self, store: DataStore) -> None:
        """Construct the service over a Data_Store.

        Args:
            store: The persistence adapter used to insert, read, and update
                system-design topics.
        """
        self._store = store

    def add(self, name: str) -> Result[SystemDesignTopic, list[ValidationError]]:
        """Add a system-design topic by name, initializing confidence to 0 (Req 12.1).

        Validation gates the write, so nothing is persisted on rejection:

        1. **Missing name (Req 12.5).** A ``name`` that is absent, not a string,
           empty, or whitespace-only (after :meth:`str.strip`) is rejected with
           ``[ValidationError("name", "missing", ...)]`` and nothing is written.
        2. **Duplicate name (Req 12.6).** A ``name`` whose trimmed, case-folded
           form equals that of an existing topic is rejected with
           ``[ValidationError("name", "duplicate", ...)]`` and nothing is
           written.
        3. **Create (Req 12.1).** Otherwise a :class:`SystemDesignTopic` with the
           trimmed name and ``confidence = 0`` is persisted and returned with its
           assigned ``id``.

        Args:
            name: The topic name to add. The stored name is ``name.strip()``;
                duplicate detection ignores case and leading/trailing whitespace.

        Returns:
            ``Result.ok(topic)`` with the persisted topic on success, or
            ``Result.err([ValidationError(...)])`` identifying the offending
            ``"name"`` (missing or duplicate) on rejection.

        Raises:
            prep_tracker.persistence.store.StoreWriteError: If the underlying
                write fails; propagated rather than returned on the error
                channel, leaving the last committed state intact (Req 7.5).
            prep_tracker.persistence.store.StoreLoadError: If reading the
                existing topics for duplicate detection fails.
        """
        # Req 12.5 -- a missing, non-string, empty, or whitespace-only name is
        # rejected and nothing is written.
        if not isinstance(name, str) or not name.strip():
            return Result.err(
                [
                    ValidationError(
                        "name",
                        CODE_MISSING,
                        "Topic name is required and must not be empty or "
                        "whitespace only.",
                    )
                ]
            )

        trimmed = name.strip()

        # Req 12.6 -- reject a name matching an existing topic's name, ignoring
        # case and leading/trailing whitespace. Compare the trimmed, case-folded
        # forms on both sides.
        key = trimmed.casefold()
        for existing in self._store.list_topics():
            if existing.name.strip().casefold() == key:
                return Result.err(
                    [
                        ValidationError(
                            "name",
                            CODE_DUPLICATE,
                            f"A system-design topic named {existing.name!r} "
                            "already exists (names are compared ignoring case "
                            "and surrounding whitespace).",
                        )
                    ]
                )

        # Req 12.1 -- create with confidence initialized to 0 and persist; the
        # store returns a copy carrying the assigned id.
        topic = SystemDesignTopic(id=None, name=trimmed, confidence=0)
        persisted = self._store.insert_topic(topic)
        return Result.ok(persisted)

    def set_confidence(
        self, topic_id: int, confidence: int
    ) -> Result[SystemDesignTopic, SetConfidenceError]:
        """Set a topic's confidence to a whole number in 0-5 (Req 12.2, 12.3).

        Flow:

        1. **Invalid confidence (Req 12.7).** ``confidence`` must be a Python
           ``int`` (booleans excluded) in the inclusive range 0-5. Any other
           value -- a ``bool``, a non-``int`` such as a float or string, or an
           out-of-range int -- is rejected with
           ``[ValidationError("confidence", "out_of_range", ...)]`` and nothing
           is written. Validation runs first so the rejection never depends on
           the database ``CHECK`` constraint.
        2. **Not found.** If no topic carries ``topic_id`` the change is rejected
           with :class:`~prep_tracker.services.problem_logger.NotFoundError` and
           nothing is written.
        3. **Persist (Req 12.2).** Otherwise the new confidence is persisted and
           the updated topic is returned.

        Args:
            topic_id: The id of the topic to rate.
            confidence: The new confidence; a whole number in 0-5 (0 = no
                confidence).

        Returns:
            ``Result.ok(topic)`` with the updated topic on success;
            ``Result.err([ValidationError(...)])`` identifying the invalid
            ``"confidence"`` (Req 12.7); or
            ``Result.err(NotFoundError(...))`` when no topic has ``topic_id``.

        Raises:
            prep_tracker.persistence.store.StoreWriteError: If the underlying
                write fails; propagated rather than returned, leaving the last
                committed state intact (Req 7.5).
            prep_tracker.persistence.store.StoreLoadError: If reading the topic
                fails.
        """
        # Req 12.7 -- validate the confidence at the boundary before any I/O.
        # Reject bools explicitly (bool is an int subclass but not a rating),
        # any non-int type (e.g. floats including 3.0, strings), and ints
        # outside 0-5. Do NOT rely on the DB CHECK to surface this.
        if (
            isinstance(confidence, bool)
            or not isinstance(confidence, int)
            or confidence < MIN_CONFIDENCE
            or confidence > MAX_CONFIDENCE
        ):
            return Result.err(
                [
                    ValidationError(
                        "confidence",
                        CODE_OUT_OF_RANGE,
                        "Confidence must be a whole number from "
                        f"{MIN_CONFIDENCE} to {MAX_CONFIDENCE} inclusive; "
                        f"got {confidence!r}.",
                    )
                ]
            )

        # A missing topic is rejected with a not-found error; nothing is written.
        existing = self._store.get_topic(topic_id)
        if existing is None:
            return Result.err(
                NotFoundError(
                    topic_id,
                    f"No system-design topic with id {topic_id} was found; "
                    "the confidence was not changed.",
                )
            )

        # Req 12.2 -- persist the new confidence and return the updated topic.
        self._store.update_topic_confidence(topic_id, confidence)
        return Result.ok(replace(existing, confidence=confidence))

    def list(self) -> list[SystemDesignTopic]:
        """List every topic with its name and confidence for the checklist (Req 12.4).

        Loads all topics via the store and orders them by name ascending
        (case-insensitive) for a friendly, deterministic display. Each returned
        :class:`SystemDesignTopic` carries the topic name and its confidence
        rating (Req 12.4).

        Returns:
            The topics ordered by case-folded name ascending (with the original
            name as a stable tie-break for names differing only by case). Empty
            when no topic exists.

        Raises:
            prep_tracker.persistence.store.StoreLoadError: If the database
                cannot be read.
        """
        topics = self._store.list_topics()
        return sorted(topics, key=lambda topic: (topic.name.casefold(), topic.name))
