"""STAR Story Bank service (optional capability, Requirement 13).

Stores behavioral STAR stories tagged by competency so a candidate can prepare
the behavioral pillar and find gaps. The service supports three operations plus
a convenience listing:

* :meth:`StarStoryService.add` -- add a story with a title and a competency tag,
  persisting it (Req 13.1). Rejects a missing/whitespace-only title (Req 13.4)
  and a missing/whitespace-only competency tag (Req 13.5), collecting both
  rejections when both are missing.
* :meth:`StarStoryService.stories_for` -- return every stored story whose
  competency tag matches a requested competency using case-insensitive matching
  (Req 13.2).
* :meth:`StarStoryService.behavioral_gaps` -- return the
  :data:`EXPECTED_COMPETENCIES` that have no stored story whose competency tag
  matches them case-insensitively, identifying each as a behavioral gap
  (Req 13.3).
* :meth:`StarStoryService.list` -- every stored story (insertion order), for
  completeness and the CLI.

Functional shell over the Data_Store
-------------------------------------
Like the other services, this is a thin orchestration layer: its only I/O is via
the :class:`~prep_tracker.persistence.store.DataStore` STAR story methods
(``insert_star_story``, ``list_star_stories``). The presence validation lives
here in the service so the rejections are returned as values, never raised, and
the schema's ``NOT NULL`` columns are a backstop rather than the source of the
Req 13.4 / 13.5 errors.

Error channel (expected, returned as values)
---------------------------------------------
Business-rule rejections are returned on the
:class:`~prep_tracker.services.result.Result` error channel, mirroring the core
services (see design.md, "Error Handling"):

* a missing/whitespace-only title returns ``ValidationError("title", "missing", ...)``
  (Req 13.4);
* a missing/whitespace-only competency tag returns
  ``ValidationError("competency", "missing", ...)`` (Req 13.5);
* when both are missing, ``add`` collects both errors into the returned list and
  persists nothing.

A persistence failure is *exceptional*: the Data_Store raises
:class:`~prep_tracker.persistence.store.StoreWriteError` /
:class:`~prep_tracker.persistence.store.StoreLoadError`, which propagate rather
than being folded into the ``Result`` (matching the other services).

Design decisions
----------------
* **Case-insensitive matching.** A stored story matches a requested competency,
  and covers an expected competency, when their Unicode-aware ``str.casefold``
  forms are equal -- exactly as Req 13.2 / 13.3 specify.
* **Stored values are as submitted.** ``add`` stores the title and competency as
  given (only checked to be non-blank), so what the candidate typed is preserved
  verbatim; matching normalizes with ``casefold`` at query time rather than
  mutating the stored value.
* **Gap ordering.** ``behavioral_gaps`` returns uncovered competencies in
  :data:`EXPECTED_COMPETENCIES` order for a stable, predictable display.

Implemented in Task 16.2 of the implementation plan.
_Requirements: 13.1, 13.2, 13.3, 13.4, 13.5_
"""

from __future__ import annotations

from prep_tracker.domain.models import StarStory
from prep_tracker.domain.validation import CODE_MISSING, ValidationError
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.result import Result

__all__ = [
    "EXPECTED_COMPETENCIES",
    "StarStoryService",
]


# The predefined set of behavioral competencies from the glossary
# (Expected_Competencies) against which behavioral gaps are evaluated (Req 13.3).
# Ordered for a stable gap display; matching against stored stories is
# case-insensitive, so the casing here is purely presentational.
EXPECTED_COMPETENCIES: tuple[str, ...] = (
    "Leadership",
    "Conflict",
    "Ambiguity",
    "Ownership",
)


