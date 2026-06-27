# Implementation Plan: Interview Prep Tracker

## Overview

This plan implements the day-1 core build (Requirements 1-11) following the design's "functional core, imperative shell" architecture in Python 3.11+. Work is sequenced so the pure domain core is built and property-tested first (rounding -> models/enums -> SRS engine -> status -> validation -> dashboard computations), then the SQLite persistence layer with its round-trip property, then the application/service layer that orchestrates the core, then the thin `argparse` CLI, and finally integration/smoke tests. The optional capabilities (Requirements 12-18) are designed as additive modules and appear as clearly-marked optional tasks at the end so they never block the core.

Property-based tests use Hypothesis. Each of the 23 correctness properties from the design is implemented as its own test sub-task, tagged with a comment of the form `# Feature: interview-prep-tracker, Property N: ...` and run at a minimum of 100 iterations (`@settings(max_examples=100)` or higher). Each property test lives in its own test module so failures isolate cleanly and tests can run in parallel.

> **Design decision to confirm before/while implementing Task 2.1 and Task 8.1 — ease factor on the first recorded rating at creation.** The design models creation as `schedule(initial_state(), rating, today)`, so the submitted rating is the first *recorded* rating and its ease-factor adjustment (Req 3.2/3.10/3.11) is applied on top of the initialized 2.5 (Req 1.7). The observable consequence is that the ease factor after creation is not always 2.5 (e.g., Easy -> 2.65, Hard -> 2.35, Again -> 2.30; only Good leaves it at 2.5). If the intent is that the ease factor stays exactly 2.5 until the *second* recorded rating, the engine must special-case creation. This is isolated to one code path; confirm the reading before locking in the SRS unit-test expectations.

## Tasks

- [x] 1. Project foundation and domain models
  - [x] 1.1 Set up project scaffolding and tooling
    - Create the `pyproject.toml` with project metadata and dev dependencies (`hypothesis`, `pytest`), plus tool config (pytest paths, src layout)
    - Create the `src/prep_tracker/` package tree (`domain/`, `persistence/`, `services/`, `__init__.py` files) and the mirrored `tests/` tree (`tests/domain/`, `tests/persistence/`)
    - Establish the fixed-path resolution convention for the SQLite file (resolved once at startup, reused across sessions)
    - _Requirements: 7.1_

  - [x] 1.2 Implement domain enumerations and core data models
    - In `domain/models.py` define the `RecallRating` (Again, Hard, Good, Easy), `Difficulty` (Easy, Medium, Hard), and `Status` (Solved, Needs_Work, Failed) enums
    - Define the `Submission` and `EditFields` input DTOs and the `ProblemRecord`, `ScheduleState`, and `ReviewEvent` dataclasses with the fields and types from the design (including `most_recent_rating`, `ease_factor` as `Decimal`, `time_taken_minutes: int | None`)
    - _Requirements: 1.2, 1.6_

  - [x] 1.3 Implement the rounding module
    - In `domain/rounding.py` implement `round_half_up(value) -> int` using `Decimal.quantize(Decimal("1"), ROUND_HALF_UP)` and `quantize_ease(value) -> Decimal` quantizing to 2 dp with `ROUND_HALF_UP`
    - This isolates the half-up semantics shared by interval growth, percentages, confidence, and readiness rounding
    - _Requirements: 3.7, 3.8, 3.9, 8.3, 9.2, 11.1_

  - [x] 1.4 Write unit tests for rounding boundaries
    - Cover exact-half cases (e.g., 17.5 -> 18, 0.5 -> 1) and ease quantization at multiples of 0.05
    - _Requirements: 3.7, 3.8, 3.9_

  - [x] 1.5 Build shared Hypothesis strategies for domain types
    - In `tests/strategies.py` provide `recall_ratings()`, `difficulties()`, `statuses()`, `ease_factors()` (2-dp decimals in [1.3, ~3.0]), `problem_records()` (titles 1-200 chars incl. Unicode/whitespace, optional empty strings, `None` time taken, dates/timestamps), and `rating_sequences()` for stateful SRS chains
    - Deliberately seed edge cases: EF at the 1.3 floor, interval 1, large intervals stressing half-up rounding, ratings across week/day boundaries
    - _Requirements: 3.12, 3.13_

