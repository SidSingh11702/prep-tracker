# Requirements Document

## Introduction

The Interview Prep Tracker is a local, single-user application a candidate opens daily over a multi-month preparation period. It answers two questions: "what should I work on right now?" and "am I getting more ready?" The application logs every problem attempted, applies a spaced-repetition schedule to re-surface problems at risk of being forgotten, and rolls the accumulated data into a readiness dashboard.

The daily loop is: log a problem and how it went, let the scheduler set the next review date, review the problems due today, and watch the readiness signals update. The core insight driving the design is that the bottleneck in interview preparation is retention and honest self-assessment, not raw problem volume.

This document scopes the **day-1 core build**: problem logging, the spaced-repetition scheduling engine, the due-today review queue, the review action, list and filter, local SQLite storage, and the readiness dashboard. Requirements 1 through 11 are core (must-have). Requirements 12 through 18 are **optional / lower-priority** quality-of-life capabilities to be built only if time remains; each is marked accordingly.

## Glossary

- **Interview_Prep_Tracker**: The overall application that coordinates logging, scheduling, review, filtering, persistence, and the dashboard.
- **Problem_Logger**: The subsystem that creates, validates, and edits Problem_Records.
- **SRS_Engine**: The spaced-repetition subsystem that computes review scheduling values for a Problem_Record.
- **Review_Queue**: The subsystem that determines and presents the set of problems due for review.
- **Dashboard**: The subsystem that computes and presents readiness metrics.
- **Data_Store**: The local SQLite persistence subsystem.
- **Problem_Record**: A stored entity representing one logged problem, including its metadata (title, URL, Problem_Difficulty, Pattern, company tag, Status, time taken, notes) and its scheduling fields (Ease_Factor, Interval, Repetition_Count, Next_Review_Date).
- **Recall_Rating**: The user's self-rating of how a problem attempt or review went, exactly one of {Again, Hard, Good, Easy}. This value is the input to the SRS_Engine. "Again" means the problem was failed; "Hard" means solved with significant struggle; "Good" means solved with effort; "Easy" means solved quickly and confidently.
- **Problem_Difficulty**: The intrinsic difficulty label of a problem, exactly one of {Easy, Medium, Hard}. This is distinct from Recall_Rating.
- **Pattern**: A user-assigned algorithmic category or topic for a problem (for example "Sliding Window", "BFS", "Dynamic Programming").
- **Status**: A summary label for the most recent outcome of a Problem_Record, exactly one of {Solved, Needs_Work, Failed}, derived from the most recent Recall_Rating.
- **Ease_Factor**: A per-problem numeric multiplier, defaulting to 2.5, constrained to a minimum of 1.3, that governs how quickly the Interval grows on successful reviews.
- **Interval**: The number of whole days between a review and the next scheduled review of a Problem_Record.
- **Repetition_Count**: The count of consecutive successful reviews (Recall_Rating other than Again) for a Problem_Record.
- **Next_Review_Date**: The calendar date on which a Problem_Record becomes due for review.
- **Due_Problem**: A Problem_Record whose Next_Review_Date is on or before the current date.
- **Study_Streak**: The number of consecutive days, ending on the current date, on which at least one problem was logged or reviewed.
- **Readiness_Score**: A rolled-up readiness signal expressed as a whole number from 0 to 100 inclusive.
- **First_Successful_Review**: The first review of a Problem_Record receiving a Recall_Rating other than Again following its creation or following a reset caused by a Recall_Rating of Again.
- **Expected_Competencies**: The predefined set of behavioral competencies (for example Leadership, Conflict, Ambiguity, Ownership) against which behavioral gaps are evaluated.

## Requirements

### Requirement 1: Log a New Problem

**User Story:** As a candidate, I want to log each problem I attempt with its metadata and outcome, so that the tracker can schedule reviews and measure my progress.

#### Acceptance Criteria

