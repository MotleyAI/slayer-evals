Standing rule for every step: if a task of design.md's table has no single SLayer 2.5.0 query, or none that satisfies
its row marker, stop and ask the user. Never drop, reword, re-cover or `xfail` a task to get past it.

## 1. Tests first (pr-tests stage)

- [x] 1.1 `tests/test_task_format.py` / `tests/test_core_schemas.py`: the scenarios of "Task file format" in
  `specs/benchmark-tasks/spec.md`:
  - the new rows and pitfall kinds load; Q28, Q31 and C13 are rejected;
  - `holdout`, `requires_args`, `many_rows` and `expect.answer` load and are rejected where the spec forbids them;
  - a lookup loads; each malformed lookup is rejected naming the field;
  - `naive_sql` is required on a C25 task.

  Verify: the new tests fail before implementation.
- [x] 1.2 `tests/test_task_suite.py`: suite derivation and folders for `memory` and `explore`; the C25/C26/pitfall
  exclusions; row coverage of the new rows and the three new pitfall kinds; the hold-out share per suite (balanced,
  unbalanced, the committed set); truth sizes with and without `many_rows`; rule terms and explore concepts absent
  from other prompts; an explore prompt not containing its reference. Verify: the new tests fail before
  implementation.
- [x] 1.3 `tests/test_truth.py`: lookups have no truth and no snapshot; a snapshot named after a lookup is stale.
  Verify: the new tests fail before implementation.
- [x] 1.4 `tests/test_task_proofs.py`: the new scenarios of "Task proofs":
  - a memory task whose `naive_sql` matches the truth fails;
  - a warning task with `answer: match` is proven on both the table and the warning;
  - a reference lacking a `requires_args` argument fails;
  - a truncated `many_rows` reference fails;
  - a reference naming the `archive` datasource runs;
  - a lookup whose reference is missing from the store, of the wrong kind, or (field, dataset) absent from the
    database fails;
  - the extended row markers (Q14, Q17, Q23, Q29, Q30, C14, C19, C20).

  Verify: the new tests fail before implementation.
- [x] 1.5 `tests/test_verdict.py` / `tests/test_single_query.py`: the new scenarios of the grading spec:
  - lookup right and wrong answers, each spelling of the scenarios, and the metric lookup in `sql+python`;
  - `requires_args` passed, missing, empty, on a non-matching call, and ignored in `sql+python`;
  - answer plus warning: right, wrong table, no phrase, no warning, warning on another call, and `sql+python`.

  Verify: the new tests fail before implementation.
- [x] 1.6 `tests/test_flags.py`: `written_join` from a statement, from a population's `joins` (object and JSON text,
  first and later stage), not from a column named `joined_at` or from inline SQL without a join; an old verdict loads
  with it false. `tests/test_measures.py`: a lookup trial has no first correct call. Verify: the new tests fail before
  implementation.
- [x] 1.7 `tests/test_dataset.py` / `tests/test_store.py`: the scenarios of `specs/benchmark-dataset/spec.md`:
  - the four new tables and `archive.shipments`; same-seed hashes including the `archive` schema;
  - each new planted edge case;
  - the committed probe-table hashes unchanged (the existing test must still pass, untouched);
  - both datasources; `shipments` resolving per datasource; `period_share`, `tier_revenue` with a variable, two
    further saved metrics; UTC on `events.event_ts`;
  - five bench memories with links; a rule term found by `search`;
  - the bench rules text: one section per memory, no SLayer vocabulary.

  Verify: the new tests fail before implementation.
- [x] 1.8 `tests/test_runner.py` / `tests/test_cli.py` / `tests/test_agent_options.py` / `tests/test_motley_runner.py`:
  - selection by `--split`, alone and with a suite; by the suites `memory` and `explore`; by a C row;
  - `--toolset`: in the trial environment, in the probe and trial argv, absent when not given, an unknown value
    refused; host `SLAYER_MCP_FLAVOR` / `SLAYER_MCP_TOOLSET` not reaching the server;
  - results lines carry `holdout`; metadata carries the toolset; old lines and metadata load as the spec says;
  - bench rules text only for memory tasks in `sql+python`; a lookup's reference never in the agent input;
  - the metric lookup auto-fails in `sql+python` with no agent started; a lookup trial is graded without truth;
  - the Motley seed (fake) receives the bench database file for a task reading `archive`.

  Verify: the new tests fail before implementation.
