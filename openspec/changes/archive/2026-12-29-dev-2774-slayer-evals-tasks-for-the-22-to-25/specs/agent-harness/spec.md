## MODIFIED Requirements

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