1. WHEN the user submits a new problem with a title and a Recall_Rating, THE Problem_Logger SHALL create a Problem_Record and persist the Problem_Record in the Data_Store.
2. THE Problem_Logger SHALL store for each Problem_Record the following attributes: title (a text value of 1 to 200 characters), URL, Problem_Difficulty, Pattern, company tag, Status, time taken, and notes.
3. IF the user submits a new problem whose title is absent, empty, or consists only of whitespace characters, THEN THE Problem_Logger SHALL reject the submission and return a validation error that identifies the missing title.
4. IF the user submits a Problem_Difficulty that is not one of Easy, Medium, or Hard, THEN THE Problem_Logger SHALL reject the submission and return a validation error that identifies the invalid Problem_Difficulty.
5. IF the user submits a new problem whose Recall_Rating is absent or is not one of Again, Hard, Good, or Easy, THEN THE Problem_Logger SHALL reject the submission and return a validation error that identifies the missing or invalid Recall_Rating.
6. WHERE the user omits the URL, Pattern, company tag, or notes, THE Problem_Logger SHALL set each omitted attribute to an empty string in the created Problem_Record; WHERE the user omits the time taken, THE Problem_Logger SHALL leave the time taken unset in the created Problem_Record.
7. WHEN a Problem_Record is created, THE SRS_Engine SHALL initialize the Ease_Factor to 2.5 and the Repetition_Count to 0.
8. WHEN a Problem_Record is created, THE SRS_Engine SHALL treat the submitted Recall_Rating as the first recorded Recall_Rating for the Problem_Record, set the initial Interval according to the spaced-repetition scheduling rules for that Recall_Rating, and set the Next_Review_Date to the creation date plus the resulting Interval in whole days.
9. WHEN a Problem_Record is created, THE Problem_Logger SHALL derive the Status from the submitted Recall_Rating such that a Recall_Rating of Again sets the Status to Failed, a Recall_Rating of Hard sets the Status to Needs_Work, and a Recall_Rating of Good or Easy sets the Status to Solved.
10. THE Problem_Logger SHALL validate a submission before creating a Problem_Record and SHALL create a Problem_Record only for a submission that passes validation.

### Requirement 2: Edit an Existing Problem

**User Story:** As a candidate, I want to update a problem's details, so that I can correct mistakes and keep my notes current.

#### Acceptance Criteria

1. WHEN the user saves edits to the title, URL, Problem_Difficulty, Pattern, company tag, time taken, or notes of an existing Problem_Record, THE Problem_Logger SHALL persist the updated attributes to the Data_Store.
2. IF the user clears the title to an empty or whitespace-only value while editing an existing Problem_Record, THEN THE Problem_Logger SHALL reject the change, retain the existing stored Problem_Record without modification, and return a validation error that identifies the missing title.
3. WHEN the user edits non-scheduling attributes of a Problem_Record, THE Problem_Logger SHALL preserve the existing Status, Ease_Factor, Interval, Repetition_Count, and Next_Review_Date.
4. IF the user submits an edit that sets Problem_Difficulty to a value other than Easy, Medium, or Hard, THEN THE Problem_Logger SHALL reject the change, retain the existing stored Problem_Record without modification, and return a validation error that identifies the invalid Problem_Difficulty.
5. IF the user attempts to save edits to a Problem_Record that does not exist in the Data_Store, THEN THE Problem_Logger SHALL reject the edit and return an error indicating that the Problem_Record was not found.

### Requirement 3: Spaced-Repetition Scheduling

**User Story:** As a candidate, I want each problem's next review date computed from how well I recalled it, so that problems I struggle with return soon and problems I master fade into occasional check-ins.

#### Acceptance Criteria

