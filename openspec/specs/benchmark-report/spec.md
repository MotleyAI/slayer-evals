# benchmark-report Specification

## Purpose
Turns a run's results into a readable markdown report — where agents do and do not answer with a single SLayer
query, and why — and publishes the baseline with the repository.

## Requirements

### Requirement: Run report
Every outcome count in the report SHALL be a cell reading *correct / single query / both* — the numbers of trials whose
verdict was `correct`, `single_query`, and both (passed) — and the report SHALL say so once. The report SHALL show the
run metadata (SLayer and SDK versions, model, mode, N, budgets, auth mode, tool-search mode, date, and when a Motley
profile ran, the Motley URL and the MCP server info `initialize` reported), where the SLayer version is the one the
results lines carry or, when they carry several, each version with its trial count; when the run metadata records
served surfaces, a table of each profile's MCP servers with their tool count, tool-list characters and instructions
characters; a headline pivot with one row per suite (`capability`, `combo`, `trap`, `jaffle`, listing only suites the
run holds trials of) plus an **all** row, one column per profile (and per model when the run has several), each cell
an outcome cell, a trials column when every cell of the row has the same number of trials and otherwise each cell
followed by "of <trials>", stating that `correct` is the cross-profile comparison; a tokens pivot of the same rows and
columns whose cells read pass rate · tokens per task · tokens per pass, where tokens are a trial's total tokens, tokens
per task the mean over the cell's trials and tokens per pass the cell's total over its passes ("—" without passes); a
pivot of the same shape with one row per pitfall kind; and per profile and model a table of rows Q1–Q27 with tasks,
trials, an outcome cell, and counts of the trace flags (`slayer_sql` included), where a task counts under every row it
covers and the table says so; the pitfall and row tables SHALL count `bench` trials only. When the run holds `jaffle`
trials the report SHALL have a Jaffle section with a table of each `jaffle` task by profile and model with trials and
an outcome cell, stating that the raw-SQL profile receives the business rules in its system prompt while the SLayer and
Motley profiles must find them through search. Each Motley profile's section SHALL state that Motley's `query` cannot
yet run a saved query by name with `refine`, so saved-query tasks are answered with one inline query. Each profile and
model's per-task table SHALL show the task's suite and covers, trials (`repeat`) or attempts (`until-pass`), an outcome
cell, pass^N for `repeat` or first-try and eventual passes for `until-pass`, and the measures: tokens, turns, calls,
help reads, argument errors, failed queries before the first success, and the first correct call with its elapsed time,
as means over the task's trials when it has several, and "—" for a measure no trial of the task recorded (tokens come
from usage and are always shown). The report SHALL have a struggle-signals section with a legend defining each signal
and the exploration threshold, and a table with one row per task where some scored trial raised a signal and one
column per profile (and per model when the run has several), each cell listing the signals raised with a count when
more than one trial raised one. Then xfail trials in their own section with their issue key and an outcome cell; totals
of tokens, cost and duration; and for every failed trial its unmet criteria with reasons and a digest of its SLayer,
Motley and `sql` calls, each call line with its estimated result tokens when the trace records them, the report noting
once that these are estimates. Rows Q19 and Q22 SHALL appear as not covered. A single-trial run SHALL be labelled as a
single-trial snapshot.

#### Scenario: Report from results
- **WHEN** a report is generated from a results file with passes and failures in three profiles
- **THEN** the outcome cells per suite, pitfall, row and profile equal the counts in the results, and each failure appears with its reasons

#### Scenario: Outcome cells
- **WHEN** a suite's `slayer` trials are 10, of which 9 are correct, 7 single query and 6 passed
- **THEN** the headline pivot's `capability` row has 10 trials and the `slayer` cell reads `9 / 7 / 6`

#### Scenario: Uneven trial counts
- **WHEN** a suite has 10 trials in `slayer` and 8 in `sql+python`
- **THEN** that row's cells each carry their own trial count, as in `9 / 7 / 6 of 10`

