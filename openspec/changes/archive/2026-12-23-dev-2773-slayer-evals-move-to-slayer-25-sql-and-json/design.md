## Context

See proposal.md for the motivation. Current state that shapes the approach:

- SLayer 2.5.0 is on PyPI. It needs mcp ≥ 2.3 (snake_case result types, `httpx2` transports, `MCPServer` in place
  of `FastMCP`, `call_tool` returning a result object). It still accepts pre-2.0 spellings, adding a `deprecated_input`
  warning to the result. It refuses undeclared tool arguments and serves help from a catalog through
  `inspect(entity_type="help")`. It has `SLAYER_NOW` (a naive ISO date or datetime, read when the server is built). Its
  `slayer mcp` has no `--flavor` flag yet; that flag is planned upstream.
- The bundled Claude CLI turns tool search on by default on the Claude API. The committed baseline therefore ran with
  it on.
- Each assistant message carries exact input-side usage. Its per-step output tokens are a placeholder.
- Today the version probe in `runner/run.py` hand-repeats the SLayer argv that `agents/claude.py` builds.
- The Motley backend runs SLayer 1.8.2, which cannot read SLayer 2.x documents.
- Principles from `architecture/system.arc42.md` bind the work:
  1. Pure grading: measures are computed in `grading` from core types only.
  2. Blind agents: the date sentence is part of the prompt; the pinned date and the tool-search mode are part of the
     trial environment.
  3. Agent-agnostic: per-turn usage and call timing are normalised inside `agents`.
  4. Hermetic sessions: `ENABLE_TOOL_SEARCH` is pinned, and `SLAYER_NOW` is passed only for pinned tasks.
  6. Capability-neutral prompts: the date sentence names no feature.
  7. Proven tasks: proofs run on 2.5 and on the pinned clock.

  No new import edge is needed: the argv builder lives in `agents`, which `runner` already imports. So there is no
  model, arc42 or `index.yaml` change.

## Goals / Non-Goals

**Goals:**
- Every committed task proven on SLayer 2.5 in current spellings.
- The flavoured profiles defined and wired end to end, so they run as soon as SLayer ships `--flavor`.
- Enough per-call and per-trial data to read every struggle signal of the tuning loop off one run.
- A report that compares profiles side by side on outcome and tokens.

**Non-Goals:**
- Re-running the baseline on 2.5 (a separate reference run, after the new tasks land).
- Live Motley numbers. Those need the backend on SLayer 2.x (the storyline upgrade issue). Until then the guard refuses
  Motley runs whose backend version is too old.
- New tasks for SLayer 2.2–2.5 capabilities (a separate issue).
- A fixture-capture script. Fixtures are recaptured by hand from a live 2.5 server, as before.
- Token-exact attribution per call. `result_tokens` is an estimate, stated as one.

## Decisions

The decisions log from planning, each with the options weighed and who decided.

1. **Main checkout cleanup** (user). The uncommitted report-pivot WIP was parked as commit `a21be54` on local branch
   `egor/wip-report-pivot-format`, and main was fast-forwarded to origin. Weighed: park / discard / merge.
2. **Motley under 2.5** (user). Keep the Motley profiles, move their harness to mcp 2.x, and refuse a run whose backend
   SLayer version is below 2.0. Rejected:
   - no guard, which wastes trials on seed failures;
   - in scope, which would block on another repo;
   - xfail, which is a per-task mechanism and would be misused here.
3. **Profile naming** (user). `slayer` and `slayer+python` keep the server's default flavour (no argument). Four new
   profiles, `slayer-sql[+python]` and `slayer-json[+python]`, pass `--flavor`. Rejected: renaming `slayer` to
   `slayer-json`. Its meaning would drift when the flag lands, and the baseline labels would break.
4. **"Defined but not run"** (default). Enforced by one probe per distinct server argv. A server that refuses its
   arguments aborts the run. Rejected: a SLayer version table, which would duplicate knowledge the server already
   reports.
5. **One server-argv builder** (default), shared by the session and the probe. This is the structural fix for two
   code paths that had to agree by hand; the probe differs only by having no clock.
6. **Tool search** (user). `--tool-search on|off`, default `on`, pinned explicitly in the agent's environment.
   Rejected: default `off`, which would make default runs incomparable with the baseline and with real client use.
7. **Tokens per call** (user). Keep both the exact per-turn input usage on the trace and a per-call `result_tokens`
   estimate. Rejected: either one alone.
8. **SLayer SQL** (user). `query(sql=…)` is not raw SQL and gets its own `slayer_sql` flag and report column.
   Rejected:
   - no flag, which hides cross-language use;
   - counting it as raw SQL, which would flag every SQL-flavour trial.
9. **Token metric** (user). Total processed tokens: input + cache read + cache write + output. Rejected:
   - USD cost, which depends on pricing and caching;
   - uncached input + output, which hides the cached surface.
10. **Report shape** (user). Adopt the WIP pivot everywhere: c/s/b cells, profile columns and an **all** row. The tokens
    table takes the same shape. Rejected: pivoting only the new table; keeping the long format.
11. **Long-exploration threshold** (user). At least 5 non-query calls before the first query. Rejected: a token share;
    both.
12. **Measurements in the report** (user; an extension of the brief). They appear as columns of the per-task tables,
    plus result tokens on the failed-trial call lines. Rejected: stored only; a separate section.