1. WHEN a Recall_Rating of Again is recorded for a Problem_Record, THE SRS_Engine SHALL set the Interval to 1 day and SHALL reset the Repetition_Count to 0.
2. WHEN a Recall_Rating of Again is recorded for a Problem_Record, THE SRS_Engine SHALL decrease the Ease_Factor by 0.20.
3. WHEN a Recall_Rating other than Again is recorded for a Problem_Record, THE SRS_Engine SHALL increment the Repetition_Count by 1.
4. WHEN a Recall_Rating of Hard is recorded for a First_Successful_Review, THE SRS_Engine SHALL set the Interval to 3 days.
5. WHEN a Recall_Rating of Good is recorded for a First_Successful_Review, THE SRS_Engine SHALL set the Interval to 7 days.
6. WHEN a Recall_Rating of Easy is recorded for a First_Successful_Review, THE SRS_Engine SHALL set the Interval to 14 days.
7. WHEN a Recall_Rating of Hard is recorded for a review that is not a First_Successful_Review, THE SRS_Engine SHALL set the Interval to the previous Interval multiplied by 1.2, rounded to the nearest whole day with exact halves rounded up.
8. WHEN a Recall_Rating of Good is recorded for a review that is not a First_Successful_Review, THE SRS_Engine SHALL set the Interval to the previous Interval multiplied by the Ease_Factor, rounded to the nearest whole day with exact halves rounded up.
9. WHEN a Recall_Rating of Easy is recorded for a review that is not a First_Successful_Review, THE SRS_Engine SHALL set the Interval to the previous Interval multiplied by the Ease_Factor and by 1.3, rounded to the nearest whole day with exact halves rounded up.
10. WHEN a Recall_Rating of Hard is recorded for a Problem_Record, THE SRS_Engine SHALL decrease the Ease_Factor by 0.15.
11. WHEN a Recall_Rating of Easy is recorded for a Problem_Record, THE SRS_Engine SHALL increase the Ease_Factor by 0.15.
12. THE SRS_Engine SHALL constrain the Ease_Factor to a minimum value of 1.3.
13. THE SRS_Engine SHALL constrain the Interval to a minimum value of 1 day.
14. WHEN a Recall_Rating is recorded for a Problem_Record, THE SRS_Engine SHALL set the Next_Review_Date to the calendar date on which the Recall_Rating is recorded advanced by the resulting Interval in days.
15. WHEN a Recall_Rating is recorded for a Problem_Record, THE SRS_Engine SHALL determine the resulting Interval using the Ease_Factor value held immediately before this Recall_Rating, SHALL apply this Recall_Rating's Ease_Factor adjustment only after the Interval has been determined, and SHALL enforce the minimum Ease_Factor constraint and the minimum Interval constraint as the final computations before setting the Next_Review_Date.

### Requirement 4: Due-Today Review Queue

**User Story:** As a candidate, I want a queue of the problems due for review today, so that I know exactly what to re-derive before it fades.

#### Acceptance Criteria

1. WHEN the user opens the Review_Queue, THE Review_Queue SHALL display every Problem_Record whose Next_Review_Date is on or before the current date.
2. WHEN the user opens the Review_Queue, THE Review_Queue SHALL exclude every Problem_Record whose Next_Review_Date is after the current date.
3. THE Review_Queue SHALL order the displayed Due_Problems primarily by Next_Review_Date in ascending order, and secondarily, for Due_Problems that share the same Next_Review_Date, by title in ascending order.
4. WHEN the user opens the Review_Queue, THE Review_Queue SHALL display the total count of Due_Problems.
5. WHILE no Problem_Record is a Due_Problem, WHEN the user opens the Review_Queue, THE Review_Queue SHALL display an empty-queue indication.
6. WHILE the Dashboard identifies a weak Pattern, WHEN the user opens the Review_Queue, THE Review_Queue SHALL display a suggestion to practice the identified weak Pattern.
7. WHILE the Dashboard identifies no weak Pattern, WHEN the user opens the Review_Queue, THE Review_Queue SHALL omit the suggestion to practice a weak Pattern.

