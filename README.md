# Interview Prep Tracker

A local, single-user application for technical interview preparation. Log every
problem you attempt, let a spaced-repetition scheduler decide when to review it
again, work the due-today queue, and watch a readiness dashboard answer two
questions: *what should I work on right now?* and *am I getting more ready?*

This repository contains the **day-1 core build** (Requirements 1-11): problem
logging, the spaced-repetition scheduling engine, the due-today review queue,
the review action, list/filter, local SQLite persistence, and the readiness
dashboard.

## Requirements

- Python 3.11 or newer
- No third-party **runtime** dependencies — the app uses only the standard
  library (`sqlite3`, `decimal`, `argparse`). `hypothesis` and `pytest` are
  used for development and testing only.

## Project layout

```
src/prep_tracker/
  domain/        # pure, deterministic core: models, rounding, SRS, status, validation, dashboard
  persistence/   # SQLite adapter (schema + store)
  services/      # application layer: problem logger, review queue, tracker, dashboard service
  config.py      # fixed database-path resolution (Requirement 7.1)
  app.py         # wiring / dependency construction
  cli.py         # argparse entry point
tests/
  domain/        # unit + property tests for the pure core
  persistence/   # round-trip + boundary tests for the store
```

The architecture follows a *functional core, imperative shell* split: all
scheduling and scoring logic lives in pure functions under `domain/`, while
persistence and the CLI are thin I/O adapters around that core.

## Data location

All data is stored locally in a single SQLite file at a fixed path that stays
the same across sessions (Requirement 7.1). By default the database lives under
the platform data directory:

- `$XDG_DATA_HOME/prep_tracker/prep_tracker.db` when `XDG_DATA_HOME` is set
- otherwise `~/.local/share/prep_tracker/prep_tracker.db`

Set the `PREP_TRACKER_DB` environment variable to override the path (useful for
tests or for running against a throwaway database).

## Development setup

A virtual environment is recommended:

```bash
python -m venv .venv
source .venv/bin/activate           # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

## Running the tests

```bash
pytest
```

`pytest` is configured in `pyproject.toml` to put `src/` on the import path and
to collect tests from `tests/`, so it runs from the repository root with no
extra setup. Property-based tests use [Hypothesis](https://hypothesis.readthedocs.io/).
