"""Unit tests for the one-click log entry point (Task 20.2).

Example-based unit tests for :class:`OneClickLogger`
(``services/one_click_log.py``), the browser-extension one-click capability
(Requirement 17). They pin the three boundary behaviours that distinguish a
one-click log from a manual log:

* **Extraction errors identify the field (Req 17.3).** A ``None`` or
  empty/whitespace title or URL is an *extraction* failure: the log is rejected
  with an :class:`ExtractionError` naming ``"title"`` or ``"url"``, and nothing
  is persisted. The title is checked before the URL, so a log missing both
  reports the title.
* **Invalid rating rejected (Req 17.5).** A submitted rating that is not a
  :class:`~prep_tracker.domain.models.RecallRating` is rejected on the shared
  :meth:`ProblemLogger.create` path with a ``list[ValidationError]`` identifying
  the ``"rating"`` field, and nothing is persisted.
* **Omitted attributes default to empty (Req 17.4).** An omitted difficulty
  becomes the neutral :data:`DEFAULT_DIFFICULTY` (``Medium``) so the create path
  stays valid; ``pattern``/``company``/``notes`` default to ``""`` and
  ``time_taken_minutes`` to ``None``.

Each test builds a real :class:`DataStore` over a fresh per-test SQLite file
(pytest's function-scoped ``tmp_path``) plus a :class:`OneClickLogger`, so every
behaviour is exercised through the genuine extract -> validate -> create ->
persist path -- no mocks. ``DataStore.load_all()`` confirms whether anything was
persisted.

_Requirements: 17.3, 17.4, 17.5_
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import cast

import pytest

from prep_tracker.domain.models import Difficulty, RecallRating
from prep_tracker.domain.validation import ValidationError
from prep_tracker.persistence.store import DataStore
from prep_tracker.services.one_click_log import (
    DEFAULT_DIFFICULTY,
    ExtractionError,
    OneClickLogger,
)

# A fixed creation date. Its exact value matters only to the scheduling
# assertion (next review = today + interval); a constant keeps tests cheap.
_TODAY = date(2024, 1, 1)


@pytest.fixture
def store(tmp_path: Path) -> DataStore:
    """A Data_Store backed by a fresh SQLite file under the per-test tmp dir."""
    return DataStore(tmp_path / "prep.db")


@pytest.fixture
def logger(store: DataStore) -> OneClickLogger:
    """A One-Click logger writing through the per-test :func:`store`."""
    return OneClickLogger(store)


# ---------------------------------------------------------------------------
# Req 17.3 -- extraction errors identify the missing field, persist nothing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("title", [None, "", "   ", "\t\n"])
def test_missing_title_is_extraction_error_on_title_field(
    store: DataStore, logger: OneClickLogger, title: str | None
) -> None:
    """A None/empty/whitespace title is rejected as an ExtractionError("title") (Req 17.3).

    The URL is present and valid, so the *only* thing that could not be
    extracted is the title; the error must name the title and nothing may be
    persisted.
    """
    result = logger.log(
        title=title, url="http://x", rating=RecallRating.Good, today=_TODAY
    )

    assert result.is_err, "a missing/blank title must be rejected"
    assert result.value is None, "a rejected one-click log carries no record"
    assert isinstance(result.error, ExtractionError)
    assert result.error.field == "title"
    assert store.load_all() == [], "an extraction failure must persist nothing"


@pytest.mark.parametrize("url", [None, "", "  "])
def test_missing_url_is_extraction_error_on_url_field(
    store: DataStore, logger: OneClickLogger, url: str | None
) -> None:
    """A None/empty/whitespace URL (with a valid title) is ExtractionError("url") (Req 17.3).

    The title is present and valid, so the URL is the only field that could not
    be extracted; the error must name the URL and nothing may be persisted.
    """
    result = logger.log(
        title="Two Sum", url=url, rating=RecallRating.Good, today=_TODAY
    )

    assert result.is_err, "a missing/blank URL must be rejected"
    assert result.value is None, "a rejected one-click log carries no record"
    assert isinstance(result.error, ExtractionError)
    assert result.error.field == "url"
    assert store.load_all() == [], "an extraction failure must persist nothing"


def test_both_missing_reports_title_first(
    store: DataStore, logger: OneClickLogger
) -> None:
    """When BOTH title and URL are missing, the title error is reported first (Req 17.3).

    The title is checked before the URL, so the field named is ``"title"`` even
    though the URL is also missing.
    """
    result = logger.log(title="", url="", rating=RecallRating.Good, today=_TODAY)

    assert result.is_err
    assert isinstance(result.error, ExtractionError)
    assert result.error.field == "title", "title is checked before url"
    assert store.load_all() == [], "an extraction failure must persist nothing"


# ---------------------------------------------------------------------------
# Req 17.5 -- an invalid rating is rejected on the shared validation path
# ---------------------------------------------------------------------------


def test_invalid_rating_is_rejected_with_rating_validation_error(
    store: DataStore, logger: OneClickLogger
) -> None:
    """A non-RecallRating rating is rejected with a validation error naming "rating" (Req 17.5).

    Title and URL extract cleanly, so the log reaches ``ProblemLogger.create``,
    whose validation rejects the bad rating. The error channel carries a
    ``list[ValidationError]`` (not an ExtractionError) identifying the rating,
    and nothing is persisted. ``cast`` is used to pass a value the type system
    would otherwise forbid -- simulating a malformed rating from the extension.
    """
    result = logger.log(
        title="Two Sum",
        url="http://x",
        rating=cast(RecallRating, "Good"),  # a bare string, not a RecallRating
        today=_TODAY,
    )

    assert result.is_err, "an invalid rating must be rejected"
    assert result.value is None, "a rejected one-click log carries no record"
    assert isinstance(result.error, list), "rating failures arrive as ValidationErrors"
    assert all(isinstance(e, ValidationError) for e in result.error)
    assert any(e.field == "rating" for e in result.error), (
        "the validation error must identify the invalid rating"
    )
    assert store.load_all() == [], "a rejected one-click log must persist nothing"


# ---------------------------------------------------------------------------
# Req 17.4 -- omitted attributes default to an empty value
# ---------------------------------------------------------------------------


def test_omitted_attributes_default_to_empty(
    store: DataStore, logger: OneClickLogger
) -> None:
    """Omitting difficulty/pattern/company/notes/time yields the empty defaults (Req 17.4).

    Only the required title, URL and rating are supplied. The omitted difficulty
    defaults to the neutral :data:`DEFAULT_DIFFICULTY` (``Medium``) so the create
    path stays valid; the omitted text fields are ``""`` and time taken is
    ``None``. The record is created and persisted.
    """
    result = logger.log(
        title="Two Sum", url="http://x", rating=RecallRating.Good, today=_TODAY
    )

    assert result.is_ok, "a one-click log with title, URL and a valid rating must succeed"
    record = result.value
    assert record is not None

    # Omitted difficulty -> the neutral default (Medium).
    assert record.difficulty == DEFAULT_DIFFICULTY
    assert record.difficulty == Difficulty.Medium
    # Omitted text fields are empty; omitted time taken is unset.
    assert record.pattern == ""
    assert record.company == ""
    assert record.notes == ""
    assert record.time_taken_minutes is None
    # The extracted URL is carried onto the record.
    assert record.url == "http://x"

    # Exactly one record was persisted.
    assert len(store.load_all()) == 1, "a successful one-click log persists one record"


# ---------------------------------------------------------------------------
# Success with explicit fields (and the resulting first-success schedule)
# ---------------------------------------------------------------------------


def test_success_with_explicit_fields_persists_and_schedules(
    store: DataStore, logger: OneClickLogger
) -> None:
    """Explicit attributes are carried through, and a Good first success schedules +7.

    All optional attributes are supplied, so the created record must reflect each
    one. Because the rating is ``Good`` on a brand-new record, the SRS engine
    applies the First_Successful_Review ladder: interval 7, ease factor unchanged
    at 2.50, and the next review set seven days after today. The persisted record
    (reloaded from the store) matches the returned one.
    """
    result = logger.log(
        title="Two Sum",
        url="http://x",
        rating=RecallRating.Good,
        difficulty=Difficulty.Hard,
        pattern="DP",
        company="Google",
        notes="n",
        time_taken_minutes=30,
        today=_TODAY,
    )

    assert result.is_ok, "a fully-specified, valid one-click log must succeed"
    record = result.value
    assert record is not None

    # Explicit attributes are carried through verbatim.
    assert record.title == "Two Sum"
    assert record.url == "http://x"
    assert record.difficulty == Difficulty.Hard
    assert record.pattern == "DP"
    assert record.company == "Google"
    assert record.notes == "n"
    assert record.time_taken_minutes == 30
    assert record.most_recent_rating == RecallRating.Good

    # Good first-success schedule: interval 7, ease unchanged, next review +7.
    assert record.interval_days == 7
    assert record.ease_factor == Decimal("2.50")
    assert record.next_review_date == _TODAY + timedelta(days=7)

    # The change is persisted and reloads identically.
    loaded = store.load_all()
    assert len(loaded) == 1
    persisted = loaded[0]
    assert persisted.title == "Two Sum"
    assert persisted.url == "http://x"
    assert persisted.difficulty == Difficulty.Hard
    assert persisted.pattern == "DP"
    assert persisted.company == "Google"
    assert persisted.notes == "n"
    assert persisted.time_taken_minutes == 30
    assert persisted.interval_days == 7
    assert persisted.next_review_date == _TODAY + timedelta(days=7)