### Requirement 5: Review Action

**User Story:** As a candidate, I want to complete a review by rating my recall, so that the problem is rescheduled appropriately and removed from today's queue.

#### Acceptance Criteria

1. WHEN the user submits a valid Recall_Rating for a Due_Problem, THE SRS_Engine SHALL recompute the Ease_Factor, Interval, Repetition_Count, and Next_Review_Date of the reviewed Problem_Record.
2. WHEN the user submits a valid Recall_Rating for a Due_Problem, THE Problem_Logger SHALL update the Status of the reviewed Problem_Record by deriving the Status from the submitted Recall_Rating.
3. WHEN the user submits a valid Recall_Rating for a Due_Problem, THE Problem_Logger SHALL record the timestamp of the review on the reviewed Problem_Record.
4. WHEN the user submits a valid Recall_Rating for a Due_Problem, THE Data_Store SHALL persist the updated Problem_Record.
5. WHEN the user submits a valid Recall_Rating for a Due_Problem, THE Review_Queue SHALL remove the reviewed Problem_Record from the current set of Due_Problems.
6. IF the user submits a Recall_Rating that is not one of Again, Hard, Good, or Easy for a review, THEN THE Problem_Logger SHALL reject the review, return a validation error that identifies the invalid Recall_Rating, and leave the Problem_Record unchanged.
7. IF the user submits a valid Recall_Rating for a Problem_Record that is not a Due_Problem, THEN THE Problem_Logger SHALL reject the review, return an error indicating that the Problem_Record is not currently due, and leave the Problem_Record unchanged.

### Requirement 6: List and Filter Problems

**User Story:** As a candidate, I want to list and filter problems by pattern, difficulty, company, and status, so that I can study targeted subsets such as all failed graph problems.

#### Acceptance Criteria

1. WHEN the user requests the problem list without any active filter, THE Interview_Prep_Tracker SHALL display all Problem_Records.
2. WHEN the user activates a Pattern filter, THE Interview_Prep_Tracker SHALL display only the Problem_Records whose Pattern matches the selected Pattern, where Pattern matching ignores letter case.
3. WHEN the user activates a Problem_Difficulty filter, THE Interview_Prep_Tracker SHALL display only the Problem_Records whose Problem_Difficulty matches the selected Problem_Difficulty.
4. WHEN the user activates a company filter, THE Interview_Prep_Tracker SHALL display only the Problem_Records whose company tag matches the selected company tag, where company tag matching ignores letter case.
5. WHEN the user activates a Status filter, THE Interview_Prep_Tracker SHALL display only the Problem_Records whose Status matches the selected Status.
6. WHEN more than one filter is active at the same time, THE Interview_Prep_Tracker SHALL display only the Problem_Records that satisfy every active filter.
7. WHERE at least one filter is active and no Problem_Record satisfies the active filters, THE Interview_Prep_Tracker SHALL display an empty-result indication.
8. WHEN the user activates, changes, or clears a filter, THE Interview_Prep_Tracker SHALL update the displayed Problem_Records to reflect the active filters within 1 second.

### Requirement 7: Local SQLite Persistence

**User Story:** As a candidate, I want all my data stored locally in SQLite at a fixed path, so that my history persists across sessions without a network connection.

#### Acceptance Criteria