- [x] 2. Implement the SRS_Engine (scheduling core)
  - [x] 2.1 Implement `schedule()` and `initial_state()` in `domain/srs.py`
    - `initial_state()` returns Ease_Factor 2.5 and Repetition_Count 0 (Req 1.7)
    - `schedule(state, rating, recorded_on)` is pure/deterministic and follows the design's 4-step algorithm: determine interval from the pre-rating ease factor, apply the ease-factor delta only after the interval is fixed, enforce the EF floor (1.3) and interval floor (1) as final computations, then set `next_review_date = recorded_on + interval` days
    - Use `Decimal` for all multiplications so half-up rounding is exact; treat `rating != Again and repetition_count == 0` as a First_Successful_Review using the fixed ladder (Hard 3, Good 7, Easy 14)
    - Honor the "creation = first recorded rating" decision flagged in the Overview
    - _Requirements: 1.7, 1.8, 3.1, 3.2, 3.3, 3.4, 3.5, 3.6, 3.7, 3.8, 3.9, 3.10, 3.11, 3.12, 3.13, 3.14, 3.15_

  - [x] 2.2 Write property test for scheduling determinism and totality
    - **Property 1: Scheduling is deterministic and total**
    - **Validates: Requirements 3.1-3.15**
    - Tag `# Feature: interview-prep-tracker, Property 1: ...`; >= 100 iterations

  - [x] 2.3 Write property test for the "Again" reset
    - **Property 3: "Again" resets the schedule**
    - **Validates: Requirements 3.1**
    - Tag `# Feature: interview-prep-tracker, Property 3: ...`; >= 100 iterations

  - [x] 2.4 Write property test for the first-successful-review ladder
    - **Property 4: First successful review uses the fixed interval ladder and counts the success**
    - **Validates: Requirements 1.8, 3.3, 3.4, 3.5, 3.6**
    - Tag `# Feature: interview-prep-tracker, Property 4: ...`; >= 100 iterations

  - [x] 2.5 Write property test for multiplicative interval growth
    - **Property 5: Later successes grow the interval multiplicatively from the pre-rating ease factor**
    - **Validates: Requirements 3.3, 3.7, 3.8, 3.9, 3.15**
    - Tag `# Feature: interview-prep-tracker, Property 5: ...`; >= 100 iterations

  - [x] 2.6 Write property test for ease-factor adjustment and floor
    - **Property 6: Ease factor adjusts per rating and is then floored**
    - **Validates: Requirements 3.2, 3.10, 3.11, 3.12, 3.15**
    - Tag `# Feature: interview-prep-tracker, Property 6: ...`; >= 100 iterations

  - [x] 2.7 Write property test for next-review-date computation
    - **Property 7: Next review date is the recording date advanced by the resulting interval**
    - **Validates: Requirements 3.14**
    - Tag `# Feature: interview-prep-tracker, Property 7: ...`; >= 100 iterations

  - [x] 2.8 Write stateful property test for scheduling invariants
    - **Property 2: Scheduling invariants always hold**
    - **Validates: Requirements 3.12, 3.13**
    - Use Hypothesis stateful testing over `rating_sequences()`; tag `# Feature: interview-prep-tracker, Property 2: ...`; >= 100 iterations

  - [x] 2.9 Write unit tests for SRS worked examples
    - Pin concrete cases: Good first-success -> 7; Good non-first review of interval 7 at EF 2.5 -> 18 (half-up of 17.5); Again from EF 1.4 -> floored 1.3; creation EF outcomes per the flagged decision
    - _Requirements: 3.4, 3.8, 3.12_

