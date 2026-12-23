## 1. Tests first (pr-tests stage)

- [x] 1.1 Pin bump only (`motley-slayer = "2.5.0"`, lock re-resolved to mcp ≥ 2.3 with `httpx2`, `packaging` added).
  Then migrate the test fakes and helpers to mcp 2.x, so the suite can collect:
  - `FastMCP` → `MCPServer` in `tests/fake_motley.py` and `tests/test_runner.py`;
  - `.isError` → `.is_error`;
  - `tests/helpers.py` reads the tool list through the public mcp 2 API.

  Verify: `pytest --collect-only` collects every test file.
- [x] 1.2 Recapture `tests/fixtures/mcp/*.json` from a live 2.5 `slayer mcp` on the built store:
  - `tool_names.json` and `datasets_summary` (in place of `models_summary.json`);
  - the create fixtures;
  - every `query_*` capture.

  Also add live captures of an undeclared-argument refusal, an input-schema validation error, a query-object
  validation error and a semantic SLayer error, each to pin the argument-error classifier. Keep one legacy 1.8.5
  result/trace pair as a load-and-render fixture. Verify: the fixtures parse as JSON and come from 2.5 (the server
  version is recorded in each capture's metadata).
- [x] 1.3 `tests/test_core_schemas.py` / `test_task_format.py`:
  - `now` loads, and `agent_prompt` reads "Today is Thursday, 15 January 2026. …";
  - a malformed `now` is rejected;
  - nine profiles, each with its server arguments;
  - old trace, result and metadata JSON (without the new fields) load with the defaults of design decision 21.

  Verify: the new tests fail before implementation.
- [x] 1.4 `tests/test_agent_options.py`:
  - argv per profile (no flavour arguments, `--flavor sql`, `--flavor json`), built by the one shared builder;
  - `SLAYER_NOW` only for pinned trials, with a host `SLAYER_NOW` ignored;
  - `ENABLE_TOOL_SEARCH` pinned true/false against an opposite host value;
  - the JSON-results sentence in every SLayer and Motley profile;
  - the tool sets of all nine profiles.

  Verify: the new tests fail before implementation.
- [x] 1.5 `tests/test_agent_trace.py` / `test_agent_run.py`:
  - per-turn usage, de-duplicated by message id;
  - a call's turn index;
  - `result_tokens` for a multi-call turn (split by result length), all-empty results (equal split), a shrinking
    prompt (absent) and the last turn (absent);
  - `elapsed_s` with a fake monotonic clock, measured from the prompt being sent, with connect excluded and absent
    when no result arrives.

  Verify: the new tests fail before implementation.
- [x] 1.6 `tests/test_flags.py`:
  - every scenario of the grading delta's Trace flags;
  - a table-name `source` is not raw SQL;
  - a query `source` is raw SQL;
  - `fields[].expression` and `aggregations[].expression`;
  - SQL inside an inline population or extension;
  - pre-2.0 spellings still flagged;
  - `slayer_sql` without `raw_sql`;
  - `create_dataset`/`edit_dataset` (and the pre-2.0 names) set `edited_models`.

  Verify: the new tests fail before implementation.
- [x] 1.7 New `tests/test_measures.py`, for every Trial measures scenario:
  - failed queries before the first success;
  - help reads: a list counts each topic, a listing counts once, and help reads before the first query; the Motley
    `memory:help.*` reads; zero in `sql+python`;
  - the argument-error vs SLayer-error split, using the 1.2 captures and checking class before text;
  - the first correct call and its time, for `match` tasks and for expectation tasks;
  - total tokens;
  - each struggle signal, at and around its threshold, including the whitespace normalisation of `repeated_error`;
  - `auto_fail` measures.

  Verify: the new tests fail before implementation.
- [x] 1.8 `tests/test_runner.py` / `test_motley_runner.py` / `test_cli.py`:
  - one probe per distinct argv;
  - a probe failure aborts the run before any trial, naming every profile on that argv and carrying the stderr
    tail, with no results written;
  - the probe gets no `SLAYER_NOW`;
  - surfaces recorded per (profile, server), with the bench tool names equal to the session's;
  - `--tool-search` reaches the trials and the metadata;
  - the Motley guard (1.8.2, 2.0rc1 and garbage refused; 2.0.0, 2.5.0 and 10.0 accepted) and Motley surfaces from the
    warm-up;
  - a pinned task's prompt and env reach the agent;
  - measures appear on the results lines.

  Verify: the new tests fail before implementation.
- [x] 1.9 `tests/test_report.py`, for every Run report scenario:
  - c/s/b cells, the suite and pitfall pivots with an **all** row, and uneven trial counts;
  - the tokens pivot, including "—" without passes;
  - tool search and the served-surface table, present and absent;
  - per-task measure columns, as means and as "—" for old results;
  - the struggle-signals table and legend;
  - result tokens on the failed-call lines, with the estimate note;
  - the `slayer_sql` flag column and the "Dataset edits" label;
  - the legacy fixture rendering.

  Verify: the new tests fail before implementation.
- [x] 1.10 `tests/test_task_proofs.py` / `test_task_suite.py` / `test_store.py` / `test_jaffle_dataset.py`:
  - proofs on the pinned clock, with a host `SLAYER_NOW` unchanged afterwards;
  - the error kind read under the tool-error wrappers (`TimeDimensionFieldError`);
  - a `deprecated_input` warning fails the proof;
  - the Q16 markers `extensions` and `iif(`;
  - the date sentence passes the deny-list;
  - the Q20 relative-date task pins `now` and has no xfail;
  - the store build fails on a deprecated spelling;
  - no help memories, and `help:intro` is served;
  - `datasets_summary` lists every dataset.

  Verify: the new tests fail before implementation.
- [x] 1.11 Align the existing tests that pin superseded shapes: the baseline profile set (`tests/test_baseline.py`),
  the old report table shapes, and the old tool and error names. Each one is an approval request to the user naming
  the file and the change. Verify: the user's approval recorded per file.
- [x] 1.12 Codex review of the tests against this plan; fold the findings. Verify: findings resolved with the user.

## 2. SLayer 2.5 migration (pr-implement)

- [x] 2.1 mcp 2.x in production code:
  - `runner/run.py`: `httpx2`, the two-value `streamable_http_client`, `server_info`, and the `HTTPStatusError`/421
    hint;
  - `tasks/proofs.py`: the `ToolError` import, `call_tool(...).content`, `invalidate_engine` from
    `slayer.database.engine_factory`, the cause-chain error kind, no `_seed_help`, and the 2.x storage accessors.

  Verify: 1.1 and 1.10 (error kind) pass.
- [x] 2.2 Re-spell `dataset/models/*.yaml`, `dataset/jaffle_store/models/*.yaml` and the `query:` front matter of
  `jaffle_store/memories/*.md` to 2.x. Update `dataset/store.py`: `save_dataset`, no help seeding, and failing on
  deprecation warnings. Verify: the store tests pass, and `slayer-evals build` succeeds with no deprecation warning.
- [x] 2.3 Re-spell every `tasks/**/*.yaml` `slayer_query` to 2.x. Set `q18` to `TimeDimensionFieldError` (and the stale
  literals in specs and tests). Change the Q16 markers to `extensions` and `iif(`.
  - A proof still failing for a 2.x behaviour change gets its reference query fixed.
  - If no single 2.5 query answers a task: STOP and raise it to the user as a gap, never xfail or narrow it.

  Verify: `tests/test_task_proofs.py` passes over the committed tasks, and `slayer-evals truth` is green.
- [x] 2.4 Clock pinning, ported by hand from `../dev-2065-clock-pinning.patch` without its several-queries hunks:
  - task `now` and `agent_prompt`;
  - the trial-environment date, and `SLAYER_NOW` built fresh in the server environment;
  - proofs per `now`;
  - the deny-list over `agent_prompt`;
  - `q20-last-three-months` with `now: 2026-01-15`, a relative `date_range` and an xfail only for `motley` and `motley+python` (DEV-2803).

  Then delete the patch file. Verify: the 1.3, 1.4 and 1.10 clock tests pass.
- [x] 2.5 `q27-tag-count-groups`: remove its xfail if its proof passes on 2.5; otherwise STOP and ask. Verify: the
  proof passes and the task has no xfail.

## 3. Profiles, probe, tool search, Motley guard (pr-implement)

- [x] 3.1 `ProfileSpec.server_args` and the nine profiles. One argv builder in `agents`, used by the session and the
  probe. Verify: 1.4 passes.
- [x] 3.2 A probe per distinct argv: `initialize` + `list_tools`; abort on failure, naming the profiles and the stderr
  tail; no `SLAYER_NOW`. `RunMetadata.surfaces` for SLayer (from the probe), bench (from the profile's tools) and
  Motley (from the warm-up `list_tools`). Verify: the 1.8 probe and surface tests pass.
- [x] 3.3 `--tool-search on|off` (default on) → `RunConfig`, `TrialEnv`, `ENABLE_TOOL_SEARCH` and
  `RunMetadata.tool_search`. Verify: the 1.4 and 1.8 tool-search tests pass.
- [x] 3.4 Motley guard: PEP 440 parse, refuse below 2.0 or an unparseable version, with a forward-pointer comment to
  the issue that moves the backend to SLayer 2.5. Verify: the 1.8 guard tests pass.

## 4. Measurements (pr-implement)

- [x] 4.1 `agents/trace.py` / `agents/claude.py`: `turn_usage`, `ToolCall.turn`, `result_tokens` (named an estimate)
  and `elapsed_s`, stamped while streaming. Verify: 1.5 passes.
- [x] 4.2 `grading/flags.py`: the 2.x raw-SQL detector (pre-2.0 spellings kept), `slayer_sql`, and `MODEL_TOOLS` as
  `create_dataset`/`edit_dataset` (plus the pre-2.0 names). Verify: 1.6 passes.
- [x] 4.3 New `grading` measures (a pure function of task, truth, trace and verdict) → `TrialResult.measures`, written
  by the runner. Verify: 1.7 passes and the 1.8 results-line test passes.

## 5. Report (pr-implement)

- [x] 5.1 Port the pivot from `a21be54` (`egor/wip-report-pivot-format`) onto `report/render.py`: c/s/b cells, the
  suite and pitfall pivots with an **all** row, the jaffle and xfail tables. Verify: the 1.9 pivot tests pass.
- [x] 5.2 The tokens pivot, the tool-search row, the served-surface table, the per-task measure columns, the
  struggle-signals section, result tokens on the call lines, the "SLayer SQL" column and the "Dataset edits" label.
  Verify: 1.9 passes.
- [x] 5.3 Re-render `results/baseline/report.md` with the new renderer. Verify: `tests/test_baseline.py` passes.

## 6. Docs and gates (pr-implement)

- [x] 6.1 README:
  - the 2.5 pin;
  - the profile table with the flavoured profiles (and that they run once SLayer has `--flavor`);
  - `--tool-search`;
  - task `now`;
  - the reading guide for the pivots, tokens and struggle signals;
  - the measurements;
  - that the baseline is the 1.8.5 run.

  Reword `docs/baseline-failures.md` only where it quotes report shapes. Verify: the README and failure-doc tests
  pass.
- [x] 6.2 Enforcement bundle: `la-arch-check`, LikeC4 validate and `trmv-typecheck`, plus ruff and basedpyright.
  Verify: all green with no model, arc42 or `index.yaml` change.
- [x] 6.3 `openspec validate dev-2773-slayer-evals-move-to-slayer-25-sql-and-json --strict`. Verify: green.
