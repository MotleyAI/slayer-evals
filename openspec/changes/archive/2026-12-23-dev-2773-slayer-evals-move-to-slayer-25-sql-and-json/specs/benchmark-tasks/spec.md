## MODIFIED Requirements

### Requirement: Task file format
Each task SHALL be one YAML file with: `id` (unique), `dataset` (`bench` by default, or `jaffle`), `covers` (required
on a `bench` task and forbidden on a `jaffle` task; on a `bench` task a non-empty list without duplicates, each entry
a covered row — one of Q1–Q18, Q20, Q21, Q23–Q27 — or a pitfall kind, with at least one row), `prompt` (a natural
language business question), `truth_sql` (DuckDB SQL over the task's built dataset), `slayer_query` (the intended
single SLayer query, in the argument shape of the SLayer MCP `query` tool, spelled as SLayer 2.x spells it), `compare`
(`keys`, `values`, `tolerance` default 1e-6, `ordered` default false, `columns_exact` default false, `null_as_zero`
default false, `extra_zero_rows` default false), `expect` (`match` by default, or `{error: <kind or list of kinds>,
message_any: [...]}` / `{warning: <kind or list of kinds>, message_any: [...]}`), `naive_sql` (one DuckDB statement or
a list of them; required iff `covers` holds a pitfall kind, forbidden otherwise), optional `uses_saved` (the saved
SLayer definitions the prompt names), optional `now` (a date: the trial's "today" for a relative-date task) and
optional `xfail` (an issue key with a reason, and optionally the `profiles` it applies to; without `profiles` it
applies to every profile). A task with `now` SHALL show the agent its prompt led by one sentence stating that date
(`Today is <weekday>, <day> <month> <year>.`), and its reference query and its trials outside the Motley profiles SHALL run on
SLayer's clock pinned to it. The pitfall kinds SHALL be the closed list `fan_out`, `count_after_join`, `chasm`, `bridge`, `non_unique_key`,
`outer_join_filter`, `not_in_null`, `count_outer_join`, `filtered_total`, `distinct_reagg`, `missing_periods`,
`filter_before_window`, `rows_window_gap`, `timestamp_bounds`, `avg_of_avgs`, `bucket_reaggregation`,
`count_after_unnest`, `unnest_fan_out`, `null_element`, `same_element_and`. Loading MUST reject a file with an unknown
key, a missing required key, an unknown dataset, a duplicate id, a `bench` task without `covers`, a `jaffle` task with
`covers`, an unknown or repeated `covers` entry, a `covers` without a row, row Q19 or Q22, a row outside Q1–Q27, a trap
without `naive_sql`, `naive_sql` on a task that is not a trap, a `now` that is not a date, or an `xfail` naming an
unknown profile.

#### Scenario: Valid task loads
- **WHEN** a well-formed task file is loaded
- **THEN** it yields a task whose fields equal the file's values, with defaults applied, dataset `bench` when the file names none, no `now`, and the agent's prompt equal to the task prompt

#### Scenario: Pinned today
- **WHEN** a task sets `now: 2026-01-15`
- **THEN** the agent's prompt is "Today is Thursday, 15 January 2026. " followed by the task prompt, and a `now` of `mid-January` is rejected

#### Scenario: Malformed task rejected
- **WHEN** a task file has an unknown key, lacks `truth_sql` or `slayer_query`, reuses another task's id, covers Q19, Q22 or Q28, covers only pitfalls, repeats a `covers` entry, names an unknown pitfall, has an `xfail` naming an unknown profile, or names an unknown dataset
- **THEN** loading fails with an error naming the file and the problem

#### Scenario: Covers tied to the dataset
- **WHEN** a `bench` task has no `covers`, or a `jaffle` task has one
- **THEN** loading fails naming the file and `covers`

#### Scenario: Naive SQL tied to traps
- **WHEN** a task covering `chasm` has no `naive_sql`, or a task covering only rows has one
- **THEN** loading fails naming the file and `naive_sql`

#### Scenario: Profile-scoped xfail loads
- **WHEN** a task file has `xfail: {issue: DEV-1951, reason: ..., profiles: [motley, motley+python]}`
- **THEN** the task's xfail applies to `motley` and `motley+python` only

#### Scenario: New rows and pitfalls accepted
- **WHEN** a task covers `[Q26]`, and a trap covers `[Q27, null_element]` with `naive_sql`
- **THEN** both load

### Requirement: Prompts are capability-neutral
A task prompt, as the agent sees it, MUST NOT name SLayer DSL features or syntax (for example `partition_by`,
`time_shift`, `cumsum`, `window=`, `rank(`, `refine`, `source_model`, `multi-stage`, `contains(`, `contains_any`,
`contains_all`, `length(`, `collect(`, `unnest`), nor hint at a pitfall's mechanism (for example `join`, `duplicate`,
`double count`, `fan-out`, `chasm`, `null`, `not in`, `counted once`, `count each`). Deny-list entries SHALL match as
whole words or phrases, case-insensitively, so that ordinary words containing them (such as `adjoining`) pass; an entry
ending in `(` matches only when the parenthesis follows. The check SHALL run over every committed task.