- [x] 1.9 `tests/test_report.py`: `memory` and `explore` rows with their notes; tuning and hold-out rows, and their
  absence when a line has no split; the toolset header line; titles of the new rows, Q28 and Q31 not covered; the
  `written_join` count. Verify: the new tests fail before implementation.
- [x] 1.10 `tests/test_baseline.py`: align with the amended "Committed baseline" requirement (design decision 6,
  approved by the user): `test_baseline_covers_all_tasks_in_all_profiles` asserts that every baseline task is a
  committed task with exactly one trial per baseline profile, that the 24 `jaffle` tasks are among them, and that the
  rows covered are those of the baseline's own tasks; `test_readme_summarises_the_baseline` also expects `memory` and
  `explore` in the README. Verify: the first passes on the untouched baseline; the README test fails until 5.2.
- [x] 1.11 `tests/test_architecture.py`: if it pins the text of principles 5 or 7, align it with design decisions 3
  and 13. Verify: it fails until 5.1 if it pinned the old text; otherwise unchanged.

## 2. Core, tasks and grading

- [x] 2.1 `core/task.py`: the rows, pitfall kinds, suite type and derivation; `holdout`, `requires_args`, `many_rows`;
  `Expectation.answer`; the lookup model and its validation; question-only required fields; `naive_sql` on traps and
  C25 tasks. No dataclasses. Verify: tests of 1.1 pass.
- [x] 2.2 `tasks/suite.py`, `tasks/loading.py`: `SUITE_DIRS`, row coverage, the extended `ROW_MARKERS`, the hold-out
  share check, truth sizes reading `many_rows`, the private-term and explore-prompt checks. Verify: tests of 1.2 pass
  on fixtures (the committed-set tests pass after section 4).
- [x] 2.3 `tasks/truth.py`, `cli.py` (`truth`): skip lookups in computing, writing and checking; pass `many_rows`
  exemptions to the size check. Verify: tests of 1.3 pass.
- [x] 2.4 `tasks/proofs.py`: every datasource of the store points at the built database; `_saved` reads every
  datasource; naive SQL for memory tasks; the answer-plus-warning, `requires_args` and truncation proofs; the lookup
  proof (store and database). Verify: tests of 1.4 pass.
- [x] 2.5 `grading/verdict.py`: branches for a lookup, `requires_args` and answer plus warning; the metric lookup's
  automatic failure in `sql+python`. `grading/measures.py`: a lookup has no first correct call. `grading` still
  imports only `core`. Verify: tests of 1.5 and the measures test of 1.6 pass, and `la-arch-check` passes.
- [x] 2.6 `grading/flags.py`, `core/results.py`: `written_join`; `TrialResult.holdout: bool | None`;
  `RunMetadata.toolset`. Verify: the flag tests of 1.6 and the old-file tests of 1.8 pass.

## 3. Dataset, runner, agents and report

- [x] 3.1 `dataset/generator.py`: tables `accounts`, `account_balances`, `carriers`, `shipments` and the `archive`
  schema with its `shipments`, each from its own seeded stream, created after the existing tables; the new planted
  cases. No probe table changes. Verify: the dataset tests of 1.7 pass and `tests/fixtures/probe_table_hashes.json` is
  unchanged.
- [x] 3.2 `dataset/store.py`, `dataset/models/`: datasets for the new tables; the `archive` datasource (same file,
  schema `archive`) and its `shipments`; `time_zone: UTC` on `events.event_ts`; saved metrics `period_share` and two
  more; the saved query `tier_revenue`; `dataset/bench_store/memories/` with five memories; `dataset/bench_rules.md`
  and its accessor. Verify: the store tests of 1.7 pass and every existing task proof still passes.
