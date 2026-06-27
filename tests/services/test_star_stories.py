"""Unit tests for STAR story validation, matching, and gap detection (Task 16.3).

Deterministic, example-based unit tests (not property-based) for
:class:`~prep_tracker.services.star_stories.StarStoryService` in
``services/star_stories.py``. They pin the rules of Requirement 13 directly
against a real, temporary SQLite store -- no mocks:

* **Reject missing title (Req 13.4).** A title that is absent, empty, or
  whitespace-only is rejected with a :class:`ValidationError` identifying the
  ``"title"`` field (code ``"missing"``), and nothing is persisted.
* **Reject missing competency (Req 13.5).** A competency tag that is absent,
  empty, or whitespace-only is rejected with a :class:`ValidationError`
  identifying the ``"competency"`` field, and nothing is persisted.
* **Collect both (Req 13.4, 13.5).** When both title and competency are missing,
  the returned list holds both errors and nothing is persisted.
* **Case-insensitive matching (Req 13.2).** ``stories_for`` returns every stored
  story whose competency tag matches the requested competency ignoring case,
  regardless of the casing the story was stored with.
* **Gap identification (Req 13.3).** ``behavioral_gaps`` returns the
  :data:`EXPECTED_COMPETENCIES` with no case-insensitively matching story, in
  ``EXPECTED_COMPETENCIES`` order.

Each test builds a fresh :class:`DataStore` over a per-test SQLite file
(pytest's function-scoped ``tmp_path``) and a real :class:`StarStoryService`,
so the rules are exercised through the genuine validate -> persist -> read path.

_Requirements: 13.2, 13.3, 13.4, 13.5_
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest

from prep_tracker.domain.validation import CODE_MISSING, ValidationError
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.star_stories import (
    EXPECTED_COMPETENCIES,
    StarStoryService,
)


@pytest.fixture
def store(tmp_path: Path) -> DataStore:
    """A Data_Store backed by a fresh SQLite file under the per-test tmp dir."""
    return DataStore(tmp_path / "prep.db")


@pytest.fixture
def service(store: DataStore) -> StarStoryService:
    """A StarStoryService writing through the per-test :func:`store`."""
    return StarStoryService(store)


def _add_ok(service: StarStoryService, title: str, competency: str):
    """Add a story, asserting it was accepted, and return the persisted story."""
    result = service.add(title, competency)
    assert result.is_ok, f"expected add({title!r}, {competency!r}) to succeed"
    assert result.value is not None
    return result.value


# ---------------------------------------------------------------------------
# Sanity: the expected-competency set
# ---------------------------------------------------------------------------


def test_expected_competencies_are_the_predefined_set() -> None:
    """EXPECTED_COMPETENCIES is the predefined behavioral set in display order."""
    assert EXPECTED_COMPETENCIES == ("Leadership", "Conflict", "Ambiguity", "Ownership")


# ---------------------------------------------------------------------------
# Validation: reject a missing title (Req 13.4)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("title", ["", "   ", "\t\n"])
def test_add_rejects_missing_or_whitespace_title(
    service: StarStoryService, title: str
) -> None:
    """An absent/empty/whitespace title is rejected on the ``title`` field (Req 13.4)."""
    result = service.add(title, "Leadership")

    assert result.is_err, f"title {title!r} is blank and must be rejected"
    assert result.value is None
    assert isinstance(result.error, list)
    assert all(isinstance(e, ValidationError) for e in result.error)

    fields = {e.field for e in result.error}
    assert "title" in fields
    # The competency is valid here, so only the title is flagged.
    assert "competency" not in fields
    assert any(e.field == "title" and e.code == CODE_MISSING for e in result.error)

    # Nothing was persisted on rejection.
    assert service.list() == []


# ---------------------------------------------------------------------------
# Validation: reject a missing competency tag (Req 13.5)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("competency", ["", "   ", "\t\n"])
def test_add_rejects_missing_or_whitespace_competency(
    service: StarStoryService, competency: str
) -> None:
    """An absent/empty/whitespace competency is rejected on the ``competency`` field (Req 13.5)."""
    result = service.add("My story", competency)

    assert result.is_err, f"competency {competency!r} is blank and must be rejected"
    assert result.value is None
    assert isinstance(result.error, list)
    assert all(isinstance(e, ValidationError) for e in result.error)

    fields = {e.field for e in result.error}
    assert "competency" in fields
    # The title is valid here, so only the competency is flagged.
    assert "title" not in fields
    assert any(e.field == "competency" and e.code == CODE_MISSING for e in result.error)

    # Nothing was persisted on rejection.
    assert service.list() == []


# ---------------------------------------------------------------------------
# Validation: both missing -> both errors collected (Req 13.4, 13.5)
# ---------------------------------------------------------------------------


def test_add_collects_both_errors_when_both_missing(service: StarStoryService) -> None:
    """Both blank -> both errors are returned and nothing is persisted (Req 13.4, 13.5)."""
    result = service.add("", "")

    assert result.is_err
    assert result.value is None
    assert isinstance(result.error, list)
    assert {e.field for e in result.error} == {"title", "competency"}
    assert all(e.code == CODE_MISSING for e in result.error)

    assert service.list() == []


def test_add_treats_none_as_missing_for_both_fields(service: StarStoryService) -> None:
    """``None`` (non-str) is treated as missing for both fields (Req 13.4, 13.5).

    ``add`` is annotated ``str`` for both arguments; pass ``None`` through
    :func:`cast` to exercise the runtime guard (Python does not enforce the
    annotation).
    """
    result = service.add(cast(str, None), cast(str, None))

    assert result.is_err
    assert result.value is None
    assert isinstance(result.error, list)
    assert {e.field for e in result.error} == {"title", "competency"}
    assert all(e.code == CODE_MISSING for e in result.error)

    assert service.list() == []


# ---------------------------------------------------------------------------
# Validation: a valid submission is created and persisted (Req 13.1)
# ---------------------------------------------------------------------------


def test_add_persists_a_valid_story(service: StarStoryService) -> None:
    """A title + competency submission is accepted, persisted, and gets an id (Req 13.1)."""
    result = service.add("Valid title", "Leadership")

    assert result.is_ok
    story = result.value
    assert story is not None
    assert story.title == "Valid title"
    assert story.competency == "Leadership"
    assert story.id is not None, "a persisted story carries its assigned id"

    listed = service.list()
    assert len(listed) == 1
    assert listed[0].title == "Valid title"
    assert listed[0].competency == "Leadership"
    assert listed[0].id == story.id


# ---------------------------------------------------------------------------
# Case-insensitive matching (Req 13.2)
# ---------------------------------------------------------------------------


@pytest.fixture
def seeded_service(service: StarStoryService) -> StarStoryService:
    """Seed two Leadership-tagged stories (mixed casing) and one Ownership story."""
    _add_ok(service, "Story A", "Leadership")
    _add_ok(service, "Story B", "leadership")
    _add_ok(service, "Story C", "Ownership")
    return service


@pytest.mark.parametrize("query", ["LEADERSHIP", "leadership", "Leadership", "lEaDeRsHiP"])
def test_stories_for_matches_case_insensitively(
    seeded_service: StarStoryService, query: str
) -> None:
    """``stories_for`` returns both Leadership stories regardless of query/stored casing (Req 13.2)."""
    matches = seeded_service.stories_for(query)

    # Both A (stored "Leadership") and B (stored "leadership") match.
    assert {s.title for s in matches} == {"Story A", "Story B"}


def test_stories_for_returns_other_competency(seeded_service: StarStoryService) -> None:
    """A different competency returns only its story, case-insensitively (Req 13.2)."""
    matches = seeded_service.stories_for("ownership")
    assert {s.title for s in matches} == {"Story C"}


def test_stories_for_unmatched_competency_is_empty(
    seeded_service: StarStoryService,
) -> None:
    """A competency with no stored story returns an empty list (Req 13.2)."""
    assert seeded_service.stories_for("Conflict") == []


# ---------------------------------------------------------------------------
# Gap detection (Req 13.3)
# ---------------------------------------------------------------------------


def test_behavioral_gaps_empty_store_reports_all(service: StarStoryService) -> None:
    """With no stories, every expected competency is a gap, in order (Req 13.3)."""
    assert service.behavioral_gaps() == list(EXPECTED_COMPETENCIES)
    assert service.behavioral_gaps() == [
        "Leadership",
        "Conflict",
        "Ambiguity",
        "Ownership",
    ]


def test_behavioral_gaps_excludes_covered_competency(
    service: StarStoryService,
) -> None:
    """Covering Leadership drops it from the gaps; order is preserved (Req 13.3)."""
    _add_ok(service, "X", "Leadership")
    assert service.behavioral_gaps() == ["Conflict", "Ambiguity", "Ownership"]


def test_behavioral_gaps_covers_case_insensitively(service: StarStoryService) -> None:
    """A lowercase tag still covers its expected competency (Req 13.2, 13.3)."""
    _add_ok(service, "X", "Leadership")
    _add_ok(service, "Y", "ownership")  # lowercase still covers "Ownership"
    assert service.behavioral_gaps() == ["Conflict", "Ambiguity"]


def test_behavioral_gaps_empty_when_all_covered(service: StarStoryService) -> None:
    """When every expected competency has a matching story (any casing), no gaps remain (Req 13.3)."""
    _add_ok(service, "S1", "leadership")
    _add_ok(service, "S2", "CONFLICT")
    _add_ok(service, "S3", "Ambiguity")
    _add_ok(service, "S4", "ownership")
    assert service.behavioral_gaps() == []


def test_behavioral_gaps_preserve_expected_order(service: StarStoryService) -> None:
    """Remaining gaps appear in EXPECTED_COMPETENCIES order regardless of insert order (Req 13.3)."""
    # Cover Ownership (last) and Conflict (second) out of order.
    _add_ok(service, "S1", "Ownership")
    _add_ok(service, "S2", "conflict")

    gaps = service.behavioral_gaps()
    assert gaps == ["Leadership", "Ambiguity"]

    # The reported gaps are a subsequence of EXPECTED_COMPETENCIES (order preserved).
    indices = [EXPECTED_COMPETENCIES.index(g) for g in gaps]
    assert indices == sorted(indices)