- [x] 3. Implement status derivation and validation (pure)
  - [x] 3.1 Implement `derive_status()` in `domain/status.py`
    - Single source of truth: Again -> Failed, Hard -> Needs_Work, Good|Easy -> Solved
    - _Requirements: 1.9, 5.2_

  - [x] 3.2 Write property test for status consistency
    - **Property 8: Status is always consistent with the most recent rating**
    - **Validates: Requirements 1.9, 5.2**
    - Tag `# Feature: interview-prep-tracker, Property 8: ...`; >= 100 iterations

  - [x] 3.3 Implement `validate_submission()` and `validate_edit()` in `domain/validation.py`
    - Pure functions returning a list of `ValidationError` (empty == valid); trim whitespace before measuring title length (1-200), so whitespace-only titles are rejected; validate difficulty in {Easy, Medium, Hard} and rating in {Again, Hard, Good, Easy}; edit validates title non-empty and difficulty when present
    - _Requirements: 1.3, 1.4, 1.5, 1.10, 2.2, 2.4_

  - [x] 3.4 Write unit tests for validation
    - Cover absent/empty/whitespace title, 200-char boundary, invalid difficulty, missing/invalid rating, and edit-clears-title; assert the offending field is identified
    - _Requirements: 1.3, 1.4, 1.5, 2.2, 2.4_

- [x] 4. Implement Dashboard computations (pure)
  - [x] 4.1 Implement `pattern_coverage()` and `weak_pattern()` in `domain/dashboard.py`
    - Group counts by non-empty Pattern; confidence = half-up-rounded mean of most-recent ratings mapped {Again:0, Hard:33, Good:67, Easy:100}; exclude empty-Pattern records everywhere; weak pattern = lowest confidence with ascending-lexicographic tie-break
    - _Requirements: 8.1, 8.2, 8.3, 8.4, 8.5, 8.6_

  - [x] 4.2 Write property test for pattern confidence
    - **Property 17: Pattern confidence is the bounded rounded mean, excluding empty patterns**
    - **Validates: Requirements 8.1, 8.2, 8.3, 8.6**
    - Tag `# Feature: interview-prep-tracker, Property 17: ...`; >= 100 iterations

  - [x] 4.3 Write property test for weak-pattern selection
    - **Property 18: The weak pattern is the lowest-confidence pattern with lexicographic tie-break**
    - **Validates: Requirements 8.4, 8.5**
    - Tag `# Feature: interview-prep-tracker, Property 18: ...`; >= 100 iterations

  - [x] 4.4 Implement `difficulty_mix()` in `domain/dashboard.py`
    - Counts for Easy/Medium/Hard (0 when none); independently half-up-round each `count/total*100`, then allocate `100 - sum` to the difficulty with the largest count (ties Hard, then Medium, then Easy) so percentages sum to exactly 100
    - _Requirements: 9.1, 9.2, 9.3_

  - [x] 4.5 Write property test for difficulty mix
    - **Property 19: Difficulty counts are exact and the three percentages sum to exactly 100**
    - **Validates: Requirements 9.1, 9.2, 9.3**
    - Tag `# Feature: interview-prep-tracker, Property 19: ...`; >= 100 iterations

  - [x] 4.6 Implement `weekly_volume()` and `study_streak()` in `domain/dashboard.py`
    - `weekly_volume(records, today, tz)` returns exactly 8 Monday-Sunday buckets (in-progress week + 7 preceding), each counting records by local `created_date` (0 when none)
    - `study_streak(active_dates, today)` walks backward from today; 0 if today is not active, else count of consecutive active days; `active_dates` is the union of created dates and review-event dates
    - _Requirements: 10.1, 10.2, 10.3, 10.4, 10.5_

  - [x] 4.7 Write property test for weekly volume
    - **Property 20: Weekly volume is eight correct Monday-anchored buckets**
    - **Validates: Requirements 10.1, 10.5**
    - Tag `# Feature: interview-prep-tracker, Property 20: ...`; >= 100 iterations

  - [x] 4.8 Write property test for study streak
    - **Property 21: The study streak counts consecutive active days ending today**
    - **Validates: Requirements 10.3, 10.4**
    - Tag `# Feature: interview-prep-tracker, Property 21: ...`; >= 100 iterations

  - [x] 4.9 Implement `readiness()` with the focus-here-next callout in `domain/dashboard.py`
    - coverage = mean of per-pattern confidences; difficulty = % of records that are Medium or Hard; volume = min(100, trailing-4-week-count / 40 * 100); `score = round_half_up(0.5*coverage + 0.3*difficulty + 0.2*volume)` with no intermediate rounding
    - focus-here-next = smallest weighted contribution (weight * value), ties resolved coverage, then difficulty, then volume; if coverage is chosen and any Pattern exists, name the weak Pattern instead; no records -> score 0 with empty-state callout
    - _Requirements: 11.1, 11.2, 11.3, 11.4, 11.5, 11.6, 11.7, 11.8, 11.9_

  - [x] 4.10 Write property test for the readiness score
    - **Property 22: Readiness is the bounded half-up-rounded weighted sum of its components**
    - **Validates: Requirements 11.1, 11.2, 11.3, 11.4, 11.5**
    - Tag `# Feature: interview-prep-tracker, Property 22: ...`; >= 100 iterations

  - [x] 4.11 Write property test for the focus-here-next recommendation
    - **Property 23: "Focus here next" names the smallest weighted contribution with the specified tie-break**
    - **Validates: Requirements 11.6, 11.7, 11.8**
    - Tag `# Feature: interview-prep-tracker, Property 23: ...`; >= 100 iterations

  - [x] 4.12 Write unit tests for dashboard empty states
    - Empty pattern coverage (8.7), no-record difficulty mix (9.4), no-record readiness 0 with empty callout (11.9)
    - _Requirements: 8.7, 9.4, 11.9_

