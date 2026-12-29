## Context

See proposal.md for the motivation. Constraints that shape the design:

- The pinned SLayer is `motley-slayer` 2.5.0, and every reference query is proven on it in process
  (`tasks/proofs.py`). The newest release is 2.6.0. Neither has the `--flavor` and `--toolset` flags, the
  `repeated_rows` warning or the `AGG(SUM(x))` spelling; those are on SLayer's unreleased main.
- Grading is pure and imports only `core` (principle 1). Agents are blind to everything but the prompt, the profile and
  the trial environment (principle 2). Prompts are capability-neutral (principle 6).
- The spec requirement "Existing tables fixed" pins `regions`, `customers`, `orders`, `returns`, `events` and
  `orders_flat` by committed hashes. No existing truth may change.
- `results/baseline/` is a run of the 94 older tasks on SLayer 1.8.5. Its report must stay the current renderer's
  output for its files.
- Principles that apply: 1, 2, 5, 6, 7. Principles 5 and 7 are reworded (decisions 3 and 13). The model
  (`architecture/model.c4`) gains one import arrow, `tasks -> grading` (decision 44), and no new node.

## Goals / Non-Goals

**Goals:**

- Every new task is a capability-neutral question, or a lookup, that runs in every profile.
- Each grading kind is a small, separately tested branch of the one `grade()` function.
- Nothing an existing task sees changes its truth.

**Non-Goals:**

- Tasks where the agent edits the store, store-state grading and per-task setup SQL (DEV-2833).
- Any agent run: no new baseline, no check run of the new tasks.
- Proving anything on a SLayer newer than the pinned release.
- A task-level datasource field, new profiles, or a test against a real Motley backend.

## The new tasks

Ids, covers and suite. The spec deltas state what each must ask; prompts and SQL are written in implementation.

| # | Id | Covers | Suite |
|---|---|---|---|
| 1 | `c-month-revenue-events` | C19, Q26 | combo |
| 2 | `q29-both-years` | Q29 | capability |
| 3 | `q29-ordered-returned` | Q29 | capability |
| 4 | `q29-returned-after-order` | Q29 | capability |
| 5 | `t-la-hours` | Q30, `utc_bucketing` | trap |
| 6 | `q30-after-quarter-past-nine` | Q30 | capability |
| 7 | `q26-events-beside-regions` | Q26 | capability |
| 8 | `c-cities-above-aov` | Q17, Q5 | combo |
| 9 | `c-region-customer-aov` | Q17, Q15 | combo |
| 10 | `c-orders-above-region-avg` | Q1, Q5 | combo |
| 11 | `c-first-order-cohorts` | Q5, Q12 | combo |
| 12 | `c-ok-aov-beside-revenue` | Q25, Q17 | combo |
| 13 | `c-region-share-rank` | Q2, Q14 | combo |
| 14 | `c-top-three-by-orders` | Q14, Q24 | combo |
| 15 | `q17-period-share` | Q17 | capability |
| 16 | `t-daily-orders-empty-days` | Q3, C20, `missing_inner_periods` | trap |
| 17 | `c-best-and-average-month` | Q3, Q7 | combo |
| 18 | `q23-tier-revenue` | Q23 | capability |
| 19 | `c-order-streak` | Q14, C20 | combo |
| 20 | `c-ordered-returned-months` | C19, C20 | combo |
| 21 | `t-quarter-end-balance` | C21, `additive_over_time` | trap |
| 22 | `c-fiscal-year-prior` | C14, Q4 | combo |
| 23 | `c-quarter-hour-amounts` | C14, C20 | combo |
| 24 | `c17-top-city-orders` | C17 | capability |
| 25–27 | `m-<slug>` | C25 | memory |
| 28–30 | `e-<slug>` | C26 | explore |
| 31 | `t-campaign-window-per-member` | Q29, `chasm` | trap |
| 32 | `t-aov-per-category` | Q17, `fan_out` | trap |
| 33 | `q21-period-label` | Q21 | capability |
| 34 | `q4-monthly-all-years` | Q4 (`many_rows`) | capability |
| 35 | `q8-archive-shipments` | Q8 | capability |

Suite sizes after the change and the hold-out count each needs (`round(n / 3)`):

| Suite | Tasks | Hold-out |
|---|---|---|
| capability | 45 | 15 |
| combo | 28 | 9 |
| trap | 26 | 9 |
| jaffle | 24 | 8 |
| memory | 3 | 1 |
| explore | 3 | 1 |

### SQL-flavour requests already covered

The comment on the issue (from DEV-2882) lists 11 task shapes. Six map to existing or planned tasks; a SQL-flavour run
reads these:

| Requested | Read |
|---|---|
| 1 and 2: a total over orders and their items, by a join or by a path | `t-fan-out-items`; the `written_join` flag tells which the agent wrote |
| 5: a documented non-standard function | `q11-rolling-customers`, `t-rolling-gap`, `q4-prior-year`, `c-order-streak` |
| 7: related rows with no match | `t-fan-out-credit`, `t-zero-regions` |
| 8: period-over-period with a filter on the date | `t-prev-month` |
| 9c: a `{name}` placeholder needing `variables` | `q23-tier-revenue` |

