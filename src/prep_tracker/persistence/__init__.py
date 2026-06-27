"""Persistence layer: the SQLite Data_Store adapter.

Wraps a local SQLite database at a fixed path (Requirement 7). Holds the schema
DDL and the store that serializes ``ProblemRecord`` and ``ReviewEvent`` values
to and from SQLite.
"""

from __future__ import annotations