- [x] 5. Checkpoint - pure domain core
  - Ensure all tests pass, ask the user if questions arise.

- [x] 6. Implement the Data_Store (SQLite persistence)
  - [x] 6.1 Implement the schema in `persistence/schema.py`
    - DDL for `problems` and `review_events` tables and indexes per the design (CHECK constraints on enum columns, `interval_days >= 1`, `repetition_count >= 0`); `CREATE TABLE IF NOT EXISTS` so the schema is created on first connect
    - _Requirements: 7.2_

  - [x] 6.2 Implement `DataStore` in `persistence/store.py`
    - Constructor takes the fixed db path and creates file + schema if absent; implement `insert`, `update`, `get`, `load_all`, `append_review_event`, `activity_dates`
    - Serialize per the round-trip contract (enums by name; dates/timestamps as ISO local text; `ease_factor` as `REAL` compared at 2 dp; `time_taken_minutes`/`last_reviewed_at` nullable); writes run in one transaction and commit before returning success, raising `StoreWriteError` with state intact on failure; `load_all` raises `StoreLoadError` on unreadable/invalid db
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.6, 7.7, 7.8, 7.9_

  - [x] 6.3 Write property test for the persist-then-load round-trip
    - **Property 9: Persist-then-load round-trip preserves a Problem_Record**
    - **Validates: Requirements 7.6, 7.7, 7.8**
    - Run against a temporary SQLite file using `problem_records()`; tag `# Feature: interview-prep-tracker, Property 9: ...`; >= 100 iterations

  - [x] 6.4 Write integration/smoke tests for the store boundary
    - Against a real temp SQLite file: schema/file auto-creation at the fixed path (7.1, 7.2); write-then-reopen and full reload (7.3, 7.4); write to a read-only db raises `StoreWriteError` and preserves state (7.5); corrupt/non-db file raises `StoreLoadError` on load (7.9)
    - _Requirements: 7.1, 7.2, 7.3, 7.4, 7.5, 7.9_

- [x] 7. Checkpoint - persistence
  - Ensure all tests pass, ask the user if questions arise.