Its request to record the number of `query` calls needs nothing new: `TrialMeasures.calls_per_tool` and
`failed_queries_before_success` already hold it.

### Feasibility probe on SLayer 2.5.0

Run during planning on the built bench store, through the in-process MCP server.

- Answered in one query as probed: tasks 1, 2, 5 (once `events.event_ts` is UTC), 6, 7, 8, 10, 11, 12, 13, 14, 16
  (with the spine bounded by a filter or a `date_range`), 17, 19, 20, 22, 24, 34.
- Task 9 works spelled out (`avg(sum(…, partition_by=plus(orders.customer_id)) / count(…, partition_by=plus(…)))`).
  With the saved metric named inside the aggregate, `avg(orders.aov, partition_by=plus(orders.customer_id))` raised
  `PartitionKeyError` and `avg(AGG(orders.aov, partition_by=…))` raised `AggArgumentError`. Task 9 works as two
  stages; no single-stage spelling uses `aov`.
- Task 24 works as dimensions plus the filter
  `sum(orders.amount, partition_by=customers.city) = max(sum(orders.amount, partition_by=customers.city), partition_by=[])`.
  `distinct_dimension_values: false` rejects a filter that reads a metric.
- A range relative partition works: `sum(x) / sum(x, partition_by=except(customers.regions.name))`.
- A `{tier}` placeholder with the tool's `variables` works on an inline query; the saved query is not built yet.
- SQL statements: a path in `FROM orders` works; `SUM(amount, window='90d')` works; `change(SUM(amount))` under a
  `WHERE` on the date reads the month before; `AGG(o.aov)` under a written join works; `AGG(SUM(o.amount))` is refused
  (2.5.0 wants `SUM(AGG(o.amount))`); a plain `SUM` under a written one-to-many join inflates with no warning.
- Not probed: tasks 15, 18 as a saved query, 21 (needs `account_balances`), 23, 31, 32, 33, 35, and the memory tasks.
- Declaring `time_zone: UTC` on `events.event_ts` keeps every existing proof passing (43 passed).

## Decisions

1. **Store-editing work is a separate issue.** Authoring and maintenance tasks, store-state and per-task-setup grading
   and the authoring suite moved to DEV-2833 with its own worktree. (user)
2. **Explore tasks are lookups.** Weighed: a lookup with an entity answer, or an ordinary question that needs the right
   field among decoys. Taken: the lookup, so a failure points at discovery and not at query writing. (user)
3. **Principle 7.** "Proven tasks: every question has a single SLayer query that answers it, every lookup a reference
   that exists in its store, and every trap a naive SQL query that misses it." (user, approved wording)
4. **Hold-out is a field on the task.** Weighed: a `holdout` field balanced per suite, a hash of the id, a list file.
   Taken: the field, since the small suites need balancing and a field cannot drift from its task. (user)
5. **Hold-out defaults.** The split covers every task; `--split` defaults to `all`; results and the report show the
   split. (default)
6. **The baseline stays.** No agent run here, the check run of the new tasks included; DEV-2065 replaces the baseline.
   Its requirement and test are relaxed to the tasks it holds. (user)
7. **Three tasks each in `memory` and `explore`.** Weighed: one each as the issue lists, three, six. Taken: three, the
   smallest size at which the hold-out rule works. (user, extension)
8. **`sql+python` for the new suites.** Memory tasks get the bench rules as text, as jaffle does; field and dataset
   lookups run normally; the metric lookup fails automatically, as `uses_saved` does. Weighed against failing all six
   automatically, or a "not applicable" notion. (user)
9. **One Q26 task carries "answer plus warning".** Weighed: a new task, unit tests only, converting
   `q9-credit-by-status`. (user, extension)
10. **Only the variables task requires an argument.** No task requires `sql`; the Q29 tasks pass with any single query.
    (user)
