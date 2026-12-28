## Why

The benchmark's tasks cover what SLayer could do around 1.x. SLayer 2.2 to 2.5 added set queries and explicit joins,
time zones, relative partitions, filled inner periods, nested aggregates, variables, custom calendars on a spine,
semi-additive measures and agent memories, and none of that is tested through the MCP surface. The surface tuning of
DEV-2065 also needs a hold-out part of the suite, so that a gain that does not carry over can be seen as overfitting,
and the SQL-flavour MCP server of DEV-2882 needs task shapes that target each cut it makes.

## What Changes

- 35 new tasks, 129 in all:
  - 24 query tasks for the new matrix rows (Q29, Q30, C14, C17, C19, C20, C21), the release-note features and a Q26
    task whose answer comes with a warning;
  - 3 memory tasks, whose answer depends on a rule saved in the store;
  - 3 explore tasks, answered by naming a field, a dataset or a saved metric;
  - 5 tasks for the SQL-flavour server: a range join with a ratio, a saved metric read across a one-to-many
    relationship, a question whose natural function SLayer lacks, an answer of more than 20 rows, and a table whose
    name exists in two datasources.
- Two new suites, `memory` and `explore`, derived from `covers` like the others.
- Three grading kinds:
  - entity answer: a lookup task is correct when the submission names its reference;
  - required argument: the single-query criterion also needs the answering call to have passed given arguments;
  - answer plus warning: the table must match and the warning must be surfaced.
- A trace flag `written_join`.
- A hold-out split: a third of each suite carries `holdout: true`; a run can select the tuning part, the hold-out
  part or all; results and the report show the split.
- A run option `--toolset all|query`, passed to every SLayer server of the run.
- Dataset additions: an account-balance snapshot table, decoy tables, a second datasource `archive` over a second
  schema of the same database file, `events.event_ts` declared as UTC, a saved "share of period total" metric, a saved
  query with a `{tier}` placeholder, bench memories and their plain-text rules.
- Architecture principles 5 and 7 are reworded for lookup tasks.
- The committed baseline stays as run; its requirement no longer demands every committed task.

Not in this change: tasks where the agent edits the store, with store-state and per-task-setup grading (DEV-2833);
Ossie conformance; Q31; Q28 as a task; any agent run.

## Capabilities

### New Capabilities

None.

### Modified Capabilities

- `benchmark-tasks`: new rows, pitfall kinds and task fields; lookup tasks; the `memory` and `explore` suites; proofs
  for lookups and memory tasks; row coverage of the new rows; the hold-out split; the required new tasks.
- `grading`: lookup verdicts, required arguments, answer plus warning, the `written_join` flag, automatic failure of a
  metric lookup in raw SQL.
- `benchmark-dataset`: the new tables, the second datasource, the UTC declaration, the new saved definitions, bench
  memories and rules text, new planted edge cases.
- `benchmark-runs`: selection by split and by the two new suites, the toolset option, results carrying the split,
  automatic failure of a metric lookup in raw SQL.
- `benchmark-report`: rows for the new suites and the split, titles of the new rows, the toolset in the header, the
  `written_join` flag column, the relaxed baseline requirement.
- `agent-harness`: the bench rules text for memory tasks in `sql+python`, and the toolset argument of the SLayer
  server.

## Impact

- Code: `core` (task, results, trace), `tasks` (loading, suite checks, proofs, truth), `grading` (verdict, flags),
  `dataset` (generator, store, models, memories, rules text), `runner` (config, run), `agents` (server arguments,
  business rules), `report`, `cli`.
- Data: 35 task files, their truth snapshots, new store documents; `results/baseline/report.md` regenerated from its
  own files.
- Docs: `architecture/system.arc42.md` (principles 5 and 7), README.
- No new dependency; the pinned SLayer stays 2.5.0. `architecture/model.c4` gains one arrow, `tasks -> grading`.