- [x] 8. Implement the Problem_Logger service
  - [x] 8.1 Implement `ProblemLogger.create()` in `services/problem_logger.py`
    - Validate the submission; on success initialize SRS state, call `schedule()` with the first rating, derive status, set defaults for omitted optional fields (empty string; time taken stays unset), persist via the store, and return the created record as a `Result`
    - _Requirements: 1.1, 1.6, 1.7, 1.8, 1.9, 1.10_

  - [x] 8.2 Write property test for create rejection
    - **Property 10: Invalid submissions never create a record**
    - **Validates: Requirements 1.3, 1.4, 1.5, 1.10**
    - Assert the offending field is identified and the stored record set is unchanged; tag `# Feature: interview-prep-tracker, Property 10: ...`; >= 100 iterations

  - [x] 8.3 Implement `ProblemLogger.edit()` in `services/problem_logger.py`
    - Validate the edit; persist only non-scheduling attributes while preserving Status, Ease_Factor, Interval, Repetition_Count, and Next_Review_Date; return `NotFoundError` for a missing record; leave the stored record unchanged on rejection
    - _Requirements: 2.1, 2.3, 2.5_

  - [x] 8.4 Write property test for edit invariants
    - **Property 11: Editing metadata preserves scheduling state, and invalid edits change nothing**
    - **Validates: Requirements 2.1, 2.2, 2.3, 2.4**
    - Tag `# Feature: interview-prep-tracker, Property 11: ...`; >= 100 iterations

  - [x] 8.5 Write unit tests for logger edge cases
    - Omitted optional fields default to empty/unset (1.6); editing a non-existent record returns not-found (2.5)
    - _Requirements: 1.6, 2.5_

- [x] 9. Implement the Review_Queue service
  - [x] 9.1 Implement `ReviewQueue.due_today()` in `services/review_queue.py`
    - Return records with `next_review_date <= today`, ordered by (next_review_date, title); include the due count; empty-queue indication when none; include the weak-Pattern practice suggestion when one exists (reusing `weak_pattern()`), omit it otherwise
    - _Requirements: 4.1, 4.2, 4.3, 4.4, 4.5, 4.6, 4.7_

  - [x] 9.2 Write property test for the due set and count
    - **Property 12: The due set is exactly the records due on or before today, and the count matches**
    - **Validates: Requirements 4.1, 4.2, 4.4**
    - Tag `# Feature: interview-prep-tracker, Property 12: ...`; >= 100 iterations

  - [x] 9.3 Write property test for queue ordering
    - **Property 13: The due set is ordered by next review date then title**
    - **Validates: Requirements 4.3**
    - Tag `# Feature: interview-prep-tracker, Property 13: ...`; >= 100 iterations

  - [x] 9.4 Write property test for the weak-pattern suggestion
    - **Property 14: The weak-pattern suggestion appears exactly when a weak pattern exists**
    - **Validates: Requirements 4.6, 4.7**
    - Tag `# Feature: interview-prep-tracker, Property 14: ...`; >= 100 iterations

  - [x] 9.5 Implement `ReviewQueue.review()` in `services/review_queue.py`
    - Validate the rating; reject a non-due record with `NotDueError` leaving it unchanged; otherwise reschedule via `schedule()`, derive status, record the review timestamp, persist the record, append a `review_event`, and drop it from today's due set
    - _Requirements: 5.1, 5.2, 5.3, 5.4, 5.5, 5.6, 5.7_

  - [x] 9.6 Write property test that a reviewed problem leaves the queue
    - **Property 15: A reviewed problem leaves today's queue**
    - **Validates: Requirements 5.5**
    - Tag `# Feature: interview-prep-tracker, Property 15: ...`; >= 100 iterations

  - [x] 9.7 Write unit tests for review edge cases
    - Invalid rating rejected (5.6); review of a non-due record rejected and unchanged (5.7); empty-queue indication (4.5)
    - _Requirements: 4.5, 5.6, 5.7_