- [x] 3.3 `runner/config.py`, `cli.py`: `--split`, the two suites and the C rows in selection; `--toolset`. Verify:
  the selection tests of 1.8 pass.
- [x] 3.4 `core/trace.py` (`TrialEnv.toolset`), `agents` (`slayer_server_argv`), `runner/run.py`: the toolset in the
  trial environment, in the probe and in the server groups; bench rules for memory tasks in `sql+python`; lookups
  without truth; the metric lookup as an auto-fail; `holdout` on results lines; the toolset in metadata. Verify: the
  remaining tests of 1.8 pass.
- [x] 3.5 `report/render.py`: suites, split rows, notes, row titles, the toolset line, the `written_join` column.
  Verify: tests of 1.9 pass.
- [x] 3.6 Regenerate `results/baseline/report.md` from its own files with the new renderer (no agent run). Verify:
  `tests/test_baseline.py::test_baseline_report_regenerates` passes and `results/baseline/results.jsonl` and the
  traces are untouched.

## 4. Task files

- [x] 4.1 Write tasks 1 to 24 of design.md's table under their suite folders, each with prompt, `truth_sql`,
  `slayer_query`, `compare`, and `naive_sql` for the traps. Start from the probed spellings recorded in design.md.
  Tasks 5 and 6 state that timestamps are recorded in UTC; task 4 avoids "join"; task 7 expects
  `unrelated_dataset` with `answer: match` and is `xfail` for `motley` and `motley+python` against DEV-1951; task 18
  sets `uses_saved` and `requires_args: [variables]`; task 15 sets `uses_saved`. Verify: `tests/test_task_proofs.py`
  and the prompt deny-list check pass for them.
- [x] 4.2 Write the three memory tasks (a rule defining a term, a rule excluding rows, a rule on a unit or cut-off),
  each with the `naive_sql` that ignores the rule, together with their memories and rules-text sections of 3.2.
  Verify: their proofs pass and the private-term check passes.
- [x] 4.3 Write the three explore tasks (kinds `field`, `dataset`, `metric`), each with at least two mistakable
  entities of its kind in the store. Verify: their lookup proofs pass and the explore-prompt check passes.
- [x] 4.4 Write tasks 31 to 35 (the SQL-flavour shapes); task 34 sets `many_rows` and its reference a limit; task 35's
  reference names the `archive` datasource. Verify: their proofs pass.
- [x] 4.5 Draw the hold-out marks: per suite, ids sorted, `random.Random(f"2774:{suite}").sample(ids, round(n / 3))`,
  over all 129 tasks; set `holdout: true` in the drawn files. Verify: the committed-set hold-out test of 1.2 passes
  with the counts of design.md's table.
- [x] 4.6 Write the truth snapshots (`slayer-evals truth --write`). Verify: one new snapshot per new question, none
  for a lookup, and no existing snapshot changed (`git status` shows only added files under `tasks/truth/`).

## 5. Architecture and docs

- [x] 5.1 `architecture/system.arc42.md`: principles 5 and 7 as quoted verbatim in design decisions 13 and 3.
  `architecture/model.c4`: the arrow `tasks -> grading`, with the diagram in `system.arc42.md` regenerated by
  `la-arch-diagrams`. No other edit to these files and none to `views.c4`. Verify: `la-arch-check` passes.
- [x] 5.2 README: the two new suites, lookups, the hold-out and `--split`, `--toolset`, the new `covers` rows and
  pitfall kinds, the new task fields. The results table and baseline numbers stay. Verify: `tests/test_baseline.py`
  README tests pass.

## 6. Gates

- [x] 6.1 Run the local test scope (`la-affected-tests --base main`, plus the task proofs, truth snapshot and baseline
  tests) with `poetry run pytest -m "not integration"` narrowed to it. Verify: all pass.
- [x] 6.2 Run the enforcement bundle: `la-arch-check`, `npx likec4 validate`, `trmv-typecheck`. Verify: all pass.
- [x] 6.3 `openspec validate dev-2774-slayer-evals-tasks-for-the-22-to-25 --strict`. Verify: it passes.
