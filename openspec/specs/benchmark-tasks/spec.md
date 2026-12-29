# benchmark-tasks Specification

## Purpose
Defines what a benchmark task is — a business question with machine-checkable truth, worded so that one SLayer query
using the row's capability answers it — and how tasks are loaded and their truth computed and pinned.

## Requirements

### Requirement: Task file format
Each task SHALL be one YAML file with: `id` (unique), `dataset` (`bench` by default, or `jaffle`), `covers` (required
on a `bench` task and forbidden on a `jaffle` task; on a `bench` task a non-empty list without duplicates, each entry
a covered row — one of Q1–Q18, Q20, Q21, Q23–Q27, Q29, Q30, C14, C17, C19, C20, C21, C25, C26 — or a pitfall kind, with
at least one row), `prompt` (a natural language business question), and optional `holdout` (default false), `now` (a
date: the trial's "today" for a relative-date task) and `xfail` (an issue key with a reason, and optionally the
`profiles` it applies to; without `profiles` it applies to every profile).

A task is either a question or a lookup. A lookup is a task that covers C26; every other task is a question.

A question SHALL also have `truth_sql` (DuckDB SQL over the task's built dataset), `slayer_query` (the intended single
SLayer query, in the argument shape of the SLayer MCP `query` tool, spelled as SLayer 2.x spells it), `compare`
(`keys`, `values`, `tolerance` default 1e-6, `ordered` default false, `columns_exact` default false, `null_as_zero`
default false, `extra_zero_rows` default false), `expect` (`match` by default, or `{error: <kind or list of kinds>,
message_any: [...]}` / `{warning: <kind or list of kinds>, message_any: [...]}`, where a warning expectation MAY add
`answer: match`: the answer is then a table that must match as well), `naive_sql` (one DuckDB statement or a list of
them; required iff `covers` holds a pitfall kind or C25, forbidden otherwise), optional `uses_saved` (the saved SLayer
definitions the prompt names), optional `requires_args` (names of top-level arguments of the `query` tool that the
answering call must pass; only on a task that expects a table) and optional `many_rows` (default false: the task
deliberately has a truth of more than 20 rows). A question MUST NOT have `lookup`.

A lookup SHALL have `lookup`: `kind` (`field`, `dataset` or `metric`), `reference` (the name the agent must give:
`<dataset>` for a dataset, `<dataset>.<name>` for a field or a saved metric) and optional `accept` (further spellings
counted as right, each of which MUST be the reference with one or more dotted path segments in front of it). A lookup
MUST NOT have `truth_sql`, `slayer_query`, `compare`, `expect`, `naive_sql`, `uses_saved`, `requires_args` or
`many_rows`, and MUST NOT cover a pitfall kind or C25.

A task with `now` SHALL show the agent its prompt led by one sentence stating that date
(`Today is <weekday>, <day> <month> <year>.`), and its reference query and its trials outside the Motley profiles SHALL
run on SLayer's clock pinned to it. The pitfall kinds SHALL be the closed list `fan_out`, `count_after_join`, `chasm`,
`bridge`, `non_unique_key`, `outer_join_filter`, `not_in_null`, `count_outer_join`, `filtered_total`, `distinct_reagg`,
`missing_periods`, `filter_before_window`, `rows_window_gap`, `timestamp_bounds`, `avg_of_avgs`,
`bucket_reaggregation`, `count_after_unnest`, `unnest_fan_out`, `null_element`, `same_element_and`, `utc_bucketing`,
`missing_inner_periods`, `additive_over_time`. Loading MUST reject a file with an unknown key, a missing required key,
an unknown dataset, a duplicate id, a `bench` task without `covers`, a `jaffle` task with `covers`, an unknown or
repeated `covers` entry, a `covers` without a row, row Q19, Q22, Q28 or Q31, any other row outside the covered list, a
trap or a C25 task without `naive_sql`, `naive_sql` on any other task, a question without `truth_sql` or
`slayer_query`, a question with `lookup`, a lookup without `lookup` or with a field it must not have, an `accept` entry
that does not end with the reference, `answer` on an error expectation, `requires_args` on a task that expects an
error or a bare warning, a `now` that is not a date, or an `xfail` naming an unknown profile.

#### Scenario: Valid task loads
- **WHEN** a well-formed task file is loaded
- **THEN** it yields a task whose fields equal the file's values, with defaults applied, dataset `bench` when the file names none, no `now`, `holdout` false, and the agent's prompt equal to the task prompt