- [x] 10. Implement the Tracker (list/filter) service
  - [x] 10.1 Implement `Tracker.list()` in `services/tracker.py`
    - No active filter returns all records; Pattern and company matched case-insensitively; Difficulty and Status matched exactly; multiple active filters combine as AND; empty-result indication when nothing matches
    - _Requirements: 6.1, 6.2, 6.3, 6.4, 6.5, 6.6, 6.7_

  - [x] 10.2 Write property test for filtering
    - **Property 16: Filtering is sound and complete under the AND of active filters**
    - **Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5, 6.6**
    - Tag `# Feature: interview-prep-tracker, Property 16: ...`; >= 100 iterations

  - [x] 10.3 Write unit test for the empty-result indication
    - At least one active filter with no matches returns the empty-result indication
    - _Requirements: 6.7_

- [x] 11. Implement the Dashboard service
  - [x] 11.1 Implement `DashboardService` in `services/dashboard_service.py`
    - Load all records and activity dates from the store and assemble a single `DashboardView` (coverage, difficulty mix, weekly volume, streak, readiness) by calling the pure `domain/dashboard.py` functions; no computation lives here
    - _Requirements: 8.1, 9.1, 10.1, 10.3, 11.1_

  - [x] 11.2 Write a unit/integration test for dashboard assembly
    - Seed a small record set in a temp store and assert the assembled view wires each metric through to the pure functions
    - _Requirements: 8.1, 9.1, 10.1, 11.1_

- [x] 12. Checkpoint - application services
  - Ensure all tests pass, ask the user if questions arise.

- [x] 13. Implement the CLI and application wiring
  - [x] 13.1 Implement application wiring in `app.py`
    - Resolve the fixed db path and current `today`/`now`/`tz` once from the system clock, construct the `DataStore` and service objects, and pass the clock values down so the core stays clock-free
    - _Requirements: 7.1_

  - [x] 13.2 Implement the `argparse` CLI in `cli.py`
    - Dispatch the verbs `log`, `edit`, `queue`, `review`, `list`, `dashboard` to the service layer and render results (including validation errors and empty-state indications) as text
    - _Requirements: 1.1, 2.1, 4.1, 5.1, 6.1, 8.1, 9.1, 10.1, 11.1_

  - [x] 13.3 Write integration/smoke tests for the CLI
    - Drive the CLI dispatch functions (not a live process) against a temp db to exercise log -> queue -> review -> list -> dashboard end-to-end through the service layer
    - _Requirements: 1.1, 4.1, 5.1, 6.1, 7.4_

- [x] 14. Final checkpoint - core build complete
  - Ensure all tests pass, ask the user if questions arise.

---

## Optional Capabilities (Requirements 12-18)

These tasks are lower-priority and are built only if time remains after the core (Tasks 1-14). They are designed as additive tables and service modules and do not modify core domain logic.

- [x] 15. (Optional) System-Design Topic Checklist
  - [x] 15.1 Add the `system_design_topics` table and model
    - Extend `persistence/schema.py` with the additive table and add a topic model; confidence defaults to 0, constrained to 0-5
    - _Requirements: 12.1, 12.2, 12.3_

  - [x] 15.2 Implement the system-design topic service
    - Add (name required), set confidence (whole number 0-5), and list topics with name + confidence; reject missing/whitespace name and case-insensitive duplicate name; reject out-of-range confidence
    - _Requirements: 12.1, 12.2, 12.3, 12.4, 12.5, 12.6, 12.7_

  - [x] 15.3 Write property test for topic name uniqueness
    - For any sequence of additions, no two stored topics share a case-insensitive, trimmed name
    - Tag `# Feature: interview-prep-tracker, Optional Property (12.6): ...`; >= 100 iterations
    - _Requirements: 12.6_

  - [x] 15.4 Write unit tests for confidence range validation
    - Accept 0-5; reject negatives, > 5, and non-whole values
    - _Requirements: 12.3, 12.7_

  - [x] 15.5 Wire a CLI verb for the system-design checklist
    - Add an `sd` (system-design) verb dispatching to the topic service
    - _Requirements: 12.4_

