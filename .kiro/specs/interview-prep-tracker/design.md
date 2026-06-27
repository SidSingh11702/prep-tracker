# Design Document

## Overview

The Interview Prep Tracker is a local, single-user application that runs the daily preparation loop: log a problem and how it went, let a spaced-repetition scheduler set the next review date, work the due-today queue, and watch the readiness dashboard update. This document describes the technical design for the **day-1 core build** (Requirements 1-11) and establishes the seams that let the **optional capabilities** (Requirements 12-18) be added later without reworking the core.

The design is organized around one central insight from the requirements: the scheduling and dashboard logic are **pure, deterministic computations** over the stored data, while persistence and presentation are thin I/O shells around that core. This "functional core, imperative shell" split is what makes the system precisely specifiable and, critically, property-testable. The `SRS_Engine` and the `Dashboard` computations never touch the database, the clock, or the screen; they take values in and return values out.

### Technology Stack

The workspace is greenfield, so the stack is chosen to maximize simplicity, testability, and fidelity to the precise arithmetic the requirements demand.

| Concern | Choice | Rationale |
|---|---|---|
| Language | **Python 3.11+** | Batteries-included standard library covers SQLite and exact decimal arithmetic with zero third-party runtime dependencies. Reads cleanly for a single-developer project. |
| Persistence | **`sqlite3` (standard library)** | Requirement 7 mandates local SQLite at a fixed path. The stdlib driver needs no install, creates the file/schema on first connect, and supports transactional writes. |
| Exact arithmetic | **`decimal` (standard library)** | The interval/percentage rounding rules say "exact halves rounded up" (`ROUND_HALF_UP`). Python's built-in `round()` uses banker's rounding (half-to-even) and would be **wrong** here. `Decimal.quantize(..., ROUND_HALF_UP)` gives the required semantics. |
| Property-based testing | **[Hypothesis](https://hypothesis.readthedocs.io/en/latest/)** | The de-facto PBT library for Python. Generates hundreds of inputs per property and shrinks failures to minimal counterexamples. Its [stateful testing](https://hypothesis.readthedocs.io/en/latest/stateful.html) mode models sequences of SRS reviews. |
| Test runner | **pytest** | Standard, integrates with Hypothesis, minimal ceremony. |
| CLI | **`argparse` (standard library)** | A simple verb-based CLI (`log`, `review`, `queue`, `list`, `dashboard`) is enough for a single-user tool; no framework needed. The presentation layer is deliberately thin so a future GUI or browser extension (Req 17) can reuse the same service layer. |

Design decision: **Python over TypeScript/Node.** A browser-extension front end (optional Req 17) would favor JS/TS, but that requirement is explicitly lower-priority, and even then the extension would only need to call into a logging service over a small boundary. The core value is a correct, deterministic scheduling/scoring engine with a strong property-test story, and Python + Hypothesis + `decimal` is the cleanest fit for that. The extension can later talk to the same logic via a thin local HTTP shim or a packaged CLI.

### Design Principles

1. **Functional core, imperative shell.** All scheduling and scoring logic lives in pure functions/modules with no I/O. The database and CLI are adapters around that core.
2. **Determinism by injection.** "Today", the current timestamp, and the time zone are passed *into* the pure functions, never read from the global clock inside them. This makes every computation reproducible and testable.
3. **Validation at the boundary.** Submissions are validated before any `Problem_Record` is created or mutated; invalid input never reaches the store.
4. **One source of truth for derived values.** `Status` is always derived from the most recent `Recall_Rating` through a single function, so it can never drift out of sync.
5. **Separable optional modules.** Optional capabilities are designed as additive tables and additive service modules that depend on the core, never the reverse.

## Architecture

The system is a four-layer architecture. Dependencies point downward only; the domain layer at the bottom depends on nothing else in the system.

```mermaid
graph TD
    subgraph Presentation
        CLI["CLI (argparse)<br/>log · review · queue · list · dashboard"]
    end
    subgraph Application["Application / Service Layer"]
        PL["Problem_Logger<br/>create / edit"]
        RQ["Review_Queue<br/>due-today · review action"]
        TR["Tracker<br/>list / filter"]
        DASH["Dashboard Service<br/>assemble metrics"]
    end
    subgraph Domain["Domain Layer (pure, no I/O)"]
        SRS["SRS_Engine<br/>schedule()"]
        STAT["Status derivation"]
        VAL["Validation"]
        CALC["Dashboard computations<br/>coverage · difficulty · volume · streak · readiness"]
        RND["Rounding (ROUND_HALF_UP)"]
        MOD["Domain models<br/>ProblemRecord · ScheduleState · enums"]
    end
    subgraph Persistence
        DS["Data_Store<br/>SQLite adapter"]
        DB[("SQLite file<br/>fixed path")]
    end

    CLI --> PL & RQ & TR & DASH
    PL --> VAL & SRS & STAT & DS
    RQ --> SRS & STAT & CALC & DS
    TR --> DS
    DASH --> CALC & DS
    SRS --> RND & MOD
    CALC --> RND & MOD
    DS --> DB
    DS --> MOD
```

### Daily Loop (sequence)

```mermaid
sequenceDiagram
    actor User
    participant CLI
    participant PL as Problem_Logger
    participant SRS as SRS_Engine
    participant DS as Data_Store
    participant RQ as Review_Queue
    participant DASH as Dashboard

    User->>CLI: log "Two Sum" --rating Good
    CLI->>PL: create(submission)
    PL->>PL: validate(submission)
    PL->>SRS: schedule(initial_state, Good, today)
    SRS-->>PL: ScheduleState(EF, interval, reps, next_review)
    PL->>DS: insert(ProblemRecord)
    DS-->>PL: persisted record (id)
    PL-->>User: created

    User->>CLI: queue
    CLI->>RQ: due_today(today)
    RQ->>DS: load_all()
    RQ->>DASH: weak_pattern(records)
    RQ-->>User: ordered due list + count + weak-pattern hint

    User->>CLI: review <id> --rating Again
    CLI->>RQ: review(id, Again, now)
    RQ->>SRS: schedule(current_state, Again, today)
    RQ->>DS: update(record) + append review_event
    RQ-->>User: rescheduled, removed from queue
```

### Project Structure

```
interview-prep-tracker/
├── pyproject.toml                 # project metadata, deps (hypothesis, pytest), tool config
├── README.md
├── src/
│   └── prep_tracker/
│       ├── __init__.py
│       ├── domain/                # pure, no I/O
│       │   ├── models.py          # ProblemRecord, ScheduleState, enums, Submission
│       │   ├── rounding.py        # round_half_up helpers
│       │   ├── srs.py             # SRS_Engine.schedule()
│       │   ├── status.py          # derive_status()
│       │   ├── validation.py      # validate_submission(), validate_edit()
│       │   └── dashboard.py       # coverage/difficulty/volume/streak/readiness
│       ├── persistence/
│       │   ├── schema.py          # DDL, migrations
│       │   └── store.py           # Data_Store (SQLite adapter)
│       ├── services/
│       │   ├── problem_logger.py  # Problem_Logger
│       │   ├── review_queue.py    # Review_Queue
│       │   ├── tracker.py         # list/filter
│       │   └── dashboard_service.py
│       ├── app.py                 # wiring / dependency construction
│       └── cli.py                 # argparse entry point
└── tests/
    ├── domain/                    # unit + property tests for pure core
    │   ├── test_srs_properties.py
    │   ├── test_dashboard_properties.py
    │   └── ...
    ├── persistence/
    │   └── test_store_roundtrip.py
    ├── strategies.py              # Hypothesis generators for domain types
    └── ...
```

### Extensibility for Optional Requirements (12-18)

The optional capabilities are designed as **additive** modules so the core build is never blocked:

- **Req 12 (System-design checklist)**, **Req 13 (STAR stories)**, **Req 18 (time import)** become new tables (`system_design_topics`, `star_stories`, `imported_sessions`) plus new service modules. Only one core touch-point exists: the `Study_Streak` computation (Req 10.3) accepts a set of "active dates," so Req 18 can contribute session dates by extending that set — the streak function does not change.
- **Req 14 (company view)** and **Req 15 (weakness report)** are read-only views built from the same `ProblemRecord` set and the existing `Tracker`/`Dashboard` pure functions; they add reporting functions, not schema.
- **Req 16 (notes reveal during review)** is a presentation-layer concern over data already stored on `ProblemRecord.notes`.
- **Req 17 (browser extension)** reuses `Problem_Logger.create()` unchanged; the extension is another caller of the same service boundary.

## Components and Interfaces

### Domain: SRS_Engine (`domain/srs.py`)

The heart of the system. A single pure function computes the new scheduling state from the prior state, a rating, and the date the rating is recorded. It performs **no I/O** and reads **no clock**.

```python
@dataclass(frozen=True)
class ScheduleState:
    ease_factor: Decimal      # quantized to 2 dp; default 2.5, floor 1.3
    interval_days: int        # >= 1
    repetition_count: int     # >= 0; consecutive non-Again successes
    next_review_date: date

def initial_state() -> ScheduleState:
    """Ease_Factor = 2.5, Repetition_Count = 0 (Req 1.7). Interval/next_review
    are not meaningful until the first rating is applied via schedule()."""

def schedule(state: ScheduleState, rating: RecallRating, recorded_on: date) -> ScheduleState:
    """Compute the next ScheduleState. Used for both creation (Req 1.8) and
    review (Req 5.1). Pure and deterministic."""
```

**Algorithm (exact, per Requirement 3, honoring the order-of-operations rule 3.15):**

Let the pre-rating state be `(EF0, I0, R0)`. A success on this review is a **First_Successful_Review** exactly when `rating != Again and R0 == 0` (repetition count is 0 on creation and after every Again reset).

```
# Step 1 — determine interval using the PRE-rating ease factor (EF0)
if rating == Again:
    interval = 1
    reps     = 0
else:
    first_success = (R0 == 0)
    if first_success:
        interval = {Hard: 3, Good: 7, Easy: 14}[rating]          # Req 3.4-3.6
    else:
        if rating == Hard: interval = round_half_up(I0 * 1.2)      # Req 3.7
        if rating == Good: interval = round_half_up(I0 * EF0)      # Req 3.8
        if rating == Easy: interval = round_half_up(I0 * EF0 * 1.3)# Req 3.9
    reps = R0 + 1                                                  # Req 3.3

# Step 2 — apply the ease-factor adjustment AFTER the interval is fixed (Req 3.15)
delta = {Again: -0.20, Hard: -0.15, Good: 0.00, Easy: +0.15}[rating]  # Req 3.2,3.10,3.11
ease  = EF0 + delta

# Step 3 — enforce floors as the FINAL computations (Req 3.12, 3.13, 3.15)
ease     = max(ease, Decimal("1.3"))
interval = max(interval, 1)

# Step 4 — schedule
next_review_date = recorded_on + timedelta(days=interval)          # Req 3.14
```

All multiplications are performed in `Decimal` to make the half-up rounding exact; `EF0` is taken as the value held immediately before this rating (Req 3.15). The function is total over all valid `(state, rating, date)` inputs.

> **Design decision to confirm (creation = first recorded rating).** Creation is modeled as `schedule(initial_state(), rating, today)`, so the submitted rating is treated as the first *recorded* rating: it uses the first-success interval ladder (Req 1.8), increments the repetition count to 1 for a non-Again rating (Req 3.3), and **also applies that rating's ease-factor adjustment** (Req 3.2/3.10/3.11) on top of the initialized 2.5 (Req 1.7). The observable consequence is that the ease factor after creation is not always 2.5 — e.g., creating with Easy yields 2.65, Hard yields 2.35, Again yields 2.30; only Good leaves it at 2.5. This is the reading that keeps creation and review on one code path and makes the spaced-repetition progression advance correctly (the next review grows multiplicatively rather than repeating the ladder). If instead the intent is that the ease factor stays exactly 2.5 until the *second* recorded rating, the engine would special-case creation; flag this during review and it can be adjusted in one place.

### Domain: Status derivation (`domain/status.py`)

```python
def derive_status(rating: RecallRating) -> Status:
    # Again -> Failed; Hard -> Needs_Work; Good|Easy -> Solved   (Req 1.9, 5.2)
```

A single function is the only place `Status` is produced, guaranteeing consistency wherever a rating is recorded.

### Domain: Validation (`domain/validation.py`)

```python
def validate_submission(sub: Submission) -> list[ValidationError]:
    """Req 1.3-1.5, 1.10: title present & 1-200 chars; difficulty in {Easy,Medium,Hard};
    rating in {Again,Hard,Good,Easy}. Returns all violations (empty == valid)."""

def validate_edit(edit: EditFields) -> list[ValidationError]:
    """Req 2.2, 2.4: title non-empty/non-whitespace; difficulty valid if present."""
```

Validation is pure and returns structured errors that identify the offending field (Req 1.3-1.5, 2.2, 2.4). The title check trims whitespace before measuring length so a whitespace-only title is rejected.

### Domain: Dashboard computations (`domain/dashboard.py`)

Pure functions over a list of `ProblemRecord` (and, where needed, the set of activity dates and `today`). Each returns a plain data structure the presentation layer renders.

```python
def pattern_coverage(records) -> PatternCoverage          # Req 8: counts, confidences, weak pattern
def weak_pattern(records) -> str | None                   # Req 8.4-8.5 (shared with Review_Queue)
def difficulty_mix(records) -> DifficultyMix              # Req 9: counts + normalized percentages
def weekly_volume(records, today, tz) -> list[WeekCount]  # Req 10.1, 10.5: trailing 8 weeks
def study_streak(active_dates, today) -> int              # Req 10.3, 10.4
def readiness(records, today, tz) -> Readiness            # Req 11: score + focus-here-next
```

Computation notes tied to the requirements:

- **Pattern confidence (Req 8.2-8.3):** map most-recent rating `{Again:0, Hard:33, Good:67, Easy:100}`, take the mean per non-empty pattern, round half-up to a whole 0-100. Empty-pattern records are excluded everywhere (Req 8.6).
- **Weak pattern (Req 8.4-8.5):** the pattern with the lowest confidence; ties broken by ascending lexicographic name. Reused verbatim by the Review_Queue hint (Req 4.6-4.7) and the readiness focus callout (Req 11.8).
- **Difficulty percentages (Req 9.2-9.3):** independently round each `count/total*100` half-up, then allocate `100 - sum` to the difficulty with the largest count (ties: Hard, then Medium, then Easy) so the three always sum to exactly 100.
- **Weekly volume (Req 10.1-10.2):** weeks are Monday-Sunday in the local time zone; each record counts in the week of its `created_date`. The result always has 8 buckets (0 where none).
- **Study streak (Req 10.3-10.4):** walk backward from `today`; if `today` is not an active date the streak is 0, otherwise count consecutive active days. `active_dates` = the set of `created_date`s ∪ review-event dates (and later, Req 18 session dates).
- **Readiness (Req 11):** `coverage = mean of per-pattern confidences`, `difficulty = % of records that are Medium or Hard`, `volume = min(100, trailing-4-week-count / 40 * 100)`; `score = round_half_up(0.5*coverage + 0.3*difficulty + 0.2*volume)` with no intermediate rounding of the components. Focus-here-next picks the smallest weighted contribution `weight * component` (ties: coverage, difficulty, volume); if coverage is chosen and any pattern exists, the weak pattern is named instead. With no records, score is 0 and an empty-state replaces the callout.

### Domain: Rounding (`domain/rounding.py`)

```python
def round_half_up(value: Decimal | int) -> int:
    """Round to nearest integer; exact .5 rounds up. Used for intervals and percentages."""
    return int(Decimal(value).quantize(Decimal("1"), rounding=ROUND_HALF_UP))

def quantize_ease(value: Decimal) -> Decimal:
    """Quantize an ease factor to 2 decimal places (ROUND_HALF_UP)."""
    return Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
```

This module isolates the single most error-prone detail in the spec so every caller shares identical rounding semantics.

### Application: Problem_Logger (`services/problem_logger.py`)

```python
class ProblemLogger:
    def create(self, submission: Submission, today: date) -> Result[ProblemRecord, list[ValidationError]]:
        # Req 1: validate -> initialize SRS (EF 2.5, reps 0) -> schedule(first rating)
        #        -> derive status -> persist -> return record
    def edit(self, problem_id: int, edit: EditFields) -> Result[ProblemRecord, Error]:
        # Req 2: validate; preserve Status/EF/Interval/Reps/Next_Review; not-found error
```

`create` orchestrates the domain functions and the store; it is the only writer for new records. `edit` mutates non-scheduling attributes only and preserves all scheduling fields and status (Req 2.3).

### Application: Review_Queue (`services/review_queue.py`)

```python
class ReviewQueue:
    def due_today(self, today: date) -> DueView:
        # Req 4: records with next_review_date <= today; sort by (next_review_date, title);
        #        count; empty indicator; weak-pattern suggestion
    def review(self, problem_id: int, rating: RecallRating, now: datetime) -> Result[ProblemRecord, Error]:
        # Req 5: validate rating; reject if not due; reschedule via SRS; derive status;
        #        record timestamp; persist; append review_event
```

### Application: Tracker (list/filter) (`services/tracker.py`)

```python
class Tracker:
    def list(self, filters: Filters) -> list[ProblemRecord]:
        # Req 6: pattern/company case-insensitive; difficulty/status exact; AND of active
        #        filters; empty-result indication
```

### Application: Dashboard Service (`services/dashboard_service.py`)

Loads all records and activity dates from the store, calls the pure `domain/dashboard.py` functions, and assembles a single `DashboardView` (coverage, difficulty mix, weekly volume, streak, readiness). No computation lives here — it is pure orchestration.

### Persistence: Data_Store (`persistence/store.py`)

```python
class DataStore:
    def __init__(self, db_path: Path): ...        # fixed path (Req 7.1); creates file+schema if absent (Req 7.2)
    def insert(self, record: ProblemRecord) -> ProblemRecord: ...   # returns record with id
    def update(self, record: ProblemRecord) -> None: ...            # Req 7.3 commit-before-success
    def get(self, problem_id: int) -> ProblemRecord | None: ...
    def load_all(self) -> list[ProblemRecord]: ...                  # Req 7.4, 7.9 (raises on corrupt db)
    def append_review_event(self, problem_id: int, reviewed_at: datetime, rating: RecallRating) -> None: ...
    def activity_dates(self) -> set[date]: ...                      # created dates ∪ review dates (Req 10.3)
```

Writes run inside a transaction and commit before the call returns success (Req 7.3); a failed write raises and leaves the last committed state intact (Req 7.5). `load_all` raises a typed load error if the file is unreadable or not a valid database (Req 7.9).

### Presentation: CLI (`cli.py`)

A thin `argparse` dispatcher mapping verbs to service calls and rendering results as text:
`log`, `edit`, `queue`, `review`, `list`, `dashboard`. It resolves `today`/`now`/`tz` from the system clock once and passes them down, keeping the clock out of the core.

## Data Models

### Enumerations

```python
class RecallRating(Enum):  Again, Hard, Good, Easy
class Difficulty(Enum):    Easy, Medium, Hard
class Status(Enum):        Solved, Needs_Work, Failed
```

`RecallRating` is the input to scheduling and status; `Difficulty` is the intrinsic problem label (distinct from rating); `Status` is always derived from the most recent rating.

### Submission and EditFields (input DTOs)

```python
@dataclass
class Submission:                 # input to ProblemLogger.create (Req 1)
    title: str
    rating: RecallRating          # required (Req 1.5)
    difficulty: Difficulty | None # validated (Req 1.4)
    url: str = ""
    pattern: str = ""
    company: str = ""
    notes: str = ""
    time_taken_minutes: int | None = None   # unset stays unset (Req 1.6)

@dataclass
class EditFields:                 # input to ProblemLogger.edit (Req 2) — scheduling fields excluded
    title: str | None = None
    url: str | None = None
    difficulty: Difficulty | None = None
    pattern: str | None = None
    company: str | None = None
    notes: str | None = None
    time_taken_minutes: int | None = None
```

### ProblemRecord (core entity)

```python
@dataclass
class ProblemRecord:
    id: int | None                 # assigned by the store
    # --- metadata (Req 1.2) ---
    title: str                     # 1..200 chars
    url: str                       # "" when omitted (Req 1.6)
    difficulty: Difficulty
    pattern: str                   # "" when omitted
    company: str                   # "" when omitted
    notes: str                     # "" when omitted
    time_taken_minutes: int | None # None when omitted (Req 1.6)
    # --- derived ---
    status: Status                 # = derive_status(most_recent_rating)  (Req 1.9, 5.2)
    most_recent_rating: RecallRating  # needed for confidence (Good=67 vs Easy=100; Req 8.2)
    # --- scheduling (Req 1.7, 1.8, 3) ---
    ease_factor: Decimal           # 2 dp; default 2.5; floor 1.3
    interval_days: int             # >= 1
    repetition_count: int          # >= 0
    next_review_date: date
    # --- timeline ---
    created_date: date             # local date logged (drives volume/streak)
    last_reviewed_at: datetime | None  # None until first review action (Req 5.3, 7.8)
```

**Key modeling decision — store `most_recent_rating` explicitly.** `Status` collapses Good and Easy into `Solved`, but pattern-confidence (Req 8.2) needs to tell them apart (67 vs 100). So the most recent rating is stored as its own field, and `status` is kept as a stored, queryable column (it backs the Status filter in Req 6.5) whose value is always `derive_status(most_recent_rating)`. This redundancy is intentional and is guarded by a correctness property (status-derivation consistency).

### Review event (timeline support)

```python
@dataclass
class ReviewEvent:
    id: int | None
    problem_id: int
    reviewed_at: datetime          # 1-second precision
    rating: RecallRating
```

A `last_reviewed_at` timestamp on the record alone cannot reconstruct the study streak across history (intermediate review dates would be lost). The `review_events` table records every review action, so `activity_dates()` = `{created_date}` ∪ `{date(reviewed_at)}` gives the exact set the streak needs and provides an audit trail. This table is also where the optional time-import (Req 18) and weakness history can hang off later.

### SQLite Schema

```sql
CREATE TABLE IF NOT EXISTS problems (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    title              TEXT    NOT NULL,
    url                TEXT    NOT NULL DEFAULT '',
    difficulty         TEXT    NOT NULL CHECK (difficulty IN ('Easy','Medium','Hard')),
    pattern            TEXT    NOT NULL DEFAULT '',
    company            TEXT    NOT NULL DEFAULT '',
    notes              TEXT    NOT NULL DEFAULT '',
    time_taken_minutes INTEGER,                       -- NULL when unset
    status             TEXT    NOT NULL CHECK (status IN ('Solved','Needs_Work','Failed')),
    most_recent_rating TEXT    NOT NULL CHECK (most_recent_rating IN ('Again','Hard','Good','Easy')),
    ease_factor        REAL    NOT NULL,              -- compared at 2 dp on round-trip (Req 7.7)
    interval_days      INTEGER NOT NULL CHECK (interval_days >= 1),
    repetition_count   INTEGER NOT NULL CHECK (repetition_count >= 0),
    next_review_date   TEXT    NOT NULL,              -- ISO 'YYYY-MM-DD' (local)
    created_date       TEXT    NOT NULL,              -- ISO 'YYYY-MM-DD' (local)
    last_reviewed_at   TEXT                           -- ISO 'YYYY-MM-DDTHH:MM:SS' or NULL
);

CREATE TABLE IF NOT EXISTS review_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    problem_id  INTEGER NOT NULL REFERENCES problems(id),
    reviewed_at TEXT    NOT NULL,                     -- ISO to 1-second precision
    rating      TEXT    NOT NULL CHECK (rating IN ('Again','Hard','Good','Easy'))
);

CREATE INDEX IF NOT EXISTS idx_problems_next_review ON problems(next_review_date);
CREATE INDEX IF NOT EXISTS idx_review_events_problem ON review_events(problem_id);
```

### Serialization mapping (round-trip contract, Req 7.6-7.8)

| Field | In memory | In SQLite | Round-trip rule |
|---|---|---|---|
| text fields, difficulty, status, pattern, company, url, notes | `str`/enum | `TEXT` | exact equality, including `""` (Req 7.6) |
| `time_taken_minutes` | `int \| None` | `INTEGER`/`NULL` | exact equality incl. unset (Req 7.6) |
| `interval_days`, `repetition_count` | `int` | `INTEGER` | exact equality (Req 7.6) |
| `ease_factor` | `Decimal` (2 dp) | `REAL` | equal when both rounded to 2 dp (Req 7.7) |
| `next_review_date`, `created_date` | `date` | `TEXT` ISO date | same calendar date (Req 7.8) |
| `last_reviewed_at` | `datetime \| None` | `TEXT`/`NULL` | equal to 1-second precision, or both empty (Req 7.8) |

Dates and timestamps are stored as ISO-8601 text in the user's local time zone (Req 10.2). Enums serialize to their member names. `ease_factor` is held as a 2-dp `Decimal` in the domain and written as `REAL`; the round-trip comparison is defined at 2-dp precision, which the values (always multiples of 0.05) satisfy exactly.

### Optional-module models (sketch only — built with Req 12-18)

These are not part of the core build; they are shown to confirm the schema extends additively without touching core tables.

```sql
-- Req 12
CREATE TABLE system_design_topics (id INTEGER PRIMARY KEY, name TEXT NOT NULL,
    confidence INTEGER NOT NULL DEFAULT 0 CHECK (confidence BETWEEN 0 AND 5));
-- Req 13
CREATE TABLE star_stories (id INTEGER PRIMARY KEY, title TEXT NOT NULL, competency TEXT NOT NULL);
-- Req 18
CREATE TABLE imported_sessions (id INTEGER PRIMARY KEY, session_date TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL CHECK (duration_minutes BETWEEN 0 AND 1440),
    source_key TEXT UNIQUE);   -- source_key dedupes re-imports (Req 18.5)
```

## Correctness Properties

*A property is a characteristic or behavior that should hold true across all valid executions of a system — essentially, a formal statement about what the system should do. Properties serve as the bridge between human-readable specifications and machine-verifiable correctness guarantees.*

Property-based testing is a strong fit for this system: the `SRS_Engine`, the `Status` derivation, the filtering logic, and every `Dashboard` computation are pure, deterministic functions, and the persistence layer has an explicit round-trip contract. The properties below were derived from the prework analysis and consolidated to remove redundancy (for example, the fifteen SRS acceptance criteria collapse into seven properties, and the three persistence round-trip criteria collapse into one). Each property is universally quantified and traces back to the requirements it validates.

### SRS Engine

#### Property 1: Scheduling is deterministic and total

*For any* prior `ScheduleState`, *any* `Recall_Rating`, and *any* recording date, `schedule` returns a result (never errors) and returns the **same** result every time it is called with equal inputs.

**Validates: Requirements 3.1-3.15**

#### Property 2: Scheduling invariants always hold

*For any* starting state and *any* finite sequence of recorded ratings, after every step the resulting `Ease_Factor` is at least 1.3, the `Interval` is at least 1 day, and the `Repetition_Count` is at least 0.

**Validates: Requirements 3.12, 3.13**

#### Property 3: "Again" resets the schedule

*For any* prior state, recording a `Recall_Rating` of `Again` sets the `Interval` to exactly 1 day and resets the `Repetition_Count` to 0.

**Validates: Requirements 3.1**

#### Property 4: First successful review uses the fixed interval ladder and counts the success

*For any* state whose `Repetition_Count` is 0, recording a non-`Again` rating sets the `Interval` to 3 (Hard), 7 (Good), or 14 (Easy) days and increments the `Repetition_Count` to 1.

**Validates: Requirements 1.8, 3.3, 3.4, 3.5, 3.6**

#### Property 5: Later successes grow the interval multiplicatively from the pre-rating ease factor

*For any* state whose `Repetition_Count` is at least 1, the new `Interval` equals the previous `Interval` multiplied by 1.2 (Hard), by the pre-rating `Ease_Factor` (Good), or by the pre-rating `Ease_Factor` and then 1.3 (Easy), rounded to the nearest whole day with exact halves rounded up, and the `Repetition_Count` increments by 1.

**Validates: Requirements 3.3, 3.7, 3.8, 3.9, 3.15**

#### Property 6: Ease factor adjusts per rating and is then floored

*For any* prior state, the resulting `Ease_Factor` equals the pre-rating `Ease_Factor` adjusted by −0.20 (Again), −0.15 (Hard), 0 (Good), or +0.15 (Easy), and then clamped up to 1.3 if the adjustment fell below it; the adjustment is applied only after the new `Interval` has been determined.

**Validates: Requirements 3.2, 3.10, 3.11, 3.12, 3.15**

#### Property 7: Next review date is the recording date advanced by the resulting interval

*For any* prior state, rating, and recording date, the resulting `Next_Review_Date` equals the recording date plus the resulting `Interval` in whole days.

**Validates: Requirements 3.14**

### Status Derivation

#### Property 8: Status is always consistent with the most recent rating

*For any* `Problem_Record` produced by creation or by a review, its `Status` equals the derivation of its most recent `Recall_Rating` (Again → Failed, Hard → Needs_Work, Good or Easy → Solved).

**Validates: Requirements 1.9, 5.2**

### Persistence

#### Property 9: Persist-then-load round-trip preserves a Problem_Record

*For any* valid `Problem_Record`, persisting it and then loading it back returns a record whose title, URL, Problem_Difficulty, Pattern, company tag, Status, time taken, notes, Interval, and Repetition_Count each equal the originals (including empty strings and unset time taken); whose Ease_Factor equals the original when both are rounded to two decimal places; whose Next_Review_Date is the same calendar date; and whose review timestamp equals the original to one-second precision or is empty when the original is empty.

**Validates: Requirements 7.6, 7.7, 7.8**

### Validation

#### Property 10: Invalid submissions never create a record

*For any* submission that has an absent/empty/whitespace title, a Problem_Difficulty outside {Easy, Medium, Hard}, or a Recall_Rating outside {Again, Hard, Good, Easy}, creation is rejected with a validation error identifying the offending field and the stored record set is unchanged.

**Validates: Requirements 1.3, 1.4, 1.5, 1.10**

#### Property 11: Editing metadata preserves scheduling state, and invalid edits change nothing

*For any* existing record and *any* edit to its non-scheduling attributes, a valid edit persists the new attribute values while leaving Status, Ease_Factor, Interval, Repetition_Count, and Next_Review_Date unchanged; an edit that clears the title to empty/whitespace or sets an invalid Problem_Difficulty is rejected and leaves the entire stored record unchanged.

**Validates: Requirements 2.1, 2.2, 2.3, 2.4**

### Review Queue

#### Property 12: The due set is exactly the records due on or before today, and the count matches

*For any* set of `Problem_Records` and *any* current date, the Review_Queue contains a record if and only if its `Next_Review_Date` is on or before that date, and the displayed count equals the number of such records.

**Validates: Requirements 4.1, 4.2, 4.4**

#### Property 13: The due set is ordered by next review date then title

*For any* set of due records, the queue is ordered ascending by `Next_Review_Date` and, within the same date, ascending by title.

**Validates: Requirements 4.3**

#### Property 14: The weak-pattern suggestion appears exactly when a weak pattern exists

*For any* set of records, the Review_Queue shows a practice suggestion if and only if a weak Pattern exists, and when shown it names that same weak Pattern.

**Validates: Requirements 4.6, 4.7**

#### Property 15: A reviewed problem leaves today's queue

*For any* due record and *any* valid rating recorded today, the record's new `Next_Review_Date` is strictly after today, so it is no longer a member of today's due set.

**Validates: Requirements 5.5**

### List and Filter

#### Property 16: Filtering is sound and complete under the AND of active filters

*For any* set of records and *any* combination of active filters, the displayed records are exactly those that satisfy every active filter, where Pattern and company tag are matched ignoring letter case and Problem_Difficulty and Status are matched exactly; with no active filter, all records are displayed.

**Validates: Requirements 6.1, 6.2, 6.3, 6.4, 6.5, 6.6**

### Dashboard: Pattern Coverage

#### Property 17: Pattern confidence is the bounded rounded mean, excluding empty patterns

*For any* set of records, each reported Pattern's count and confidence are computed only from records whose Pattern is non-empty, every confidence is a whole number from 0 to 100 equal to the half-up-rounded mean of that Pattern's most-recent ratings mapped to {Again:0, Hard:33, Good:67, Easy:100}, and no empty Pattern appears in the coverage output.

**Validates: Requirements 8.1, 8.2, 8.3, 8.6**

#### Property 18: The weak pattern is the lowest-confidence pattern with lexicographic tie-break

*For any* set of records containing at least one non-empty Pattern, the identified weak Pattern has the minimum confidence value, and among patterns tied for the minimum it is the first in ascending lexicographic order.

**Validates: Requirements 8.4, 8.5**

### Dashboard: Difficulty Mix

#### Property 19: Difficulty counts are exact and the three percentages sum to exactly 100

*For any* non-empty set of records, the Easy/Medium/Hard counts equal the number of records of each difficulty (0 when none), and the three displayed percentages are each in 0 to 100 and sum to exactly 100, with the difference between 100 and the independently half-up-rounded percentages allocated to the difficulty with the largest count (ties resolved Hard, then Medium, then Easy).

**Validates: Requirements 9.1, 9.2, 9.3**

### Dashboard: Volume and Streak

#### Property 20: Weekly volume is eight correct Monday-anchored buckets

*For any* set of records and *any* current date, the volume report has exactly 8 weekly buckets (the in-progress local week and the 7 preceding Monday-to-Sunday weeks), and each bucket equals the number of records whose logged local date falls in that week (0 when none).

**Validates: Requirements 10.1, 10.5**

#### Property 21: The study streak counts consecutive active days ending today

*For any* set of activity dates and *any* current date, the `Study_Streak` equals the number of consecutive calendar days ending at and including the current date on which at least one problem was logged or reviewed, and is 0 when the current date has no such activity.

**Validates: Requirements 10.3, 10.4**

### Dashboard: Readiness Score

#### Property 22: Readiness is the bounded half-up-rounded weighted sum of its components

*For any* set of records, each of the coverage (mean of Pattern confidences), difficulty (percentage of records that are Medium or Hard), and volume (the smaller of 100 and the trailing-4-week count divided by 40 times 100) components lies in 0 to 100, and the `Readiness_Score` is a whole number from 0 to 100 equal to `0.5·coverage + 0.3·difficulty + 0.2·volume` combined without intermediate rounding and then rounded half-up.

**Validates: Requirements 11.1, 11.2, 11.3, 11.4, 11.5**

#### Property 23: "Focus here next" names the smallest weighted contribution with the specified tie-break

*For any* set of records containing at least one record, the "focus here next" subject corresponds to the component with the smallest weighted contribution (its weight times its 0-to-100 value), resolving ties in the order coverage, then difficulty, then volume; when coverage is selected and at least one Pattern has a record, the weak Pattern is named instead.

**Validates: Requirements 11.6, 11.7, 11.8**

> Acceptance criteria classified as edge cases (e.g., 4.5, 6.7, 7.9, 8.7, 9.4, 11.9), examples (e.g., 2.5, 5.7), smoke/integration (7.1-7.5, 6.8), and the optional Requirements 12-18 are covered by example-based unit tests, integration tests, and edge cases seeded into the property generators rather than by standalone properties — see the Testing Strategy.

## Error Handling

Errors fall into two families, handled differently to keep the pure core total and the I/O shell explicit.

### Validation and domain errors (expected, returned as values)

Validation failures and business-rule rejections are **not exceptions** — they are returned as a `Result` value so callers must handle them and the pure core never throws on bad input.

```python
@dataclass
class ValidationError:
    field: str          # e.g. "title", "difficulty", "rating", "confidence"
    code: str           # e.g. "missing", "out_of_range", "invalid_enum"
    message: str

Result = Ok[T] | Err[E]   # Err carries list[ValidationError] or a typed domain error
```

| Condition | Handling | Requirement |
|---|---|---|
| Missing/whitespace title on create or edit | `Err([ValidationError("title", "missing", ...)])`; no write | 1.3, 2.2 |
| Invalid Problem_Difficulty | `Err([ValidationError("difficulty", "invalid_enum", ...)])`; no write | 1.4, 2.4 |
| Missing/invalid Recall_Rating | `Err([ValidationError("rating", "invalid_enum", ...)])`; no write | 1.5, 5.6 |
| Edit of a non-existent record | `Err(NotFoundError(id))`; no write | 2.5 |
| Review of a non-due record | `Err(NotDueError(id))`; record unchanged | 5.7 |

On any rejection the stored state is left exactly as it was (Properties 10, 11), satisfying the "retain the existing record" clauses.

### Persistence and system errors (exceptional, raised)

I/O failures are genuinely exceptional and are raised as typed exceptions after a write is rolled back, preserving the last successfully committed state.

| Condition | Handling | Requirement |
|---|---|---|
| Write fails mid-transaction | Transaction rolled back; `StoreWriteError` raised; last committed state intact | 7.3, 7.5 |
| Database file missing on startup | File and schema created, then normal operation | 7.2 |
| Database unreadable / not a valid database on load | `StoreLoadError` raised; load is **not** reported as successful | 7.9 |

All writes use a single transaction per operation and commit before the call returns success (Req 7.3). The fixed database path is resolved once at startup (e.g., under the user config directory) and reused for every session (Req 7.1).

## Testing Strategy

The system uses a **dual testing approach**: property-based tests verify universal correctness across large input spaces, and example/integration tests cover specific scenarios, edge cases, and the I/O boundary. PBT is appropriate here because the engine and dashboard are pure functions with clear input/output behavior and rich invariants; it is deliberately **not** used for the SQLite wiring, the CLI rendering, or one-off setup checks.

### Property-based tests (Hypothesis)

- Library: **[Hypothesis](https://hypothesis.readthedocs.io/en/latest/)**. Property tests are not hand-rolled.
- Each of the 23 correctness properties is implemented by a **single** property-based test.
- Each test runs a **minimum of 100 iterations** (`@settings(max_examples=100)` or higher).
- Each test is tagged with a comment referencing its design property in the form:
  `# Feature: interview-prep-tracker, Property {number}: {property_text}`
- A shared `tests/strategies.py` provides Hypothesis strategies for the domain types:
  - `recall_ratings()`, `difficulties()`, and `statuses()` for the enums.
  - `ease_factors()` generating values in [1.3, ~3.0] as 2-dp decimals (multiples of 0.05), to exercise the rounding and floor logic.
  - `problem_records()` composing the above plus titles (1-200 chars, including Unicode and whitespace-laden text), URLs, patterns/companies with mixed case, optional/`None` time taken, and dates/timestamps — deliberately seeding edge cases (empty optional strings, EF at the 1.3 floor, interval 1, large intervals that stress half-up rounding, ratings recorded across week/day boundaries).
  - `rating_sequences()` for stateful SRS chains used by the invariant property (Property 2), implemented with Hypothesis [stateful testing](https://hypothesis.readthedocs.io/en/latest/stateful.html) so long review histories are explored.

### Unit tests (example-based)

Focused examples that pin concrete behavior and the edge/empty states the properties intentionally exclude:
- SRS worked examples (e.g., Good first-success → interval 7; a Good non-first review of interval 7 at EF 2.5 → 18 via half-up rounding of 17.5; Again from EF 1.4 → floored 1.3).
- Empty-state indicators: empty review queue (4.5), empty filter result (6.7), empty pattern coverage (8.7), no-record difficulty mix (9.4), no-record readiness 0 with empty callout (11.9).
- Error cases: edit non-existent record (2.5), review a non-due record (5.7), invalid ratings on create/review (1.5, 5.6).
- Rounding boundary cases for percentages that must still sum to 100 (e.g., three patterns at 33.33%).

### Integration and smoke tests (SQLite boundary)

Small number of tests against a real temporary SQLite file (not mocked), since these verify external wiring rather than input-varying logic:
- Schema/file auto-creation on first connect at the fixed path (7.1, 7.2).
- Write-then-reopen visibility and full reload after restart (7.3, 7.4).
- Write-failure path against a read-only database raises `StoreWriteError` and preserves state (7.5).
- Corrupt/non-database file raises `StoreLoadError` on load (7.9).

These complement Property 9, which exercises the round-trip logic itself over arbitrary records using the same store against a temp database.

### Coverage of optional requirements (12-18)

When the optional modules are built, each adds its own property tests following the same conventions — notably the time-import idempotence property (18.5, "re-import records no duplicate"), the system-design topic name-uniqueness property (12.6), and the weakness-report ordering property (15.2). They are out of scope for the day-1 core test suite.
