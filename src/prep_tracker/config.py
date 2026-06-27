"""Application configuration: fixed-path resolution for the SQLite database.

Requirement 7.1 mandates that every Problem_Record is persisted in a SQLite
database located at a *fixed* file path that remains identical across every
application session. This module is the single source of truth for that path.

Resolution convention
----------------------
The path is *resolved once at startup* (by the application wiring in
``app.py``) and the resolved value is then threaded through the rest of the
process and reused on every subsequent session. Because resolution is
deterministic for a given environment, ``default_db_path()`` yields the same
location every time it is called -- the "resolve once, reuse across sessions"
guarantee of Requirement 7.1.

The location follows the XDG Base Directory convention for application data:

* If the ``PREP_TRACKER_DB`` environment variable is set, its value is used
  verbatim (after user-home expansion). This is primarily for tests and for
  running against a throwaway database.
* Otherwise the database lives under ``$XDG_DATA_HOME`` when that variable is
  set, falling back to ``~/.local/share``, inside a ``prep_tracker``
  subdirectory.

This module performs **no I/O**: it only computes a path. Creating the parent
directory and the database file/schema on first connect is the Data_Store's
responsibility (Requirement 7.2).
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

#: Name of the application's data subdirectory.
APP_DIR_NAME: Final[str] = "prep_tracker"

#: Name of the SQLite database file within the data directory.
DB_FILE_NAME: Final[str] = "prep_tracker.db"

#: Environment variable that, when set, overrides the resolved database path.
DB_PATH_ENV_VAR: Final[str] = "PREP_TRACKER_DB"

#: Environment variable consulted for the XDG data home base directory.
XDG_DATA_HOME_ENV_VAR: Final[str] = "XDG_DATA_HOME"


def data_dir() -> Path:
    """Return the fixed directory that holds the application's data.

    Honors ``$XDG_DATA_HOME`` when set, otherwise falls back to
    ``~/.local/share``. The returned path is not created here.
    """
    xdg_data_home = os.environ.get(XDG_DATA_HOME_ENV_VAR)
    base = Path(xdg_data_home) if xdg_data_home else Path.home() / ".local" / "share"
    return base / APP_DIR_NAME


def default_db_path() -> Path:
    """Resolve the fixed SQLite database path (Requirement 7.1).

    An explicit override via ``$PREP_TRACKER_DB`` takes precedence; otherwise
    the path is ``<data_dir>/prep_tracker.db``. Resolution is deterministic for
    a given environment, so calling this at startup yields the same path on
    every session.
    """
    override = os.environ.get(DB_PATH_ENV_VAR)
    if override:
        return Path(override).expanduser()
    return data_dir() / DB_FILE_NAME