1. THE Data_Store SHALL persist all Problem_Records in a SQLite database located at a fixed file path that remains the same across application sessions.
2. WHEN the application starts and no database file exists at the fixed file path, THE Data_Store SHALL create the database file and the schema required to store Problem_Records at the fixed file path.
3. WHEN a Problem_Record is created or updated, THE Data_Store SHALL persist the change to the SQLite database before reporting the operation as successful.
4. WHEN the application restarts, THE Data_Store SHALL load all previously persisted Problem_Records from the SQLite database.
5. IF a write to the SQLite database fails, THEN THE Data_Store SHALL return an error and SHALL retain the last successfully persisted state.
6. WHEN any Problem_Record is persisted to the SQLite database and is subsequently loaded from the SQLite database, THE Data_Store SHALL return a Problem_Record whose title, URL, Problem_Difficulty, Pattern, company tag, Status, time taken, notes, Interval, and Repetition_Count each equal the corresponding value of the persisted Problem_Record, including any of these fields that hold an empty value (round-trip property).
7. WHEN any Problem_Record is persisted to the SQLite database and is subsequently loaded from the SQLite database, THE Data_Store SHALL return a Problem_Record whose Ease_Factor, rounded to two decimal places, equals the persisted Ease_Factor rounded to two decimal places.
8. WHEN any Problem_Record is persisted to the SQLite database and is subsequently loaded from the SQLite database, THE Data_Store SHALL return a Problem_Record whose Next_Review_Date equals the persisted Next_Review_Date as the same calendar date, and whose review timestamp either equals the persisted review timestamp to a precision of one second or is empty when the persisted review timestamp is empty.
9. IF the Data_Store cannot read the SQLite database when loading Problem_Records because the database file is unreadable or is not a valid database, THEN THE Data_Store SHALL return an error that indicates the load failure and SHALL NOT report the load as successful.

### Requirement 8: Pattern Coverage Dashboard

**User Story:** As a candidate, I want to see how many problems I have done per pattern and my confidence in each, so that I can spot weak areas.

#### Acceptance Criteria

1. WHEN the user opens the Dashboard, THE Dashboard SHALL display the count of Problem_Records grouped by Pattern.
2. THE Dashboard SHALL compute a confidence value for each Pattern as the mean over that Pattern's Problem_Records of the most recent Recall_Rating mapped to a numeric value, where Again maps to 0, Hard maps to 33, Good maps to 67, and Easy maps to 100.
3. THE Dashboard SHALL express each Pattern confidence value as its computed mean rounded to the nearest whole number, with a mean ending in exactly 0.5 rounded up, yielding a value from 0 to 100 inclusive.
4. WHEN at least one Pattern has an associated Problem_Record, THE Dashboard SHALL identify the Pattern with the lowest confidence value as the weak Pattern.
5. IF two or more Patterns share the lowest confidence value, THEN THE Dashboard SHALL identify the Pattern whose name is first in ascending lexicographic order among the tied Patterns as the weak Pattern.
6. THE Dashboard SHALL exclude every Problem_Record whose Pattern is empty from the per-Pattern count, from the Pattern confidence computation, and from the weak Pattern identification.
7. WHERE no Problem_Record with a non-empty Pattern exists, THE Dashboard SHALL display an empty pattern-coverage indication.

### Requirement 9: Difficulty Mix Dashboard

**User Story:** As a candidate, I want to see my easy, medium, and hard ratio, so that I know whether I am avoiding hard problems.

#### Acceptance Criteria

1. WHEN the user opens the Dashboard, THE Dashboard SHALL display, for each of the three Problem_Difficulty values (Easy, Medium, Hard), a count of the Problem_Records having that Problem_Difficulty value, displaying a count of 0 for any Problem_Difficulty value held by no Problem_Record.
2. WHILE at least one Problem_Record exists, WHEN the user opens the Dashboard, THE Dashboard SHALL display a percentage for each Problem_Difficulty value, calculated as that Problem_Difficulty value's count divided by the total Problem_Record count, multiplied by 100, and rounded to the nearest whole number with exact halves rounded up, producing a value from 0 to 100 inclusive.
3. WHILE at least one Problem_Record exists, WHEN the user opens the Dashboard, THE Dashboard SHALL display the three Problem_Difficulty percentages such that they sum to exactly 100, allocating the difference between 100 and the sum of the independently rounded percentages to the Problem_Difficulty value with the largest count, and resolving ties by the order Hard, then Medium, then Easy.
4. IF no Problem_Record exists, THEN THE Dashboard SHALL NOT display any Problem_Difficulty percentage value.

