"""Application / service layer.

Orchestrates the pure domain core and the Data_Store: the Problem_Logger
(create/edit), the Review_Queue (due-today and the review action), the Tracker
(list/filter) and the Dashboard service (metric assembly). No business logic
lives here beyond orchestration.
"""

from __future__ import annotations