#### Scenario: Pinned today
- **WHEN** a task sets `now: 2026-01-15`
- **THEN** the agent's prompt is "Today is Thursday, 15 January 2026. " followed by the task prompt, and a `now` of `mid-January` is rejected

#### Scenario: Malformed task rejected
- **WHEN** a task file has an unknown key, lacks `truth_sql` or `slayer_query`, reuses another task's id, covers Q19, Q22, Q28, Q31 or C13, covers only pitfalls, repeats a `covers` entry, names an unknown pitfall, has an `xfail` naming an unknown profile, or names an unknown dataset
- **THEN** loading fails with an error naming the file and the problem

#### Scenario: Covers tied to the dataset
- **WHEN** a `bench` task has no `covers`, or a `jaffle` task has one
- **THEN** loading fails naming the file and `covers`

#### Scenario: Naive SQL tied to traps
- **WHEN** a task covering `chasm` or a task covering C25 has no `naive_sql`, or a task covering only other rows has one
- **THEN** loading fails naming the file and `naive_sql`

#### Scenario: Profile-scoped xfail loads
- **WHEN** a task file has `xfail: {issue: DEV-1951, reason: ..., profiles: [motley, motley+python]}`
- **THEN** the task's xfail applies to `motley` and `motley+python` only

#### Scenario: New rows and pitfalls accepted
- **WHEN** tasks cover `[Q26]`, `[Q29]`, `[C19, C20]` and `[Q30, utc_bucketing]` (with `naive_sql`), and a trap covers `[Q27, null_element]` with `naive_sql`
- **THEN** all load

#### Scenario: Lookup loads
- **WHEN** a task covers `[C26]` with `lookup: {kind: field, reference: accounts.balance, accept: [customers.accounts.balance]}` and no `truth_sql` or `slayer_query`
- **THEN** it loads as a lookup with that reference and accepted spelling

#### Scenario: Malformed lookup rejected
- **WHEN** a task covering C26 has no `lookup`, or also has `truth_sql`, or has an `accept` entry `customers.credit` for the reference `accounts.balance`, or a task covering only Q5 has `lookup`
- **THEN** loading fails naming the file and the field

#### Scenario: Answer with a warning loads
- **WHEN** a task has `expect: {warning: unrelated_dataset, message_any: [overall], answer: match}`, and another has `expect: {error: SomeError, message_any: [x], answer: match}`
- **THEN** the first loads as a warning expectation whose answer must match, and the second is rejected naming `answer`

#### Scenario: Required arguments load
- **WHEN** a task has `requires_args: [variables]` and expects a table, and another has `requires_args: [variables]` and expects an error
- **THEN** the first loads and the second is rejected naming `requires_args`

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

### Requirement: Row coverage
The committed `bench` task set SHALL contain at least one task covering each of Q1–Q18, Q20, Q21, Q23–Q27, Q29, Q30,
C14, C17, C19, C20, C21, C25 and C26, and none covering Q19, Q22, Q28 or Q31; at least 12 trap tasks; and at least 2
tasks covering three or more rows. Tasks for Q21 and Q24 SHALL exercise only what SLayer supports for those rows. Rows
Q9 and Q18 SHALL include at least one refusal or warning task. Row Q27 SHALL have tasks for membership of one value, of
all of several values and of any of several values; entities per element value; distinct elements per group; the
element set per group; list length; and an aggregate over the elements of a numeric list; combo tasks pairing it with a
partitioned share, a time bucket with a change from the previous period, a top N per element, and an entity-level
measure next to an element aggregate; and traps for each of `count_after_unnest`, `unnest_fan_out`, `null_element` and
`same_element_and`. Each of the pitfall kinds `utc_bucketing`, `missing_inner_periods` and `additive_over_time` SHALL
have a trap. `jaffle` tasks SHALL NOT count towards any of these.

#### Scenario: Coverage check
- **WHEN** the task suite is loaded
- **THEN** every covered row (including Q26, Q27, Q29, Q30 and the C rows) has a `bench` task, Q19, Q22, Q28 and Q31 have none, Q9 and Q18 each have a task whose `expect` is an error or warning, there are at least 12 trap tasks, and at least 2 tasks cover three or more rows

#### Scenario: Uncovered new row detected
- **WHEN** a task set has no task covering Q27, or none covering C21
- **THEN** the coverage check fails naming that row

#### Scenario: Jaffle tasks outside coverage
- **WHEN** the coverage check runs over a task set holding `jaffle` tasks
- **THEN** it reports the same problems as over the `bench` tasks alone

