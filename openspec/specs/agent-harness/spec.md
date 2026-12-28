# agent-harness Specification

## Purpose
Defines the contract any agent implements to be benchmarked, and the hermetic Claude Agent SDK agent that runs the
SLayer MCP server verbatim in two tool profiles.

## Requirements

### Requirement: Agent contract
An agent SHALL receive only the task prompt text (led by one sentence stating the task's pinned date, when it has one),
the profile name, and the trial environment (store path, database path, credentials, budgets, the client's tool-search
mode, the run's toolset when it has one, the task's pinned date for SLayer's clock when it has one, in the Motley
profiles the Motley MCP URL and the trial's Motley user id, and, in `sql+python`, the business rules text of the
task's database for a `jaffle` task and for a `memory` task). It MUST NOT receive the task's dataset name, covers,
suite, hold-out mark, comparison rules, expectations, lookup reference, required arguments, reference SLayer query,
naive SQL or truth. It SHALL return a submission (`columns`, `rows`, `message`, or none) and a normalized trace: the
profile; an ordered list of tool calls, each with tool name, arguments, raw result text, parsed result (columns and
rows, warnings) when the tool is a SLayer or Motley `query` or the `sql` tool, an error flag, for the Python tool its
audit log, and the call's turn, estimated result tokens and elapsed time (see Turn usage and call timing); the
per-turn usage; plus usage (input, output, cache read and cache write tokens), cost, duration, turn count and end
reason (`submitted`, `max_turns`, `timeout`, `error`, `auto_fail`). A trace written before turns, result tokens and
elapsed times were recorded SHALL load with them absent.

#### Scenario: Agent sees only the prompt
- **WHEN** a trial is started for a task
- **THEN** the agent-facing inputs contain the prompt text and none of the task's other fields

#### Scenario: Pinned date reaches the agent
- **WHEN** a trial is started for a task with `now: 2026-01-15` and for a task without `now`
- **THEN** the first agent's prompt starts with "Today is Thursday, 15 January 2026." and its trial environment carries the date, and the second's prompt is the task prompt unchanged with no date in its environment

#### Scenario: Motley trial environment
- **WHEN** a trial is started in `motley`
- **THEN** the agent's trial environment carries the Motley MCP URL and the trial's Motley user id, and still none of the task's other fields

#### Scenario: Business rules only for raw SQL on Jaffle
- **WHEN** a `jaffle` task's and a `memory` task's trials start in `sql+python`, `slayer` and `motley`, and a `capability` task's trial starts in `sql+python`
- **THEN** only the `sql+python` trial environments of the `jaffle` task and of the `memory` task carry business rules text: the Jaffle rules for the first and the bench rules for the second

#### Scenario: Lookup hides its reference
- **WHEN** a trial is started for a lookup
- **THEN** the agent-facing inputs contain the prompt text and neither the reference nor its accepted spellings

#### Scenario: Trace round-trip
- **WHEN** a normalized trace is serialized to JSON and read back
- **THEN** it equals the original

#### Scenario: Old trace loads
- **WHEN** a trace written without per-turn usage or per-call turns, result tokens and elapsed times is read
- **THEN** it loads with those absent

### Requirement: Hermetic Claude session
The Claude Agent SDK agent SHALL run each trial in an empty Claude configuration directory, with no built-in tools,
no settings sources, and only the MCP servers its profile declares: the SLayer server and the in-process `bench`
server in the SLayer profiles, the Motley server and the `bench` server in the Motley profiles, and only the `bench`
server in `sql+python`. After connecting it MUST verify that the loaded MCP servers are exactly the declared ones and
that each is connected, and otherwise abort the trial with end reason `error` and a message naming the server and its
status. The SLayer MCP server SHALL run as `slayer mcp` over stdio on the trial's store copy followed by the profile's
server arguments and then, when the trial environment carries a toolset, `--toolset <toolset>`, with a sanitized
environment (an allow-list; no Claude or Anthropic credentials) plus `SLAYER_NOW` set to the task's pinned date when
the task has one; a `SLAYER_NOW`, `SLAYER_MCP_FLAVOR` or `SLAYER_MCP_TOOLSET` in the host environment MUST NOT reach
the server. The Motley MCP server SHALL be reached over HTTP at the run's Motley URL, with the trial's Motley user id
sent as the `X-Storyline-Dev-User-Id` header on every request and no credentials. Telemetry and non-essential traffic
SHALL be disabled, the prompt-caching mode pinned, and the client's tool search pinned on or off per the trial's
tool-search mode (never inherited from the host). The system prompt SHALL be minimal, generic and identical across
tasks and profiles, except that the SLayer and Motley profiles alone carry one sentence telling the agent to request
`query` results as JSON so numbers are exact, and that a trial environment carrying business rules text appends that
text, verbatim, under a heading naming it as the business rules of the database; it SHALL ask every agent to submit
exact, unrounded values with null as the label of a group whose key is unknown; it MUST NOT mention SLayer or Motley
features or tasks.

#### Scenario: Leaked server aborts
- **WHEN** after connecting the session reports an MCP server the profile did not declare
- **THEN** the trial ends with end reason `error` and a message naming the server

#### Scenario: Missing or failed server aborts
- **WHEN** after connecting a declared MCP server is not reported, or is reported with a status other than connected
- **THEN** the trial ends with end reason `error` and a message naming the server and its status, and no prompt is sent

#### Scenario: SLayer subprocess has no credentials
- **WHEN** the SLayer server is launched
- **THEN** its environment contains no `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_API_KEY` or `ANTHROPIC_AUTH_TOKEN`

#### Scenario: Pinned clock reaches SLayer only when the task pins it
- **WHEN** the SLayer server is launched for a task with `now: 2026-01-15`, and for a task without `now` while the host sets `SLAYER_NOW`
- **THEN** the first server's environment has `SLAYER_NOW=2026-01-15` and the second's has no `SLAYER_NOW`

#### Scenario: Flavour arguments reach the server
- **WHEN** sessions start in `slayer`, `slayer-sql` and `slayer-json+python`
- **THEN** their SLayer commands end with `mcp --storage <store>`, `mcp --storage <store> --flavor sql` and `mcp --storage <store> --flavor json` respectively

#### Scenario: Toolset argument reaches the server
- **WHEN** sessions start in `slayer` and `slayer-sql` with a trial environment carrying toolset `query`, and in `slayer-sql` with one carrying none
- **THEN** their SLayer commands end with `mcp --storage <store> --toolset query`, `mcp --storage <store> --flavor sql --toolset query` and `mcp --storage <store> --flavor sql` respectively

#### Scenario: Host flavour and toolset do not reach the server
- **WHEN** the SLayer server is launched while the host sets `SLAYER_MCP_FLAVOR=sql` and `SLAYER_MCP_TOOLSET=query`
- **THEN** its environment has neither variable

#### Scenario: Tool search pinned
- **WHEN** sessions start with tool search on and with tool search off, while the host sets the opposite value
- **THEN** the agent's environment sets tool search to on and off respectively

#### Scenario: No SLayer in the raw-SQL profile
- **WHEN** a session starts in `sql+python`
- **THEN** no SLayer server is configured or launched, and a SLayer server reported after connecting aborts the trial

#### Scenario: Motley server carries the trial identity
- **WHEN** a session starts in `motley` or `motley+python`
- **THEN** the only data server configured is the Motley server at the run's Motley URL, every request to it carries `X-Storyline-Dev-User-Id` with the trial's user id, and a SLayer server reported after connecting aborts the trial

#### Scenario: System prompt per profile
- **WHEN** the system prompts of the nine profiles are compared for a trial environment without business rules
- **THEN** they are equal apart from the JSON-results sentence, which appears in every SLayer and Motley profile and not in `sql+python`

#### Scenario: Business rules in the system prompt
- **WHEN** a session starts in `sql+python` with a trial environment carrying business rules text
- **THEN** its system prompt is the `sql+python` prompt followed by the business rules heading and the text verbatim

### Requirement: Profiles
The profiles SHALL be `slayer`, `slayer+python`, `slayer-sql`, `slayer-sql+python`, `slayer-json`,
`slayer-json+python`, `sql+python`, `motley` and `motley+python`. Each SLayer profile SHALL carry the extra arguments
its SLayer server starts with: none for `slayer` and `slayer+python` (the server's default flavour), `--flavor sql` for
`slayer-sql` and `slayer-sql+python`, and `--flavor json` for `slayer-json` and `slayer-json+python`. Every SLayer
profile SHALL expose every tool its SLayer MCP server advertises plus `submit_answer`, and those ending in `+python`
SHALL additionally expose a Python tool that runs code in a subprocess with a fresh sandbox working directory, a
sanitized environment, CPU-time and memory limits, a per-call timeout, pandas, numpy and duckdb installed, and an audit
hook recording file opens and subprocess launches. Profile `motley` SHALL expose every tool the Motley MCP server
advertises plus `submit_answer`, and profile `motley+python` those plus the same Python tool. Profile `sql+python` SHALL
expose `submit_answer`, the same Python tool, and the `sql` tool, and no SLayer or Motley tool; its Python tool MUST NOT
be given the database path.

#### Scenario: Profile tool sets
- **WHEN** a session starts in each profile
- **THEN** the model is offered exactly the SLayer tools plus `submit_answer` in `slayer`, `slayer-sql` and `slayer-json`, those plus the Python tool in `slayer+python`, `slayer-sql+python` and `slayer-json+python`, the Motley tools plus `submit_answer` in `motley`, those plus the Python tool in `motley+python`, and exactly `submit_answer`, the Python tool and `sql` in `sql+python`

#### Scenario: Python audit log
- **WHEN** code in the Python tool opens a file outside its sandbox directory
- **THEN** the call's audit log in the trace records the path

#### Scenario: Python timeout
- **WHEN** code in the Python tool runs past its timeout
- **THEN** the call returns an error result and the session continues

### Requirement: Answer submission
`submit_answer` SHALL accept `columns` (list of names), `rows` (list of lists) and `message` (text). The first
submission ends the trial. A submission whose rows do not all have `len(columns)` values MUST be rejected back to the
agent as a tool error without ending the trial.

#### Scenario: Ragged submission rejected
- **WHEN** the agent submits a row with fewer values than columns
- **THEN** the tool returns an error and the trial continues

### Requirement: Budgets and end reasons
A trial SHALL end at the first of: a valid submission, the turn budget (default 60), or the wall-clock budget
(default 15 minutes); the end reason SHALL be recorded and a partially streamed transcript kept on disk. Usage SHALL be
taken from the session's final result message, falling back to de-duplicated per-turn usage marked `partial` when
the session ends abnormally.

#### Scenario: Timeout keeps the transcript
- **WHEN** a trial exceeds its wall-clock budget
- **THEN** its end reason is `timeout` and the transcript written so far is on disk

### Requirement: SQL tool
The `sql` tool SHALL take one DuckDB SQL statement and run it on a read-only connection to the trial's database copy
with external access disabled and configuration locked, so that it cannot modify the database, read or write any other
file, attach a database, install or load extensions, reach the network, or re-enable any of these. Each call SHALL use
its own connection, closed when the call ends. Input with zero or more than one statement MUST be rejected as a tool
error. A call SHALL time out after 60 seconds: the statement is interrupted, the call returns an error result, and the
session continues; no work of a timed-out call MAY overlap a later call. The result SHALL be a JSON object with
`columns`, `rows` (at most 1,000, fetched without materializing more than 1,001) and `truncated`, with dates and
timestamps as ISO strings and decimals as numbers; a database error SHALL be returned as a tool error carrying the
database's message. The tool description SHALL name the dialect and read-only access and MUST NOT name tables or
SLayer.

#### Scenario: Query result
- **WHEN** the agent runs `select region, sum(amount) as revenue from orders_flat group by 1`
- **THEN** the tool returns the columns and rows as JSON with `truncated` false

#### Scenario: Batch rejected
- **WHEN** the input holds two statements separated by a semicolon
- **THEN** the tool returns an error and runs neither

#### Scenario: Escape attempts fail
- **WHEN** the agent tries to read a host file, `ATTACH` another database, `COPY` to a file, `INSTALL` or `LOAD` an extension, re-enable external access, or insert into a table
- **THEN** each call returns an error and the database file is unchanged

#### Scenario: Timeout does not leak into the next call
- **WHEN** a long-running statement exceeds the timeout and the agent then runs a short query
- **THEN** the first call returns a timeout error and the second returns its own correct result

#### Scenario: Row cap
- **WHEN** a statement returns 1,500 rows
- **THEN** the tool returns 1,000 rows with `truncated` true

### Requirement: Turn usage and call timing
The normalized trace SHALL hold the input-side usage of every API turn (input, cache read and cache write tokens), one
entry per assistant message, in order, de-duplicated by message id; output tokens come from the session's final result
only. Every tool call SHALL carry the 1-based index of the turn that issued it; an estimate of the tokens its result
added, being the growth of the turn's prompt (input plus cache read plus cache write) from the issuing turn to the next,
split among the calls of the issuing turn in proportion to the length of their result texts (equally when all are
empty), absent for calls of the last turn and when the prompt did not grow; and the seconds from the prompt being sent
to its result arriving, on a monotonic clock, absent when no result arrived. Connection and server-checking time SHALL
NOT count towards elapsed times.

#### Scenario: Calls carry their turn
- **WHEN** turn 1 issues one call and turn 2 issues two calls
- **THEN** the trace has two turn usages, the first call has turn 1 and the other two turn 2

#### Scenario: Result tokens split by result length
- **WHEN** turn 2's prompt is 1,000 tokens, turn 3's is 1,400, and turn 2 issued two calls whose results are 300 and 100 characters long
- **THEN** their result tokens are 300 and 100

#### Scenario: No result tokens without a next turn or growth
- **WHEN** a call is issued in the last turn, or the next turn's prompt is not larger
- **THEN** its result tokens are absent

#### Scenario: Elapsed time of a call
- **WHEN** the prompt is sent at t=10 s and a call's result arrives at t=13.5 s
- **THEN** the call's elapsed time is 3.5 s, and a call whose result never arrived has none