#### Scenario: Leaky prompt detected
- **WHEN** a task's prompt contains a DSL keyword or a pitfall hint from the deny list
- **THEN** the task-suite check fails naming that task and keyword

#### Scenario: Embedded word passes
- **WHEN** a prompt says "adjoining regions"
- **THEN** the check does not flag `join`

#### Scenario: List function syntax detected, prose passes
- **WHEN** one prompt says "customers where contains(tags, 'vip')" and another says "whose tag list contains vip, by length of stay"
- **THEN** the first is flagged for `contains(` and the second is not flagged

#### Scenario: Date sentence passes
- **WHEN** a task with `now` is checked
- **THEN** its date sentence raises no deny-list hit

### Requirement: Task proofs
Every task's `slayer_query` SHALL be run through SLayer, in process, on the task's built store and database, with
SLayer's clock pinned to the task's `now` when it has one and unpinned otherwise (a `SLAYER_NOW` in the host
environment MUST NOT reach it): for a `match` task its result MUST match the truth under the task's `compare`; for an
error or warning task it MUST raise or warn with one of the expected kinds, the kind of an error being the class of
the SLayer error underneath every tool-error wrapper. A reference query whose result carries SLayer's
`deprecated_input` warning MUST fail its proof, naming the task. Every `naive_sql` statement SHALL run on the built
database, return a table whose columns resolve against the truth's, and MUST NOT match the truth. For every covered row
that has DSL markers (for example Q2 and Q3 `partition_by`, Q4 `time_shift`, `cumsum` or `change`, Q11 `window=`, Q14
`rank(`, Q16 `extensions` or `iif(`, Q27 `contains`, `.value`, `length(` or `collect(`), the `slayer_query` MUST contain one of
that row's markers. Every `uses_saved` entry MUST name a saved definition in the task's store template.

#### Scenario: Reference query answers the task
- **WHEN** the proofs run over the committed tasks
- **THEN** every `slayer_query` result, on its task's dataset, matches its truth or produces the expected kind

#### Scenario: Reference runs on the task's pinned clock
- **WHEN** the host sets `SLAYER_NOW=2024-07-04` and the proofs run a "last month" reference query for tasks with `now` 2025-02-10, 2025-07-01 and none
- **THEN** the first returns January 2025, the second June 2025, the third runs on the real clock, and the host's `SLAYER_NOW` is unchanged afterwards

#### Scenario: Error kind under the wrappers
- **WHEN** a reference query for a task expecting `TimeDimensionFieldError` raises it inside SLayer's tool-error wrappers
- **THEN** the proof reads the kind `TimeDimensionFieldError` and passes

#### Scenario: Deprecated spelling fails the proof
- **WHEN** a task's `slayer_query` uses `source_model`, so its result carries a `deprecated_input` warning
- **THEN** the proof fails naming the task

#### Scenario: Dead trap detected
- **WHEN** a trap's `naive_sql` returns the truth on the built database
- **THEN** the proof fails naming the task

#### Scenario: Mislabelled cover detected
- **WHEN** a task covers Q14 but its `slayer_query` contains no ranking marker
- **THEN** the proof fails naming the task and Q14

#### Scenario: List row without a list construct
- **WHEN** a task covers Q27 but its `slayer_query` uses none of `contains`, `.value`, `length(` or `collect(`
- **THEN** the proof fails naming the task and Q27