### Requirement: Truth computation and snapshots
Truth SHALL be computed by running each question's `truth_sql` against the task's built dataset; a question's truth
values MUST NOT be hand-typed. The build SHALL write a truth snapshot per question (columns and rows), committed to the
repository, and a check MUST fail when regenerated truth differs from the committed snapshot. Writing snapshots SHALL
always cover every loaded question of every dataset, so that it never removes the snapshot of a task that still exists.
A lookup SHALL have no truth and no snapshot: computing truth, writing snapshots and checking them SHALL skip it, and a
snapshot named after a lookup SHALL be reported as stale. A truth result SHALL have at most 20 rows unless the task
sets `many_rows`, in which case it SHALL have between 21 and 1,000 rows.

#### Scenario: Snapshot drift detected
- **WHEN** the generator or a `truth_sql` changes so that a task's truth rows change
- **THEN** the snapshot check fails naming the task until the snapshot is regenerated explicitly

#### Scenario: Truth SQL error surfaces
- **WHEN** a task's `truth_sql` fails on its built dataset
- **THEN** truth computation fails naming the task and the database error

#### Scenario: Writing keeps every dataset's snapshots
- **WHEN** snapshots are written for a task set holding `bench` and `jaffle` tasks
- **THEN** there is exactly one snapshot per question of both datasets and the snapshot check then passes

#### Scenario: Lookups have no snapshot
- **WHEN** snapshots are written and checked for a task set holding two questions and a lookup
- **THEN** exactly the two questions have snapshots, the check passes, and it fails naming the lookup's id once a snapshot file of that name exists

#### Scenario: Truth size
- **WHEN** truths of 25 rows are checked for a task without `many_rows` and for one with it, and a truth of 12 rows for a task with `many_rows`
- **THEN** the first and the third are reported and the second is not

### Requirement: Task suites
Each task SHALL belong to exactly one suite, derived and never stored: `jaffle` if its dataset is `jaffle`; otherwise
`memory` if it covers C25; else `explore` if it covers C26; else `trap` if it covers a pitfall kind; else `combo` if it
covers two or more rows; else `capability`. Task files SHALL live under `tasks/capability/`, `tasks/combo/`,
`tasks/traps/`, `tasks/jaffle/`, `tasks/memory/` and `tasks/explore/` according to their suite. A task MUST NOT cover
both C25 and C26, and a task covering C25 MUST NOT cover a pitfall kind.

#### Scenario: Suite derivation
- **WHEN** tasks covering `[Q4]`, `[Q2, Q4]`, `[Q6, fan_out]`, `[C25]` and `[C26]`, and a `jaffle` task, are loaded
- **THEN** their suites are `capability`, `combo`, `trap`, `memory`, `explore` and `jaffle`

#### Scenario: Misplaced file
- **WHEN** a task whose suite is `trap` sits under `tasks/combo/`, a `memory` task sits under `tasks/capability/`, or a `jaffle` task sits outside `tasks/jaffle/`
- **THEN** the task-suite check fails naming the file

#### Scenario: Memory and explore do not mix
- **WHEN** a task covers `[C25, C26]`, or `[C25, fan_out]`
- **THEN** loading fails naming the file and `covers`

### Requirement: Task proofs
Every question's `slayer_query` SHALL be run through SLayer, in process, on the task's built store and database, with
every datasource of the store pointing at the built database, and with SLayer's clock pinned to the task's `now` when
it has one and unpinned otherwise (a `SLAYER_NOW` in the host environment MUST NOT reach it): for a `match` task its
result MUST match the truth under the task's `compare`; for an error or warning task it MUST raise or warn with one of
the expected kinds, the kind of an error being the class of the SLayer error underneath every tool-error wrapper; for
a warning task whose answer must match, it MUST do both. A reference query whose result carries SLayer's
`deprecated_input` warning MUST fail its proof, naming the task. A reference result that SLayer cut short MUST fail its
proof, so the reference of a `many_rows` task sets a limit covering its truth. A task's `slayer_query` MUST pass a
non-empty value for every name in its `requires_args`. Every `naive_sql` statement, of a trap and of a memory task
alike, SHALL run on the built database, return a table whose columns resolve against the truth's, and MUST NOT match
the truth. For every covered row that has DSL markers (for example Q2 and Q3 `partition_by`, Q4 `time_shift`, `cumsum`
or `change`, Q11 `window=`, Q14 `rank(` or `consecutive_periods`, Q16 `extensions` or `iif(`, Q17 `aov` or
`period_share`, Q23 `refine` or `variables`, Q27 `contains`, `.value`, `length(` or `collect(`, Q29 a `sql` statement
or `joins`, Q30 `time_zone` or `TIME`, C14 `fiscal_year` or `quarter_hour`, C19 and C20 `time_spine`), the
`slayer_query` MUST contain one of that row's markers. Every `uses_saved` entry MUST name a saved definition in the
task's store template.

