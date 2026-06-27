"""Service-boundary ``Result`` type.

A small, dependency-free generic that the application/service layer uses to
return either a success value or a failure as a *value* rather than raising.
This keeps expected, business-rule outcomes (validation failures, not-found,
not-due) on an explicit channel the caller must handle, in line with design.md
("Error Handling" -> "Validation and domain errors (expected, returned as
values)").

The design sketches the type as ``Result = Ok[T] | Err[E]`` and writes the
service interfaces with two type parameters, e.g.
``Result[ProblemRecord, list[ValidationError]]`` (``ProblemLogger.create``) and
``Result[ProblemRecord, Error]`` (``ProblemLogger.edit`` / ``ReviewQueue.review``).
This module realizes that as a single generic dataclass ``Result[T, E]`` so the
same type subscripts cleanly at every call site and is shared by all three
service methods (no duplicate Result types across services).

Contract: a ``Result`` is *Ok* exactly when ``error is None`` and *Err* exactly
when ``error is not None``. The :meth:`Result.ok` / :meth:`Result.err`
constructors are the only intended way to build one and they uphold this
invariant; success values for the service methods are always non-``None`` and
error payloads are always non-``None``, so the discriminator is unambiguous.

This module performs no I/O.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Generic, TypeVar

__all__ = ["Result"]

T = TypeVar("T")
E = TypeVar("E")


@dataclass(frozen=True)
class Result(Generic[T, E]):
    """A success value (``value``) or a failure payload (``error``).

    Exactly one side is populated: an Ok result carries ``value`` and a ``None``
    ``error``; an Err result carries ``error`` and a ``None`` ``value``. Build
    instances with :meth:`ok` / :meth:`err` rather than the raw constructor so
    the Ok/Err discriminator (``error is None``) is always consistent. Frozen so
    a returned result is an immutable value object.

    Attributes:
        value: The success payload, or ``None`` on failure.
        error: The failure payload (e.g. ``list[ValidationError]`` or a typed
            domain error), or ``None`` on success.
    """

    value: T | None = None
    error: E | None = None

    @classmethod
    def ok(cls, value: T) -> "Result[T, E]":
        """Build a successful result wrapping ``value`` (with no error)."""
        return cls(value=value, error=None)

    @classmethod
    def err(cls, error: E) -> "Result[T, E]":
        """Build a failed result wrapping ``error`` (with no value)."""
        return cls(value=None, error=error)

    @property
    def is_ok(self) -> bool:
        """``True`` when this is a success (i.e. no error is present)."""
        return self.error is None

    @property
    def is_err(self) -> bool:
        """``True`` when this is a failure (i.e. an error is present)."""
        return self.error is not None