### Requirement 10: Volume and Study Streak

**User Story:** As a candidate, I want to see my problems per week and my study streak, so that I can sustain momentum.

#### Acceptance Criteria

1. WHEN the user opens the Dashboard, THE Dashboard SHALL display the count of Problem_Records logged in each of the trailing 8 calendar weeks, where the trailing 8 calendar weeks are the current in-progress calendar week together with the 7 immediately preceding calendar weeks, each calendar week begins on Monday and ends on the following Sunday, and each Problem_Record is counted in the calendar week containing the local date on which it was logged.
2. THE Dashboard SHALL evaluate the current date, each calendar day, and each calendar week boundary using the user's local time zone.
3. WHEN the user opens the Dashboard, THE Dashboard SHALL display the Study_Streak, computed as the number of consecutive calendar days, counting backward from and including the current date, on which at least one Problem_Record was logged or reviewed, ending at the first earlier calendar day on which no Problem_Record was logged or reviewed.
4. IF no Problem_Record was logged or reviewed on the current date, THEN THE Dashboard SHALL set the Study_Streak to 0.
5. IF no Problem_Record was logged during one of the trailing 8 calendar weeks, THEN THE Dashboard SHALL display a count of 0 for that week.

### Requirement 11: Overall Readiness Score

**User Story:** As a candidate, I want a single readiness percentage with a "focus here next" callout, so that I know my overall standing and what to prioritize.

#### Acceptance Criteria

1. WHEN the user opens the Dashboard, THE Dashboard SHALL compute and display a Readiness_Score as a whole number from 0 to 100 inclusive, obtained by rounding the weighted sum of the components to the nearest whole number and rounding a value with a fractional part of exactly 0.5 up to the next whole number.
2. THE Dashboard SHALL compute the Readiness_Score as the weighted sum of the coverage component weighted 0.5, the difficulty component weighted 0.3, and the volume component weighted 0.2, where each component is expressed on a 0 to 100 scale and each component value is combined without intermediate rounding before the Readiness_Score is rounded.
3. THE Dashboard SHALL compute the coverage component as the mean of the Pattern confidence values across all Patterns.
4. THE Dashboard SHALL compute the difficulty component as the percentage of Problem_Records whose Problem_Difficulty is Medium or Hard.
5. THE Dashboard SHALL compute the volume component as the smaller of 100 and the count of Problem_Records logged in the trailing 4 calendar weeks divided by 40 and multiplied by 100.
6. WHEN the user opens the Dashboard and at least one Problem_Record exists, THE Dashboard SHALL display a "focus here next" recommendation that names the component, among coverage, difficulty, and volume, whose weighted contribution to the Readiness_Score is the smallest, where a component's weighted contribution equals its weight multiplied by its 0 to 100 component value.
7. IF two or more components share the smallest weighted contribution to the Readiness_Score, THEN THE Dashboard SHALL select the component for the "focus here next" recommendation in the priority order of coverage first, then difficulty, then volume.
8. IF the component selected for the "focus here next" recommendation is the coverage component and at least one Pattern has an associated Problem_Record, THEN THE Dashboard SHALL name the weak Pattern, as defined in Requirement 8, as the subject of the "focus here next" recommendation rather than the coverage component.
9. WHERE no Problem_Record exists, THE Dashboard SHALL display a Readiness_Score of 0 and SHALL display an empty-state indication in place of the "focus here next" recommendation.

### Requirement 12 (Optional): System-Design Topic Checklist

**Priority:** Optional / lower-priority. Build only if time remains after Requirements 1 through 11.

**User Story:** As a candidate, I want to track system-design topics with a confidence rating, so that I can prepare the system-design pillar.

#### Acceptance Criteria

