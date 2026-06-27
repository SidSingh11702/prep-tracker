"""Domain layer: pure, deterministic logic with no I/O.

Contains the scheduling engine, status derivation, validation, rounding
helpers, dashboard computations, and the core data models. Nothing here touches
the database, the clock, or the screen -- values go in, values come out.
"""

from __future__ import annotations