Every lookup SHALL be proven on the built store template and database: its `reference` MUST name an existing dataset
(`kind: dataset`), an existing field of an existing dataset (`kind: field`) or an existing saved metric of an existing
dataset (`kind: metric`); for `field` and `dataset` the reference MUST also name a column of a table, or a table, of
the built database, so that the raw-SQL profile can give the same answer.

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

#### Scenario: Memory task whose rule changes nothing
- **WHEN** a memory task's `naive_sql`, the answer that ignores the rule, returns the truth on the built database
- **THEN** the proof fails naming the task

#### Scenario: Mislabelled cover detected
- **WHEN** a task covers Q14 but its `slayer_query` contains neither a ranking nor a streak marker
- **THEN** the proof fails naming the task and Q14

#### Scenario: List row without a list construct
- **WHEN** a task covers Q27 but its `slayer_query` uses none of `contains`, `.value`, `length(` or `collect(`
- **THEN** the proof fails naming the task and Q27

#### Scenario: Answer with a warning proven on both
- **WHEN** a task expects a warning with a matching answer, and its reference result matches the truth but carries no such warning, or carries the warning but does not match
- **THEN** the proof fails naming the task

#### Scenario: Reference lacks a required argument
- **WHEN** a task sets `requires_args: [variables]` and its `slayer_query` passes no `variables`, or an empty object
- **THEN** the proof fails naming the task and `variables`

#### Scenario: Truncated reference detected
- **WHEN** a `many_rows` task's reference query sets no limit, so SLayer returns the first 20 rows
- **THEN** the proof fails naming the task

#### Scenario: Reference reads the second datasource
- **WHEN** a task's `slayer_query` names the `archive` datasource
- **THEN** the proof runs it on the built database and compares its result with the truth

#### Scenario: Lookup reference missing from the store
- **WHEN** a lookup of kind `field` names `accounts.balanse`, or a lookup of kind `metric` names a field that is not a saved metric
- **THEN** the proof fails naming the task and the reference

#### Scenario: Lookup reference absent from the database
- **WHEN** a lookup of kind `dataset` names a dataset of the store that is no table of the built database
- **THEN** the proof fails naming the task

### Requirement: Jaffle tasks
The committed task set SHALL hold 24 `jaffle` tasks, one per question of Yann's nao-vs-Motley experiment (first set
q01–q12, complex set c01–c12), with ids `j-<question id>-<slug>` (for example `j-q01-stores`). Each prompt SHALL be
the question's text verbatim followed by an answer-shape sentence that fixes only the answer's rows, columns, units
and invented labels and states no business rule (no tax basis, data cut-off, money unit of the source data, new
customer or same-store definition). Each `truth_sql` SHALL be the question's reference SQL adapted only to that shape.
Each SHALL have a `slayer_query` answering it on the Jaffle store.

#### Scenario: All 24 questions present
- **WHEN** the task set is loaded
- **THEN** it holds exactly 24 `jaffle` tasks, one for each of q01–q12 and c01–c12

#### Scenario: Prompt starts with the verbatim question
- **WHEN** each `jaffle` task's prompt is compared with the source question text
- **THEN** the prompt begins with that text unchanged

### Requirement: Hold-out split
A third of the tasks of each suite SHALL carry `holdout: true`: for a suite of n tasks, exactly n / 3 rounded to the
nearest whole number. The task-suite check MUST fail naming every suite whose count differs. The marks SHALL be drawn
once per suite, from the suite's ids in sorted order with a fixed seed, and then committed; a task added later gets its
mark from its author, within the same count rule.

#### Scenario: Balanced split passes
- **WHEN** the task-suite check runs over a set with 6 capability tasks of which 2 are hold-out and 3 memory tasks of which 1 is hold-out
- **THEN** it reports no hold-out problem

#### Scenario: Unbalanced suite detected
- **WHEN** a suite of 6 tasks has 1 or 3 hold-out tasks
- **THEN** the check fails naming the suite, the count found and the count required