1. WHEN the user adds a system-design topic with a name, THE Interview_Prep_Tracker SHALL create a system-design topic record with a confidence rating initialized to 0, and SHALL persist the record in the Data_Store.
2. WHEN the user sets a confidence rating that is a whole number from 0 to 5 inclusive for a system-design topic, THE Interview_Prep_Tracker SHALL store the confidence rating with the system-design topic record.
3. THE Interview_Prep_Tracker SHALL accept a confidence rating as a whole number from 0 to 5 inclusive, where a confidence rating of 0 represents no confidence.
4. WHEN the user opens the system-design checklist, THE Interview_Prep_Tracker SHALL display each system-design topic with the topic name and the confidence rating of the system-design topic.
5. IF the user adds a system-design topic without a name or with a name that contains only whitespace, THEN THE Interview_Prep_Tracker SHALL reject the submission and return a validation error that identifies the missing name.
6. IF the user adds a system-design topic with a name that matches the name of an existing system-design topic, ignoring case and ignoring leading and trailing whitespace, THEN THE Interview_Prep_Tracker SHALL reject the submission and return a validation error that identifies the duplicate name.
7. IF the user sets a confidence rating that is not a whole number from 0 to 5 inclusive, THEN THE Interview_Prep_Tracker SHALL reject the change and return a validation error that identifies the invalid confidence rating.

### Requirement 13 (Optional): STAR Story Bank

**Priority:** Optional / lower-priority. Build only if time remains after Requirements 1 through 11.

**User Story:** As a candidate, I want to store behavioral STAR stories tagged by competency, so that I can prepare the behavioral pillar and find gaps.

#### Acceptance Criteria

1. WHEN the user adds a STAR story with a title and a competency tag, THE Interview_Prep_Tracker SHALL create a STAR story record and persist the record in the Data_Store.
2. WHEN the user requests stories for a competency, THE Interview_Prep_Tracker SHALL display every STAR story record whose competency tag matches the requested competency using case-insensitive matching.
3. WHERE a competency in the Expected_Competencies has no STAR story record whose competency tag matches it using case-insensitive matching, THE Interview_Prep_Tracker SHALL identify that competency as a behavioral gap.
4. IF the user adds a STAR story without a title, THEN THE Interview_Prep_Tracker SHALL reject the submission and return a validation error that identifies the missing title.
5. IF the user adds a STAR story without a competency tag, THEN THE Interview_Prep_Tracker SHALL reject the submission and return a validation error that identifies the missing competency tag.

### Requirement 14 (Optional): Company-Specific View

**Priority:** Optional / lower-priority. Build only if time remains after Requirements 1 through 11.

**User Story:** As a candidate, I want to view my progress for a specific company, so that I can focus on a target employer.

#### Acceptance Criteria

1. WHEN the user selects a company, THE Interview_Prep_Tracker SHALL display every Problem_Record whose company tag matches the selected company without regard to letter case.
2. WHEN the user selects a company, THE Interview_Prep_Tracker SHALL display the count of Problem_Records grouped by Pattern, including only the Problem_Records whose company tag matches the selected company without regard to letter case.
3. WHERE no Problem_Record's company tag matches the selected company without regard to letter case, THE Interview_Prep_Tracker SHALL display an empty-result indication.

### Requirement 15 (Optional): Weakness Report

**Priority:** Optional / lower-priority. Build only if time remains after Requirements 1 through 11.

**User Story:** As a candidate, I want patterns ranked by failure rate, so that I can target my weakest areas first.

#### Acceptance Criteria

1. THE Interview_Prep_Tracker SHALL compute, for each Pattern that has at least one associated Problem_Record, a failure rate equal to the count of that Pattern's Problem_Records whose most recent Recall_Rating is Again divided by the total count of that Pattern's Problem_Records, expressed as a whole number from 0 to 100 inclusive.
2. WHEN the user opens the weakness report, THE Interview_Prep_Tracker SHALL display the Patterns that have at least one associated Problem_Record ordered by failure rate in descending order, breaking ties by the total count of the Pattern's Problem_Records in descending order and breaking any remaining ties by Pattern name in ascending alphabetical order.
3. WHERE no Problem_Record exists, THE Interview_Prep_Tracker SHALL display an empty weakness-report indication.