11. **The rank task ranks by number of orders.** The tie at the cut is found in the data and checked as an edge case;
    "Existing tables fixed" stays. Weighed against planting ties in the balances table, or in `orders`. (user, change
    to the issue's wording)
12. **UTC is declared on `events.event_ts`.** No `events_utc` dataset. Weighed against a second dataset over the same
    table, or a new table. (user, change to the issue's wording)
13. **Principle 5.** "Reproducible data: the same seed yields the same tables, and a question's truth comes from the
    built database, never typed by hand." (user, approved wording)
14. **New rows are matrix ids in `covers`; suites stay derived.** (default)
15. **Three new pitfall kinds**, one per new trap that no existing kind names. (default)
16. **A memory task proves its rule matters through `naive_sql`.** (default)
17. **The bench rules text reaches `sql+python` on memory tasks only**, so every other bench prompt stays as it was.
    (default)
18. **Release-note tasks map to existing rows** as in the table above. (default)
19. **Lookup plumbing.** `truth_sql` and `slayer_query` are required on questions and forbidden on lookups; truth,
    snapshots and reference proofs skip lookups. (codex)
20. **The new C ids are plain rows**, so `--rows`, coverage, results and the report treat them like Q rows. A separate
    marker vocabulary: rejected (codex), it adds a second kind of `covers` entry for no gain.
21. **Suite plumbing** for `memory` and `explore` in the enum, folders, selection, report and tests. (codex)
22. **The agent-harness spec changes too**, for the bench rules text. (codex)
23. **Answer plus warning has its own verdict branch** and tests for a wrong table, the warning on another call, a
    missing warning and `sql+python`. (codex)
24. **`requires_args` semantics.** Names are top-level arguments of the `query` tool call; a value counts when it is
    not null and not an empty text, list or object; SLayer and Motley profiles only. (codex)
25. **A result line written before this change reads as split unknown**, and the report shows the tuning and hold-out
    rows only when every line carries its split. Otherwise the old baseline would read as all tuning. (codex)
26. **Hold-out draw.** Per suite, `round(n / 3)` tasks; ids sorted, then `random.Random(f"2774:{suite}").sample`. The
    check is per suite. A test pinning the drawn ids: rejected (codex), it is the list file of decision 4 and would
    force a redraw whenever a task is added.
27. **`naive_sql` on traps and memory tasks**, in validation and in proofs. (codex)
28. **No open-ended lookup spelling.** Right answers are the reference and the `accept` entries only; each entry is the
    reference with path segments in front. (codex)
29. **Lookups are outside the snapshot set.** (codex)
30. **The "Committed baseline" requirement is amended**, and the baseline report is regenerated from its own files.
    (codex)
31. **Report titles for the new rows**; Q28 and Q31 shown as not covered. (codex)
32. **Five of the 11 SQL-flavour task shapes become new tasks; six map to existing ones.** Weighed against adding all
    11 as near-duplicates. (user)
33. **SQL-flavour tasks are proven on the pinned release.** They are table matches, with a proven wrong naive answer
    where they are traps, in the spelling 2.5.0 accepts. The only option: the behaviour they target is in no release.
    (default)
34. **`--toolset all|query` is a run option.** Weighed: a run option, building it into the flavoured profiles, new
    profiles. Taken: the run option, which keeps toolset and flavour independent. Host environment variables cannot
    be used: principle 4. (user)
35. **The second datasource is a second schema of the same file.** Weighed: a second schema, a second database file,
    leaving the task out. (user)
36. **A `written_join` trace flag** records whether a query wrote a join. (default)
37. **Every datasource of the bench store is handled** by the proofs, the server probe and the saved-definition check.
    A task-level datasource field: rejected (codex), the reference query carries `data_source` itself.
38. **Motley and the second datasource.** The seed receives the one bench file, which holds both schemas; a test with
    the fake seed asserts it. A test against a real Motley backend: rejected (codex), it needs a run. (codex)
39. **The toolset travels in the trial environment**, and the one shared argument builder appends it for probe and
    trial alike. (codex)
40. **The toolset is optional in run metadata**; old metadata reads as not set. (codex)
41. **`written_join` has its own detection**: `JOIN` as a word in the `sql` statement, or `joins` in any stage's
    population. (codex)
42. **`many_rows` marks the exemption from the 20-row truth limit**; such a truth has 21 to 1,000 rows, the raw-SQL
    tool's cap; its reference sets a limit, and a truncated reference fails the proof. (codex)
43. **A lookup's existence is checked in the proof**, on the built store; loading checks only the form. (codex)
44. **`tasks` imports `grading`** for the table comparison of the reference proofs. Weighed: this arrow, moving the
    comparison into `core`, keeping the proof rules in the tests. (user)

## Risks / Trade-offs

- [A task has no single query on SLayer 2.5.0, or none that satisfies its row marker (task 9 with `aov`, and the
  unprobed 15, 18, 21, 23, 31, 32, 33, 35)] → implementation stops and asks; it does not drop, reword or re-cover the
  task on its own.
- [New tables, saved metrics and memories sit in the store every bench task searches] → their terms and concepts appear
  in no other prompt (tested), and no existing truth can change since no probe table does.
- [Motley profiles are unverified for the new tasks, the second datasource and bench memories] → no run happens here;
  DEV-2065's reference run shows them. The answer-plus-warning task is marked `xfail` for Motley against DEV-1951, as
  `q9-credit-by-status` is.
- [The flavour and toolset arguments fail on the pinned release] → as today for the flavoured profiles: the probe stops
  the run cleanly. A run that passes no toolset passes no argument.
- [In `sql+python` a memory task tests following a stated rule, not finding it] → the report says so next to the
  memory suite.
- [The hold-out is only as blind as the reader] → `--split tune` keeps hold-out tasks out of a tuning run's results;
  nothing stops a person from reading the task files.

## Migration Plan

Old run directories keep loading: a results line without a hold-out mark reads as split unknown, a verdict without
`written_join` reads it as false, and metadata without a toolset reads as not set. `results/baseline/report.md` is
regenerated from its own files.
