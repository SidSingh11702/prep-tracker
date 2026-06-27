"""Interview Prep Tracker.

A local, single-user spaced-repetition tracker for technical interview
preparation. The package is organized as a *functional core, imperative shell*:

* :mod:`prep_tracker.domain` -- pure, deterministic logic (no I/O).
* :mod:`prep_tracker.persistence` -- SQLite adapter.
* :mod:`prep_tracker.services` -- application/orchestration layer.
* :mod:`prep_tracker.config` -- fixed database-path resolution (Req 7.1).
* :mod:`prep_tracker.app` / :mod:`prep_tracker.cli` -- wiring and CLI entry point.
"""

from __future__ import annotations

__version__ = "0.1.0"