### Requirement 16 (Optional): Solution Snippets During Review

**Priority:** Optional / lower-priority. Build only if time remains after Requirements 1 through 11.

**User Story:** As a candidate, I want my past notes and solution snippets shown during a review, so that I can recall my previous approach.

#### Acceptance Criteria

1. WHEN the user opens a Problem_Record for review in the Review_Queue, THE Review_Queue SHALL keep the notes stored on the Problem_Record hidden.
2. WHEN the user requests to reveal the notes during a review, THE Review_Queue SHALL display the notes stored on the Problem_Record.
3. IF the user requests to reveal the notes AND the Problem_Record's notes attribute is an empty string, THEN THE Review_Queue SHALL display an empty-notes indication.

### Requirement 17 (Optional): Browser Extension One-Click Log

**Priority:** Optional / lower-priority. Build only if time remains after Requirements 1 through 11.

**User Story:** As a candidate, I want to log a problem in one click from the problem page, so that logging adds no friction to my daily loop.

#### Acceptance Criteria

1. WHEN the user triggers a one-click log from a supported problem page, THE Interview_Prep_Tracker SHALL pre-fill the title and URL from the problem page.
2. WHEN the user confirms a one-click log that passes the validation rules defined in Requirement 1, THE Problem_Logger SHALL create a Problem_Record using the pre-filled attributes and the submitted Recall_Rating and SHALL persist the Problem_Record in the Data_Store.
3. IF the one-click log cannot extract the title or cannot extract the URL from the problem page, THEN THE Interview_Prep_Tracker SHALL reject the one-click log, SHALL NOT create a Problem_Record, and SHALL return an error indicating which of the title or the URL could not be extracted.
4. WHERE the user does not submit a Problem_Difficulty, Pattern, company tag, time taken, or notes when confirming a one-click log, THE Problem_Logger SHALL create the Problem_Record with each omitted attribute set to an empty value.
5. IF the user confirms a one-click log with a submitted Recall_Rating that is not one of Again, Hard, Good, or Easy, THEN THE Problem_Logger SHALL reject the one-click log, SHALL NOT create a Problem_Record, and SHALL return a validation error that identifies the invalid Recall_Rating.

### Requirement 18 (Optional): Time-Tracking Import

**Priority:** Optional / lower-priority. Build only if time remains after Requirements 1 through 11.

**User Story:** As a candidate, I want study-session time imported from my separate Pomodoro project, so that my streak and volume reflect actual study time.

#### Acceptance Criteria

1. WHEN the user imports session data from the external time-tracking source, THE Interview_Prep_Tracker SHALL persist each valid imported session in the Data_Store with its calendar date and its duration in whole minutes.
2. WHEN the Dashboard computes the Study_Streak, THE Dashboard SHALL count a calendar date as an active day if at least one session was imported for that date, including a session of zero duration, in addition to any date on which a Problem_Record was logged or reviewed.
3. IF the external time-tracking source is unavailable during an import, THEN THE Interview_Prep_Tracker SHALL return an error and SHALL retain the previously recorded session data.
4. IF imported session data contains a session entry with a missing or invalid calendar date, or with a duration that is not a whole number of minutes from 0 to 1440 inclusive, THEN THE Interview_Prep_Tracker SHALL reject that session entry, exclude the rejected entry from the recorded session data, and return a validation error that identifies the rejected entry.
5. WHEN the user re-imports session data that has already been imported, THE Interview_Prep_Tracker SHALL leave the recorded session data unchanged so that no duplicate session is recorded.