- [x] 16. (Optional) STAR Story Bank
  - [x] 16.1 Add the `star_stories` table and model
    - Extend `persistence/schema.py` with the additive table and add a STAR story model
    - _Requirements: 13.1_

  - [x] 16.2 Implement the STAR story service
    - Add a story (title + competency required), query stories by competency (case-insensitive), and identify Expected_Competencies with no matching story as behavioral gaps
    - _Requirements: 13.1, 13.2, 13.3, 13.4, 13.5_

  - [x] 16.3 Write unit tests for STAR validation and gap detection
    - Reject missing title and missing competency; verify case-insensitive matching and gap identification
    - _Requirements: 13.2, 13.3, 13.4, 13.5_

  - [x] 16.4 Wire a CLI verb for the STAR story bank
    - Add a `star` verb dispatching to the story service
    - _Requirements: 13.2_

- [x] 17. (Optional) Company-Specific View
  - [x] 17.1 Implement the company view function
    - In a new `services/company_view.py`, return records whose company matches (case-insensitive) plus per-Pattern counts limited to that company; empty-result indication when none match
    - _Requirements: 14.1, 14.2, 14.3_

  - [x] 17.2 Write unit tests for the company view
    - Case-insensitive matching, per-Pattern grouping, and empty-result indication
    - _Requirements: 14.1, 14.2, 14.3_

  - [x] 17.3 Wire a CLI verb for the company view
    - Add a `company` verb dispatching to the company view
    - _Requirements: 14.1_

- [x] 18. (Optional) Weakness Report
  - [x] 18.1 Implement the weakness report function
    - In a new `services/weakness_report.py`, compute per-Pattern failure rate (most-recent rating Again / total, as a whole 0-100) and order Patterns by failure rate desc, then total count desc, then name asc; empty indication when no records
    - _Requirements: 15.1, 15.2, 15.3_

  - [x] 18.2 Write property test for weakness-report ordering
    - For any record set, the reported order respects failure-rate desc, then count desc, then name asc
    - Tag `# Feature: interview-prep-tracker, Optional Property (15.2): ...`; >= 100 iterations
    - _Requirements: 15.2_

  - [x] 18.3 Wire a CLI verb for the weakness report
    - Add a `weakness` verb dispatching to the report
    - _Requirements: 15.2_

- [x] 19. (Optional) Solution Snippets During Review
  - [x] 19.1 Implement notes reveal during review
    - In `services/review_queue.py`, keep notes hidden when opening a record for review, reveal stored notes on request, and show an empty-notes indication when notes are empty
    - _Requirements: 16.1, 16.2, 16.3_

  - [x] 19.2 Write unit tests for the reveal behavior
    - Hidden by default, revealed on request, empty-notes indication for empty notes
    - _Requirements: 16.1, 16.2, 16.3_

  - [x] 19.3 Wire the reveal action into the CLI review flow
    - Add a reveal flag/sub-command to the `review` verb
    - _Requirements: 16.2_

- [x] 20. (Optional) Browser Extension One-Click Log
  - [x] 20.1 Implement the one-click log entry point
    - In a new `services/one_click_log.py`, accept a pre-filled title and URL plus a submitted rating, reuse `ProblemLogger.create()` with omitted attributes defaulting to empty, and reject when title or URL cannot be extracted (identifying which) or the rating is invalid
    - _Requirements: 17.1, 17.2, 17.3, 17.4, 17.5_

  - [x] 20.2 Write unit tests for one-click extraction and validation
    - Missing title/URL extraction errors identify the field; invalid rating rejected; omitted attributes default to empty
    - _Requirements: 17.3, 17.4, 17.5_