class StarStoryService:
    """Adds, queries, and finds gaps in the STAR story bank (Req 13).

    A thin shell over the :class:`~prep_tracker.persistence.store.DataStore`
    STAR story methods. Title/competency presence validation lives here and is
    returned as a :class:`~prep_tracker.services.result.Result` value rather than
    raised; competency matching and gap detection are computed over the stored
    stories case-insensitively.
    """

    def __init__(self, store: DataStore) -> None:
        """Construct the service over a Data_Store.

        Args:
            store: The persistence adapter used to insert and read STAR stories.
        """
        self._store = store

    def add(
        self, title: str, competency: str
    ) -> Result[StarStory, list[ValidationError]]:
        """Add a STAR story with a title and a competency tag (Req 13.1).

        Validation gates the write, so nothing is persisted on rejection:

        1. **Missing title (Req 13.4).** A ``title`` that is absent, not a
           string, empty, or whitespace-only (after :meth:`str.strip`) is
           rejected with ``ValidationError("title", "missing", ...)``.
        2. **Missing competency (Req 13.5).** A ``competency`` that is absent,
           not a string, empty, or whitespace-only is rejected with
           ``ValidationError("competency", "missing", ...)``.
        3. Both checks run; when both values are missing the returned list holds
           **both** errors and nothing is written.
        4. **Create (Req 13.1).** Otherwise a :class:`StarStory` with the
           submitted title and competency is persisted and returned with its
           assigned ``id``.

        Args:
            title: The story title; required and must not be blank.
            competency: The competency tag; required and must not be blank.

        Returns:
            ``Result.ok(story)`` with the persisted story on success, or
            ``Result.err([...])`` listing every :class:`ValidationError` found
            (identifying the offending ``"title"`` and/or ``"competency"``) on
            rejection.

        Raises:
            prep_tracker.persistence.store.StoreWriteError: If the underlying
                write fails; propagated rather than returned on the error
                channel, leaving the last committed state intact (Req 7.5).
        """
        errors: list[ValidationError] = []

        # Req 13.4 -- the title is required and must not be empty/whitespace.
        if not isinstance(title, str) or not title.strip():
            errors.append(
                ValidationError(
                    "title",
                    CODE_MISSING,
                    "STAR story title is required and must not be empty or "
                    "whitespace only.",
                )
            )

        # Req 13.5 -- the competency tag is required and must not be
        # empty/whitespace.
        if not isinstance(competency, str) or not competency.strip():
            errors.append(
                ValidationError(
                    "competency",
                    CODE_MISSING,
                    "STAR story competency tag is required and must not be "
                    "empty or whitespace only.",
                )
            )

        # On any error, persist nothing and return every violation found.
        if errors:
            return Result.err(errors)

        # Req 13.1 -- create with the submitted values and persist; the store
        # returns a copy carrying the assigned id.
        story = StarStory(id=None, title=title, competency=competency)
        persisted = self._store.insert_star_story(story)
        return Result.ok(persisted)

    def stories_for(self, competency: str) -> list[StarStory]:
        """Return every stored story matching ``competency`` (Req 13.2).

        Matching is case-insensitive: a stored story is returned when its
        competency tag's :meth:`str.casefold` form equals that of the requested
        competency. Stories are returned in the store's insertion order.

        Args:
            competency: The competency to query for.

        Returns:
            The matching stories (empty when none match).

        Raises:
            prep_tracker.persistence.store.StoreLoadError: If the database
                cannot be read.
        """
        key = competency.casefold()
        return [
            story
            for story in self._store.list_star_stories()
            if story.competency.casefold() == key
        ]

    def behavioral_gaps(self) -> list[str]:
        """Return the Expected_Competencies with no matching story (Req 13.3).

        A competency in :data:`EXPECTED_COMPETENCIES` is *covered* when some
        stored story's competency tag matches it case-insensitively (equal
        :meth:`str.casefold` forms); an uncovered competency is a behavioral
        gap. Gaps are returned in :data:`EXPECTED_COMPETENCIES` order.

        Returns:
            The uncovered expected competencies, in their predefined order
            (empty when every expected competency has a matching story).

        Raises:
            prep_tracker.persistence.store.StoreLoadError: If the database
                cannot be read.
        """
        covered = {
            story.competency.casefold() for story in self._store.list_star_stories()
        }
        return [
            competency
            for competency in EXPECTED_COMPETENCIES
            if competency.casefold() not in covered
        ]

    def list(self) -> list[StarStory]:
        """List every stored STAR story in insertion order.

        Provided for completeness and the CLI; competency filtering is
        :meth:`stories_for` and gap detection is :meth:`behavioral_gaps`.

        Returns:
            All stored stories (empty when none exist).

        Raises:
            prep_tracker.persistence.store.StoreLoadError: If the database
                cannot be read.
        """
        return self._store.list_star_stories()