13. **Lift the `q27-tag-count-groups` xfail** if its proof passes on 2.5 (default). The SLayer fix shipped.
14. **Keep the 1.8.5 baseline**, re-rendered (default). It is checked against its own five profiles.
15. **Keep the `edited_models` field name** so old results load (default). Its report label becomes "Dataset edits".
16. **Recapture the MCP fixtures** from live 2.5, with no new capture script (default).
17. **Proofs that fail after re-spelling** get their reference query fixed. If no single 2.5 query answers the task,
    it is raised to the user as a gap, never xfailed or narrowed unilaterally (default).
18. **An unsupported profile aborts the whole run** (user, Codex findings 1–2). Rejected: skipping it and running the
    rest, which could silently drop a requested profile.
19. **Proofs and store builds fail on `deprecated_input`** (user, Codex finding 9). SLayer itself is the oracle, so no
    hand-kept list of old keys can drift. Separate grading tests keep agent calls in old spellings graded correctly.
20. **`slayer_sql` field** (codex). `TraceFlags.slayer_sql: bool = False` is set by a `query` with a non-empty
    top-level `sql` and never sets `raw_sql`. It gets its own column and reads as false on old verdicts.
21. **Compatibility contract** (codex). Every new field defaults, so the committed 1.8.5 files still load:
    - `RunMetadata.tool_search = True`, `surfaces = []`;
    - `TrialResult.measures = None`;
    - `Trace.turn_usage = []`;
    - `ToolCall.turn`, `result_tokens` and `elapsed_s` all `None`.

    The report shows "—", or omits the surface table, when data is absent. One legacy result/trace pair is kept as a
    load-and-render fixture; every other fixture is migrated.
22. **`result_tokens` is an estimate** (codex), named as such in its docstring and in the report.
    - The split is proportional to result-text characters, or equal when every result is empty.
    - It is absent for calls of the last turn (usually `submit_answer`; the final query is still measured, because the
      submit turn follows it) and when the prompt did not grow.
    - Tests cover a multi-call turn, empty results, a shrinking prompt and the last turn.
23. **`elapsed_s`** (codex) runs from `client.query()` being sent to the arrival of the call's result block, on a
    monotonic clock. Connect and server-settle time are excluded. A call with no result gets `None`. Tested with a fake
    clock.
24. **Argument-error classifier** (codex). Ordered: first the exception class read from the result (MCP input-schema
    validation, the query object's validation error), then text (SLayer's "does not take the argument" refusal, the
    MCP validation wording). Each case is pinned by a live 2.5 capture, with semantic-error and transport-error
    negatives.
25. **Surface sources** (codex). Every `(profile, server)` surface comes from the builders the session itself uses:
    - SLayer: the argv builder and the probe;
    - bench: the profile's bench tool list;
    - Motley: the warm-up session.

    A test asserts that the recorded bench tool names equal those the profile's sessions register.
26. **Motley version check** (codex). Parse with PEP 440 (`packaging`) and refuse an unparseable version. Tests cover
    1.8.2, 2.0rc1, 2.0.0, 2.5.0, 10.0 and garbage.
27. **Clock isolation** (codex). The pinned date travels on the trial environment, and the server environment is built
    fresh from the allow-list plus that date. The probe never gets one. Tests cover a host `SLAYER_NOW` with an unpinned
    trial and with the probe.
29. **Motley clock** (codex, user). The Motley backend has no pinnable clock, so `q20-last-three-months` keeps an
    xfail scoped to `motley` and `motley+python` against DEV-2803.
28. **Explicit test list** for the high-risk paths (codex). They are listed in tasks.md.

Technical notes:
- **Error kind under the wrappers.** In 2.5 a failure arrives as mcp `ToolError` → SLayer `ToolError` → the real
  error. The proofs walk `__cause__` past every `ToolError`, as SLayer's own usage counting does.
- **Clock in the proofs.** SLayer reads `SLAYER_NOW` when it builds the server, so the proofs build one server per
  distinct `now`, setting and restoring the variable around each build (ported from the earlier patch, without its
  several-queries hunks).
- **Per-turn usage.** Normalised from the assistant messages' `usage`, de-duplicated by `message_id`. Each tool-use
  block's turn is the index of its message's id. Elapsed times are stamped by the agent as tool-result blocks stream
  in, and passed to the normaliser alongside the messages.
- **Surfaces.** Tool-list characters are the compact JSON of `{name, description, inputSchema}` per tool, summed.
  Instructions characters are those of `initialize`'s `instructions`.

## Risks / Trade-offs

- [2.x behaviour changes break proofs: to-many `associate` default, `length` counting distinct elements, `first()`
  ranking, unique keys needing `not_null`] → Fix the reference query. Raise a task no single 2.5 query answers to the
  user as a gap.
- [The mcp 2.x migration touches the probe, the Motley warm-up and the test fakes all at once] → Migrate them behind
  the existing tests first, then add the new behaviour.
- [`result_tokens` overcounts by the turn's own output tokens] → It is named an estimate, and the exact per-turn usage
  stays on the trace.
- [Argument-error text patterns drift with SLayer wording] → Classify by exception class first. Pin the patterns with
  live captures, so a wording change fails a test instead of silently miscounting.
- [The flavoured profiles stay untested live until SLayer ships `--flavor`] → Their argv, probe-abort path and report
  columns are covered by tests against fake servers.
- [The committed baseline is a 1.8.5 run while the harness is on 2.5] → The README says so. The new measures show
  "—" for it.