- [x] 21. (Optional) Time-Tracking Import
  - [x] 21.1 Add the `imported_sessions` table and model
    - Extend `persistence/schema.py` with the additive table (date, whole-minute duration 0-1440, unique `source_key` for dedupe) and add a session model
    - _Requirements: 18.1_

  - [x] 21.2 Implement the import service
    - Persist each valid session (date + whole minutes); reject entries with missing/invalid date or out-of-range duration and identify them; return an error preserving prior data when the source is unavailable; re-import is idempotent via `source_key`
    - _Requirements: 18.1, 18.3, 18.4, 18.5_

  - [x] 21.3 Extend study-streak activity dates with session dates
    - Update `DashboardService` to union imported session dates (including zero-duration sessions) into the `active_dates` passed to `study_streak()`; the pure streak function is unchanged
    - _Requirements: 18.2_

  - [x] 21.4 Write property test for import idempotence
    - Re-importing already-imported session data records no duplicates
    - Tag `# Feature: interview-prep-tracker, Optional Property (18.5): ...`; >= 100 iterations
    - _Requirements: 18.5_

  - [x] 21.5 Write unit tests for entry validation and source unavailability
    - Reject invalid date / out-of-range duration with identification; source-unavailable returns an error and preserves prior data
    - _Requirements: 18.3, 18.4_

## Notes

- Tasks marked with `*` are optional sub-tasks (tests) and can be skipped for a faster MVP; core implementation sub-tasks are never marked optional.
- Top-level Tasks 15-21 are the optional Requirements 12-18 capabilities; build them only after the core (Tasks 1-14) is complete and passing.
- Each task references specific sub-requirements for traceability, and each builds on prior tasks so there is no orphaned code (the CLI in Task 13 wires the services from Tasks 8-11, which orchestrate the domain core from Tasks 1-4 and the store from Task 6).
- All 23 design correctness properties are covered by property-based tests (Properties 1-8 SRS/status, 9 persistence, 10-11 logger, 12-15 review queue, 16 filtering, 17-23 dashboard); each runs at >= 100 Hypothesis iterations and carries its `# Feature: interview-prep-tracker, Property N: ...` tag.
- Property-based tests verify universal correctness; unit tests pin worked examples and the empty/edge states the properties intentionally exclude; integration/smoke tests cover the SQLite and CLI I/O boundary.
- Confirm the flagged "ease factor on first recorded rating at creation" decision (see Overview) before finalizing the SRS unit-test expectations in Task 2.9 and the create behavior in Task 8.1.

## Task Dependency Graph

```json
{
  "waves": [
    { "id": 0, "tasks": ["1.1"] },
    { "id": 1, "tasks": ["1.2", "1.3"] },
    { "id": 2, "tasks": ["1.4", "1.5", "2.1", "3.1", "3.3", "4.1", "6.1"] },
    { "id": 3, "tasks": ["2.2", "2.3", "2.4", "2.5", "2.6", "2.7", "2.8", "2.9", "3.2", "3.4", "4.2", "4.3", "4.4", "6.2"] },
    { "id": 4, "tasks": ["4.5", "4.6", "6.3", "6.4", "8.1", "10.1"] },
    { "id": 5, "tasks": ["4.7", "4.8", "4.9", "8.2", "8.3", "9.1", "10.2", "10.3"] },
    { "id": 6, "tasks": ["4.10", "4.11", "4.12", "8.4", "8.5", "9.2", "9.3", "9.4", "9.5", "11.1"] },
    { "id": 7, "tasks": ["9.6", "9.7", "11.2", "13.1"] },
    { "id": 8, "tasks": ["13.2"] },
    { "id": 9, "tasks": ["13.3", "15.1", "17.1", "18.1", "20.1"] },
    { "id": 10, "tasks": ["15.2", "16.1", "17.2", "18.2", "20.2"] },
    { "id": 11, "tasks": ["15.3", "15.4", "16.2", "19.1", "21.1"] },
    { "id": 12, "tasks": ["15.5", "16.3", "19.2", "21.2"] },
    { "id": 13, "tasks": ["16.4", "21.3", "21.4", "21.5"] },
    { "id": 14, "tasks": ["17.3"] },
    { "id": 15, "tasks": ["18.3"] },
    { "id": 16, "tasks": ["19.3"] }
  ]
}
```
