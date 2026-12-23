## Why

SLayer's MCP surface is being shrunk and split into a SQL flavour and a JSON flavour, tuned against slayer-evals until
tokens per task stop falling without losing passes. slayer-evals cannot drive that loop today: it runs SLayer 1.8.5, has
no notion of server flavours or the client's tool search, records tokens only per trial, and its report says nothing
about what passing cost.

## What Changes

- **BREAKING (pin):** move to SLayer 2.5.0 (and with it mcp 2.x). Fix what breaks: proofs' imports and error-kind
  lookup, renamed tools (`create_dataset`, `edit_dataset`, `datasets_summary`, …), the raw-SQL detector, the store
  build (`save_dataset`; help is served from SLayer's catalog, no longer seeded as memories), and the MCP fixtures.
- Re-spell every dataset model, Jaffle memory query and task reference query to SLayer 2.x; `q18`'s expected error is
  `TimeDimensionFieldError`. Proofs and the store build fail on SLayer's `deprecated_input` warning, so the corpus stays
  on current spellings.
- Pin the clock: a task may set `now`; the agent's prompt then starts with "Today is …", SLayer's server runs with
  `SLAYER_NOW` set to it (never inherited from the host), and the proofs run on it. `q20-last-three-months` loses its
  xfail outside the Motley profiles, whose backend clock cannot be pinned yet (DEV-2803); `q27-tag-count-groups` loses its xfail if its proof passes on 2.5.
- Profiles carry extra server arguments: four new profiles `slayer-sql`, `slayer-sql+python`, `slayer-json`,
  `slayer-json+python` (`--flavor sql|json`); `slayer`/`slayer+python` keep the server's default. Each distinct server
  command is probed at run start; a server that refuses its arguments aborts the run before any trial, so the flavoured
  profiles are defined but cannot run until SLayer has the flag.
- `--tool-search on|off` (default on) pins the client's tool search in the agent's environment.
- Motley profiles are refused unless the backend's SLayer version is 2.0 or newer.
- Measurements: per API turn usage, per call turn, estimated result tokens and elapsed time; per trial turns, call
  counts, failed queries before the first success, help reads, argument errors apart from SLayer errors, first correct
  call and its time, struggle signals and total tokens; per run the tool surface each profile was served. A new
  informational flag marks SLayer SQL (`query(sql=…)`), which is not raw SQL.
- Report: every outcome count reads *correct / single query / both*; suite and pitfall tables pivot to one column per
  profile; a tokens pivot (pass rate · tokens/task · tokens/pass); the served surface and tool-search mode in the header;
  measurement columns in the per-task tables; a struggle-signals section; result tokens on failed-trial call lines.
- The committed 1.8.5 baseline stays, re-rendered; it covers the five profiles it ran.

## Capabilities

### New Capabilities

### Modified Capabilities
- `agent-harness`: the agent contract gains the pinned date and tool-search mode; the hermetic session pins
  `ENABLE_TOOL_SEARCH` and passes `SLAYER_NOW` only for pinned tasks; profiles gain server arguments and the flavour
  profiles; the normalized trace gains per-turn usage and per-call turn, result tokens and elapsed time.
- `benchmark-runs`: SLayer under test moves to 2.5 with a probe per distinct server command; run selection gains
  `--tool-search` and the new profiles; run output records tool-search mode, served surfaces and trial measures; Motley
  profiles need a backend on SLayer 2.x.
- `grading`: trace flags follow 2.x tool names and spellings and gain the SLayer SQL flag; a new trial-measures
  requirement.
- `benchmark-report`: the correct / single query / both pivot, tokens pivot, surface header, measurement columns,
  struggle signals; the baseline requirement covers its own profiles.
- `benchmark-tasks`: task format gains `now`; proofs use 2.x, the pinned clock and refuse deprecated spellings; the Q16
  marker follows 2.x.
- `benchmark-dataset`: the store templates use 2.x spellings and no longer seed help memories.

## Impact

- Code: `core` (profiles, trace, results, task), `agents` (claude, trace), `grading` (flags, new measures), `runner`
  (run, config), `report/render.py`, `tasks/proofs.py`, `tasks/suite.py`, `dataset/store.py`, `cli.py`.
- Data: `src/slayer_evals/dataset/models/*.yaml`, `dataset/jaffle_store/**`, every `tasks/**/*.yaml` reference query,
  `tests/fixtures/mcp/*.json`, `results/baseline/report.md`.
- Dependencies: `motley-slayer` 2.5.0, mcp 2.x, `httpx2`, `packaging`.
- Docs: README, `docs/baseline-failures.md`.
- No architecture model, arc42 or `index.yaml` change: no new import edges.