#### Scenario: Tokens pivot
- **WHEN** a cell's 4 trials used 10,000, 20,000, 30,000 and 40,000 total tokens and 2 of them passed
- **THEN** its tokens cell reads a pass rate of 50 %, 25,000 tokens per task and 50,000 tokens per pass, and a cell without passes shows "—" for tokens per pass

#### Scenario: Served surfaces and tool search in the header
- **WHEN** a report is generated for a run whose metadata records tool search off and served surfaces
- **THEN** the header shows tool search off and the served-surface table, and a run without recorded surfaces shows no such table

#### Scenario: Measures in the per-task table
- **WHEN** a task's two trials took 10 and 14 turns and only the second has a first correct call, at call 5 after 30 s
- **THEN** its row shows 12 turns and the first correct call, and a task from results without measures shows "—" for every measure but tokens

#### Scenario: Struggle signals
- **WHEN** a task's `slayer` trial raised `help_before_query` and two of its `slayer-sql` trials raised `repeated_error`
- **THEN** the struggle table has a row for the task with the help signal under `slayer` and the repeated-error signal with a count of 2 under `slayer-sql`, and a task without signals has no row

#### Scenario: Multi-row task counted per row
- **WHEN** a passing trial covers Q2 and Q4
- **THEN** it adds one trial and one pass to both the Q2 and the Q4 rows of its profile's table

#### Scenario: Jaffle trials in the report
- **WHEN** a report is generated from results holding `bench` and `jaffle` trials
- **THEN** the headline pivot has a `jaffle` row whose cells equal the `jaffle` trials' counts, the Jaffle section lists each `jaffle` task per profile and model with the business-rules note, and the row and pitfall tables' totals equal those of the `bench` trials alone

#### Scenario: Run without Jaffle
- **WHEN** a report is generated from results holding no `jaffle` trials
- **THEN** it has no `jaffle` headline row and no Jaffle section

#### Scenario: Until-pass report
- **WHEN** the results come from an `until-pass` run
- **THEN** the report shows attempts used, first-try and eventual passes instead of pass^N

#### Scenario: Report regenerates offline
- **WHEN** a report is generated twice from the same run directory
- **THEN** both reports are byte-identical, and no agent or network is involved

#### Scenario: Motley run report
- **WHEN** a report is generated for a run with `motley` trials
- **THEN** the metadata shows the Motley URL and MCP server info, the `motley` section states that saved queries cannot yet be run by name with `refine`, and a failed Motley call's digest names the bare error class

#### Scenario: Run without Motley
- **WHEN** a report is generated for a run without Motley profiles
- **THEN** it shows no Motley metadata rows and no Motley note

#### Scenario: New rows in the per-row table
- **WHEN** a report is generated from results holding a trial covering Q26 and one covering Q27
- **THEN** the per-row table has rows Q26 "Metrics without a join path" and Q27 "List columns" with those trials

#### Scenario: Mixed SLayer versions
- **WHEN** a results file holds 3 trials with SLayer version `1.1.0` and 2 with `1.2.0`
- **THEN** the report's SLayer version lists `1.1.0` with 3 trials and `1.2.0` with 2

### Requirement: Committed baseline
The repository SHALL include a baseline: the report, results and normalized traces of all tasks of every suite in the
five profiles `slayer`, `slayer+python`, `sql+python`, `motley` and `motley+python` with model Opus 5.5 in `repeat`
mode with N = 1, run in one or more runs, each trial carrying the SLayer version that answered it, with a later trial of
a task and profile replacing an earlier one; its report SHALL be the current renderer's output for its files; the
README SHALL summarise it per suite and profile, name the SLayer and Motley versions it ran on, and link to it, and
`docs/baseline-failures.md` SHALL break its failures down by profile and pitfall and, for the `jaffle` suite, by
business rule.

#### Scenario: Baseline is reproducible from its files
- **WHEN** the report is regenerated from the committed baseline results
- **THEN** it equals the committed baseline report

#### Scenario: Baseline covers every task
- **WHEN** the committed baseline results are read
- **THEN** they hold exactly one trial for every committed task, `jaffle` tasks included, in each of `slayer`, `slayer+python`, `sql+python`, `motley` and `motley+python`, and none in a flavoured profile