#### Scenario: Committed tasks are split
- **WHEN** the task-suite check runs over the committed tasks
- **THEN** every suite, `jaffle`, `memory` and `explore` included, has its third marked hold-out

### Requirement: Tasks for the 2.2 to 2.5 capabilities
The committed `bench` task set SHALL hold, each as its own task:
- revenue and event count per month on one time axis (C19 with Q26);
- for Q29: customers who ordered in both of two years; totals of two unrelated facts in one table, labelled by kind;
  and, per order of a filtered set, an amount from another fact of the same customer dated later, whose prompt does not
  use the word "join";
- for Q30: events per hour of a named time zone on one day of that zone, as a `utc_bucketing` trap; and events at or
  after a time of day on any day; both prompts stating that the timestamps are recorded in UTC;
- for Q26: a count per group next to the total of an unrelated fact, expecting the `unrelated_dataset` warning with a
  matching answer;
- a saved metric used in a filter and in the order; a saved metric inside an aggregate over a finer grain; rows
  compared with an aggregate of their group; a cohort taken from each customer's first order; an aggregate restricted
  to some rows next to an unrestricted one; a metric that reads another metric's alias and a rank that reads that one;
  a top N per group ordered by two keys, on data with a tie at the cut; a saved metric that divides a total by the
  total of its period, used by period and one other grouping (naming it in `uses_saved`); an average over inner periods with the empty ones counted as 0, as a
  `missing_inner_periods` trap; two aggregates over the same inner period totals; and a saved query with a
  placeholder, run for a given value, with `uses_saved` and `requires_args: [variables]`;
- a run of consecutive periods across an empty period (Q14 with C20); two facts per period across a period where one
  is empty (C19 with C20);
- a balance summed over accounts at each period end, as an `additive_over_time` trap (C21);
- a custom fiscal period next to the prior one (C14 with Q4); a sub-hour custom bucket with the empty buckets shown
  (C14 with C20);
- the largest records behind the top group of an aggregate (C17).

#### Scenario: Required tasks present
- **WHEN** the committed task set is loaded
- **THEN** it holds a task for each item above, with the covers, pitfall kind, `uses_saved`, `requires_args` and expectation stated for it

#### Scenario: Joined-population prompt is clean
- **WHEN** the prompt of the Q29 task about a later amount of the same customer is checked
- **THEN** it raises no deny-list hit

### Requirement: Memory tasks
The committed task set SHALL hold three `memory` tasks, each a question whose truth follows a business rule saved as a
memory in the bench store and whose `naive_sql` is the answer that ignores the rule: one whose rule defines a term, one
whose rule excludes rows, and one whose rule fixes a unit or a cut-off date. The term each rule is about SHALL appear
in no prompt of any other task.

#### Scenario: Three memory tasks
- **WHEN** the committed task set is loaded
- **THEN** it holds exactly three tasks of suite `memory`, each with a `naive_sql`

#### Scenario: Rule terms are private to their task
- **WHEN** each bench rule's term is searched in the prompts of all other committed tasks
- **THEN** it is found in none

### Requirement: Explore tasks
The committed task set SHALL hold three `explore` tasks, one per lookup kind: the field that holds a business concept,
the dataset that holds one, and the saved metric that expresses one. For each, the bench store SHALL hold at least two
other entities of the same kind that a reader could mistake for the answer, and the prompt SHALL name the concept in
business words that are not the reference's own name. The concept SHALL appear in no prompt of any other task.

#### Scenario: Three explore tasks
- **WHEN** the committed task set is loaded
- **THEN** it holds exactly three tasks of suite `explore`, of kinds `field`, `dataset` and `metric`

#### Scenario: Prompt does not give the name away
- **WHEN** an explore task's prompt is compared with its reference
- **THEN** the prompt contains neither the reference nor its last segment

### Requirement: Tasks for the SQL-flavour server
The committed `bench` task set SHALL hold, each as its own task, proven on the pinned SLayer release:
- a ratio over a range condition between two datasets that no relationship expresses, with a second fact reached
  through one of them, as a `chasm` trap covering Q29;
- the saved average-order-value metric read across a one-to-many relationship, as a `fan_out` trap covering Q17;
- a question whose usual SQL function SLayer does not have (a formatted period label), covering Q21;
- a `many_rows` question, covering Q4;
- a question on a table whose name exists in both datasources of the bench store, covering Q8, whose reference names
  the datasource.

#### Scenario: SQL-flavour tasks present
- **WHEN** the committed task set is loaded
- **THEN** it holds a task for each item above, and exactly one committed task sets `many_rows`
