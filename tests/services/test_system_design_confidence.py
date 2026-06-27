"""Unit tests for system-design topic confidence range validation (Task 15.4).

Deterministic, example-based unit tests (not property-based) for
:meth:`~prep_tracker.services.system_design.SystemDesignTopicService.set_confidence`
in ``services/system_design.py``. They pin the confidence-rating rules of
Requirement 12 directly against a real, temporary SQLite store -- no mocks:

* **Accept 0-5 (Req 12.2, 12.3).** Every whole number in the inclusive range
  0-5 is accepted, returned on the record, and persisted.
* **Reject out-of-range ints (Req 12.7).** Ints outside 0-5 (negative or > 5)
  are rejected with a ``ValidationError`` identifying the ``"confidence"``
  field, and the stored confidence is left unchanged.
* **Reject non-whole / non-int (Req 12.7).** A whole-valued float (``3.0``), a
  fractional float (``2.5``), a string (``"3"``), ``None`` and the booleans
  ``True``/``False`` (a ``bool`` is an ``int`` subclass but is not a confidence
  rating) are all rejected, leaving the stored confidence unchanged.
* **Not found.** Setting the confidence of an unknown topic id returns a
  :class:`~prep_tracker.services.problem_logger.NotFoundError` and changes
  nothing.
* **Rejections never mutate.** After a rejected set, the topic keeps its last
  valid confidence, and a subsequent valid set still works.

Each test builds a fresh :class:`DataStore` over a per-test SQLite file
(pytest's function-scoped ``tmp_path``) and a real
:class:`SystemDesignTopicService`, seeding one topic via ``service.add`` so the
rules are exercised through the genuine validate -> persist path.

_Requirements: 12.3, 12.7_
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest

from prep_tracker.domain.validation import CODE_OUT_OF_RANGE, ValidationError
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.problem_logger import NotFoundError
from prep_tracker.services.system_design import (
    MAX_CONFIDENCE,
    MIN_CONFIDENCE,
    SystemDesignTopicService,
)

# An id that no seeded topic carries (the store assigns small autoincrement ids).
_MISSING_ID = 99999


@pytest.fixture
def store(tmp_path: Path) -> DataStore:
    """A Data_Store backed by a fresh SQLite file under the per-test tmp dir."""
    return DataStore(tmp_path / "prep.db")


@pytest.fixture
def service(store: DataStore) -> SystemDesignTopicService:
    """A SystemDesignTopicService writing through the per-test :func:`store`."""
    return SystemDesignTopicService(store)


@pytest.fixture
def topic_id(service: SystemDesignTopicService) -> int:
    """Seed a single topic ("Caching") and return its assigned id (confidence 0)."""
    result = service.add("Caching")
    assert result.is_ok, "adding a uniquely-named topic must succeed"
    assert result.value is not None
    assert result.value.id is not None, "a persisted topic carries its assigned id"
    return result.value.id


def _stored_confidence(store: DataStore, topic_id: int) -> int:
    """Read the persisted confidence for ``topic_id`` (asserting it still exists)."""
    topic = store.get_topic(topic_id)
    assert topic is not None, f"topic {topic_id} should still be stored"
    return topic.confidence


# ---------------------------------------------------------------------------
# Sanity: bounds and the creation default
# ---------------------------------------------------------------------------


def test_confidence_bounds_are_zero_to_five() -> None:
    """The inclusive confidence range is 0-5 (Req 12.3)."""
    assert MIN_CONFIDENCE == 0
    assert MAX_CONFIDENCE == 5


def test_add_initializes_confidence_to_zero(service: SystemDesignTopicService) -> None:
    """A newly added topic starts at confidence 0 -- "no confidence" (Req 12.1)."""
    result = service.add("Sharding")

    assert result.is_ok
    assert result.value is not None
    assert result.value.confidence == 0


# ---------------------------------------------------------------------------
# Accept 0-5 (Req 12.2, 12.3)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("confidence", [0, 1, 2, 3, 4, 5])
def test_set_confidence_accepts_whole_numbers_in_range(
    store: DataStore,
    service: SystemDesignTopicService,
    topic_id: int,
    confidence: int,
) -> None:
    """Each whole number 0-5 is accepted, returned, and persisted (Req 12.2, 12.3)."""
    result = service.set_confidence(topic_id, confidence)

    assert result.is_ok, f"confidence {confidence} is in range and must be accepted"
    assert result.value is not None
    assert result.value.confidence == confidence

    # The new value is persisted (visible both via get_topic and the listing).
    assert _stored_confidence(store, topic_id) == confidence
    listed = service.list()
    assert any(t.id == topic_id and t.confidence == confidence for t in listed)


def test_set_confidence_accepts_min_and_max_boundaries(
    store: DataStore, service: SystemDesignTopicService, topic_id: int
) -> None:
    """The boundary values MIN_CONFIDENCE and MAX_CONFIDENCE are accepted (Req 12.3)."""
    assert service.set_confidence(topic_id, MIN_CONFIDENCE).is_ok
    assert _stored_confidence(store, topic_id) == MIN_CONFIDENCE

    assert service.set_confidence(topic_id, MAX_CONFIDENCE).is_ok
    assert _stored_confidence(store, topic_id) == MAX_CONFIDENCE


# ---------------------------------------------------------------------------
# Reject out-of-range ints (Req 12.7)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("confidence", [-1, 6, 7, 100, -100])
def test_set_confidence_rejects_out_of_range_ints(
    store: DataStore,
    service: SystemDesignTopicService,
    topic_id: int,
    confidence: int,
) -> None:
    """Ints outside 0-5 are rejected and the stored confidence is unchanged (Req 12.7)."""
    # Establish a known-good baseline so we can prove the rejection didn't mutate.
    assert service.set_confidence(topic_id, 3).is_ok
    assert _stored_confidence(store, topic_id) == 3

    result = service.set_confidence(topic_id, confidence)

    assert result.is_err, f"confidence {confidence} is out of range and must be rejected"
    assert result.value is None
    assert isinstance(result.error, list)
    assert all(isinstance(e, ValidationError) for e in result.error)
    assert any(e.field == "confidence" for e in result.error)
    assert any(e.code == CODE_OUT_OF_RANGE for e in result.error)

    # The previously stored value survives the rejected set.
    assert _stored_confidence(store, topic_id) == 3


def test_set_confidence_rejects_just_outside_boundaries(
    store: DataStore, service: SystemDesignTopicService, topic_id: int
) -> None:
    """The values one step outside 0-5 are rejected (Req 12.7)."""
    assert service.set_confidence(topic_id, 3).is_ok

    assert service.set_confidence(topic_id, MIN_CONFIDENCE - 1).is_err
    assert service.set_confidence(topic_id, MAX_CONFIDENCE + 1).is_err

    assert _stored_confidence(store, topic_id) == 3


# ---------------------------------------------------------------------------
# Reject non-whole / non-int (Req 12.7)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [3.0, 2.5, "3", None, True, False],
    ids=[
        "float_whole_3_0",
        "float_2_5",
        "str_3",
        "none",
        "bool_true",
        "bool_false",
    ],
)
def test_set_confidence_rejects_non_whole_or_non_int(
    store: DataStore,
    service: SystemDesignTopicService,
    topic_id: int,
    bad: object,
) -> None:
    """Non-int and non-whole values are rejected; stored confidence unchanged (Req 12.7).

    Covers a whole-valued float (``3.0``), a fractional float (``2.5``), a string
    (``"3"``), ``None`` and both booleans. ``bool`` is an ``int`` subclass and
    ``True``/``False`` equal ``1``/``0``, but a boolean is not a confidence
    rating and must be rejected like any other non-int value.
    """
    assert service.set_confidence(topic_id, 3).is_ok
    assert _stored_confidence(store, topic_id) == 3

    # set_confidence is annotated `int`; pass the raw bad value to exercise the
    # runtime guard (Python does not enforce the annotation).
    result = service.set_confidence(topic_id, cast(int, bad))

    assert result.is_err, f"{bad!r} is not a whole number in 0-5 and must be rejected"
    assert result.value is None
    assert isinstance(result.error, list)
    assert any(e.field == "confidence" for e in result.error)
    assert any(e.code == CODE_OUT_OF_RANGE for e in result.error)

    # A rejected non-int set leaves the prior value intact.
    assert _stored_confidence(store, topic_id) == 3


# ---------------------------------------------------------------------------
# Unknown topic id -> NotFoundError, nothing changes
# ---------------------------------------------------------------------------


def test_set_confidence_unknown_topic_returns_not_found(
    store: DataStore, service: SystemDesignTopicService, topic_id: int
) -> None:
    """Setting confidence on an unknown id returns NotFoundError and changes nothing."""
    # A valid confidence with a missing id isolates the not-found path (the
    # confidence check passes, so the rejection is purely "no such topic").
    result = service.set_confidence(_MISSING_ID, 3)

    assert result.is_err
    assert result.value is None
    assert isinstance(result.error, NotFoundError)
    assert result.error.problem_id == _MISSING_ID

    # The missing id was not created, and the seeded topic is untouched.
    assert store.get_topic(_MISSING_ID) is None
    assert _stored_confidence(store, topic_id) == 0


# ---------------------------------------------------------------------------
# Rejections never mutate; valid sets keep working afterwards
# ---------------------------------------------------------------------------


def test_rejections_preserve_last_valid_confidence(
    store: DataStore, service: SystemDesignTopicService, topic_id: int
) -> None:
    """After several rejected sets the topic keeps its last valid value (Req 12.7)."""
    assert service.set_confidence(topic_id, 5).is_ok
    assert _stored_confidence(store, topic_id) == 5

    # A mix of out-of-range and non-int rejections, none of which may mutate.
    assert service.set_confidence(topic_id, 6).is_err
    assert service.set_confidence(topic_id, -1).is_err
    assert service.set_confidence(topic_id, cast(int, 2.5)).is_err
    assert service.set_confidence(topic_id, cast(int, "4")).is_err
    assert service.set_confidence(topic_id, cast(int, True)).is_err
    assert service.set_confidence(topic_id, cast(int, None)).is_err

    assert _stored_confidence(store, topic_id) == 5

    # A valid set still applies after the rejections.
    assert service.set_confidence(topic_id, 0).is_ok
    assert _stored_confidence(store, topic_id) == 0
