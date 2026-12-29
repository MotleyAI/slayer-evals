# benchmark-runs Specification

## Purpose
Runs selected tasks against agents in isolated trials, in a chosen run mode, and records every verdict, trace and
transcript so a run can be reported and audited.

## Requirements

### Requirement: Run selection
A run SHALL be selectable by task ids, covered rows, suites, split, profiles and models, and SHALL take a tool-search
mode, `on` or `off`, and optionally a toolset, `all` or `query`. The suites SHALL be `capability`, `combo`, `trap`,
`jaffle`, `memory` and `explore`. The rows SHALL be those a task may cover, the C rows included. The split SHALL be
`tune` (the tasks not marked hold-out), `holdout` (the tasks marked hold-out) or `all`. The profiles SHALL be those the
agent harness defines. The defaults SHALL be all tasks of every suite and of both parts of the split, the three
profiles `slayer`, `slayer+python` and `sql+python`, model Opus 5.5 (`claude-opus-5-5`), N = 1 trial, tool search `on`
and no toolset; the flavoured and Motley profiles run only when selected. When a toolset is given, the SLayer server of
every SLayer profile of the run, and the server the run probes before it starts, SHALL be started with it; when none
is given, no toolset argument SHALL be passed.

#### Scenario: Row filter
- **WHEN** a run is started with rows Q1 and Q4
- **THEN** exactly the tasks covering Q1 or Q4 run

#### Scenario: Suite filter
- **WHEN** a run is started with suite `jaffle`
- **THEN** exactly the `jaffle` tasks run

#### Scenario: Default profiles
- **WHEN** a run is started without a profile selection
- **THEN** every selected task runs in `slayer`, `slayer+python` and `sql+python`, and in no flavoured or Motley profile

#### Scenario: Tool-search mode
- **WHEN** a run is started with tool search `off`, and another without a tool-search mode
- **THEN** every trial of the first runs with tool search off and every trial of the second with tool search on

#### Scenario: New suites and rows selectable
- **WHEN** a run is started with suite `memory`, and another with row C21
- **THEN** the first runs exactly the `memory` tasks and the second exactly the tasks covering C21

#### Scenario: Split filter
- **WHEN** runs are started with split `tune`, `holdout` and `all` over a task set of 6 tasks of which 2 are hold-out
- **THEN** they run 4, 2 and 6 tasks, and a run without a split runs 6

#### Scenario: Split combines with other filters
- **WHEN** a run is started with suite `trap` and split `holdout`
- **THEN** exactly the hold-out trap tasks run

#### Scenario: Toolset reaches probe and trials
- **WHEN** a run is started with toolset `query` in `slayer` and `slayer-sql`, and another without a toolset
- **THEN** in the first, the probed servers and every trial's SLayer server are started with `--toolset query`; in the second, none is started with a toolset argument

#### Scenario: Unknown toolset refused
- **WHEN** a run is started with toolset `minimal`
- **THEN** it is refused naming the accepted values

### Requirement: Run modes
A run SHALL take a mode chosen at launch: `repeat`, which runs every selected (task, profile, model) N times; or
`until-pass`, which runs it until a trial passes or N trials have run, whichever comes first. A trial passes iff its
verdict passed; trials ending in `timeout`, `max_turns` or `error` count as failed and are retried in `until-pass`.

#### Scenario: Repeat runs N times
- **WHEN** mode is `repeat` with N = 3
- **THEN** each selected combination has exactly 3 trials

#### Scenario: Until-pass stops at first pass
- **WHEN** mode is `until-pass` with N = 3 and the second trial passes
- **THEN** that combination has exactly 2 trials and is recorded as passed after 2 attempts

#### Scenario: Until-pass exhausts
- **WHEN** mode is `until-pass` with N = 3 and no trial passes
- **THEN** that combination has 3 trials and is recorded as failed

### Requirement: Trial isolation
Each trial SHALL run on its own fresh copy of its task's dataset — the database and the store template — in its own
process, so that no trial can observe another's models, memories or data changes. A trial in a Motley profile SHALL
additionally get its own Motley organization, seeded from its store copy, so that it cannot observe another trial's
models or memories; all Motley organizations of a run whose tasks share a dataset SHALL read the run's one database
file of that dataset, which the Motley backend opens read-only. Trials SHALL run concurrently up to a configurable
limit (default 3).

#### Scenario: Agent-created model does not leak
- **WHEN** a trial creates a model and a later trial of another task lists models
- **THEN** the later trial does not see it

#### Scenario: Trial gets its task's dataset
- **WHEN** a run holds a `bench` task and a `jaffle` task
- **THEN** each trial's database and store copies are those of its own task's dataset

#### Scenario: Motley trials get their own organization
- **WHEN** two Motley trials run
- **THEN** each is seeded under its own user id, and their agents send different user ids

### Requirement: Explicit authentication
A run MUST be told explicitly whether to use subscription authentication or an API key, and SHALL read credentials
from an optional env file. In subscription mode it MUST require `CLAUDE_CODE_OAUTH_TOKEN` and blank any API key in the
agent's environment; in API-key mode it MUST require `ANTHROPIC_API_KEY` and blank the OAuth token. It MUST NOT infer
the mode from which credential happens to be present.

#### Scenario: Mode not given
- **WHEN** a run is started without choosing an auth mode
- **THEN** it refuses to start and says how to choose

#### Scenario: Missing credential
- **WHEN** subscription mode is chosen and no OAuth token is available
- **THEN** the run refuses to start naming the missing variable

### Requirement: SLayer under test
A run SHALL use the pinned SLayer release (2.5.0) by default and accept an alternative `slayer` command (for a local
checkout). Before the first trial it SHALL start each distinct SLayer server command its selected profiles use (the
command, `mcp`, a store copy and the profile's server arguments), with the same sanitized environment as a trial and no
`SLAYER_NOW`, complete an MCP `initialize` and list its tools; when a server fails to start, initialize or list its
tools, the run MUST stop before any trial with an error naming every selected profile that uses that command and the
end of the server's error output. It SHALL record the SLayer version, the agent SDK version, the model id, budgets,
run mode, N, auth mode and tool-search mode.

#### Scenario: Local SLayer override
- **WHEN** a run is started with a custom SLayer command
- **THEN** every trial launches that command and the recorded SLayer version is the one it reports

#### Scenario: Unsupported server arguments stop the run
- **WHEN** a run selects `slayer` and `slayer-sql` against a SLayer whose `mcp` command rejects `--flavor`
- **THEN** the run stops before any trial with an error naming `slayer-sql` and the server's error output, and no results are written

#### Scenario: One probe per distinct command
- **WHEN** a run selects `slayer`, `slayer+python` and `slayer-json`
- **THEN** exactly two SLayer servers are probed: one without and one with `--flavor json`

#### Scenario: Host clock does not reach the probe
- **WHEN** the host sets `SLAYER_NOW` and a run starts
- **THEN** no probed server's environment has `SLAYER_NOW`

### Requirement: Run output
A run SHALL write, under a timestamped run directory: one results line per trial (task, dataset, covers, whether the
task is hold-out, profile, model, trial index, SLayer version, verdict with reasons, trial measures, end reason, usage,
cost, duration), the normalized trace and the raw transcript per trial, the run metadata, and the report. The run
metadata SHALL record the toolset the run was given, if any, and, for every selected profile and every MCP server its
sessions load, the number of tools served, the characters of the tool list (each tool's name, description and input
schema as compact JSON) and the characters of the server's instructions: for a SLayer server from its probe, for the
Motley server from the warm-up session, and for the `bench` server from the tools that profile's sessions register. A
results line's SLayer version SHALL be the version of the SLayer that answered the trial: the version the run recorded
for the local SLayer, or, for a Motley trial, the Motley backend's SLayer version the run was given. Results SHALL be
written as each trial completes, so an interrupted run keeps completed trials. A results line without a dataset SHALL
read as dataset `bench`, a results line without trial measures SHALL read as having none, a results line without a
hold-out mark SHALL read as split unknown, and run metadata without a tool-search mode, a toolset or served surfaces
SHALL read as tool search `on` with no toolset and no surfaces recorded. A trial whose task is marked `xfail` for the
trial's profile SHALL run and be reported separately from the pass rate; a trial in a profile the task's `xfail` does
not name SHALL count normally.

#### Scenario: Interrupted run keeps results
- **WHEN** a run is interrupted after some trials completed
- **THEN** the results file holds a line for each completed trial

#### Scenario: Results carry the dataset
- **WHEN** a `jaffle` task's trial completes
- **THEN** its results line records dataset `jaffle`

#### Scenario: Results carry the measures
- **WHEN** a trial completes
- **THEN** its results line carries the trial measures that grading computed from its trace

#### Scenario: Served surfaces recorded
- **WHEN** a run in `slayer` and `sql+python` starts
- **THEN** its metadata records the SLayer server's and the `bench` server's tool counts, tool-list sizes and instructions sizes for `slayer`, and the `bench` server's for `sql+python`, and the `bench` tool names recorded for each profile equal those its sessions register

#### Scenario: Old run files load
- **WHEN** a results line without measures or a hold-out mark and run metadata without a tool-search mode, a toolset or surfaces are read
- **THEN** they load with no measures, split unknown, tool search `on`, no toolset and no surfaces

#### Scenario: Profile-scoped xfail
- **WHEN** a task's `xfail` names only `motley` and `motley+python`, and the task runs in `slayer` and `motley`
- **THEN** the `motley` trial's results line carries the xfail issue and the `slayer` trial's does not

#### Scenario: Results line names its SLayer version
- **WHEN** a run with the Motley backend's SLayer version `2.5.0` completes a trial in `slayer` and one in `motley`
- **THEN** the `slayer` line carries the SLayer version recorded in the run metadata and the `motley` line carries `2.5.0`

#### Scenario: Results line without a version rejected
- **WHEN** a report is generated from a results file whose line lacks the SLayer version
- **THEN** loading fails naming the missing field

#### Scenario: Results carry the split
- **WHEN** trials of a hold-out task and of a task that is not hold-out complete
- **THEN** the first's results line records hold-out true and the second's false

#### Scenario: Toolset recorded
- **WHEN** a run started with toolset `query` writes its metadata, and so does a run started without one
- **THEN** the first records toolset `query` and the second records none

### Requirement: Auto-failed trials
A trial of a task with `uses_saved`, or of a lookup of kind `metric`, in profile `sql+python` SHALL NOT start an agent:
it SHALL be recorded as a trial with end reason `auto_fail`, a trace holding only the profile, and the verdict grading
gives it, and it counts in every total like any other trial. In `until-pass` mode such a combination SHALL have exactly
one trial.

#### Scenario: Saved-definition task in raw SQL
- **WHEN** a run includes task `q23-monthly-by-region` (which uses `monthly_rev`) in `sql+python`
- **THEN** its results line has end reason `auto_fail`, a failed verdict naming `monthly_rev`, and no transcript, and no agent process was started

#### Scenario: Metric lookup in raw SQL
- **WHEN** a run includes a lookup of kind `metric` and a lookup of kind `field` in `sql+python`
- **THEN** the first has end reason `auto_fail` and a failed verdict naming its reference, with no agent process started, and the second runs an agent

### Requirement: Motley under test
A run that selects a Motley profile SHALL take the Motley MCP URL (default `http://localhost:8100/api/v1/mcp/`), a
seed command and the SLayer version the Motley backend runs, and MUST refuse to start, naming the missing option, when
no seed command or no backend SLayer version is given. It MUST also refuse to start when the backend's SLayer version
is not a valid version number, or is older than 2.0, saying that the Motley backend must run SLayer 2.x, since the
stores it seeds are SLayer 2.x documents. Before each Motley trial it SHALL run the seed command with `--user-id <id>
--store <the trial's store copy> --db <the run's database file of the trial's dataset, as an absolute path>`, with the
run's environment minus the Claude and Anthropic credentials, within the trial's concurrency slot, under a timeout, and
SHALL stop the command and every process it started when the timeout passes or the run is interrupted. The user id
SHALL match `[A-Za-z0-9_-]{1,64}`, SHALL be derived from the run directory and the trial, and SHALL differ between any
two trials and between any two runs. A seed that fails or times out SHALL end that trial with end reason `error` and an
error carrying the end of the seed's error output, without starting an agent. Before the first trial the run SHALL, for
each dataset that the run's Motley trials use, seed one warm-up organization from that dataset's store and database
under a user id of its own, and SHALL complete an MCP `initialize` and list the tools with a warm-up user's id; any
failure of either MUST stop the run before any trial, naming the cause. The run metadata SHALL record the Motley URL
and the server name and version that `initialize` reports, and SHALL record neither when no Motley profile is selected.

#### Scenario: Motley profile without a seed command
- **WHEN** a run selects `motley` and gives no seed command
- **THEN** it refuses to start and names the missing option

#### Scenario: Motley profile without the backend's SLayer version
- **WHEN** a run selects `motley` with a seed command but no backend SLayer version
- **THEN** it refuses to start, names the missing option, and seeds nothing

#### Scenario: Motley backend on SLayer 1.x refused
- **WHEN** a run selects `motley` with backend SLayer version `1.8.2`, `2.0rc1` or `garbage`
- **THEN** it refuses to start and seeds nothing, saying that the backend must run SLayer 2.x (or that the version is invalid); with `2.0.0`, `2.5.0` or `10.0` it starts

#### Scenario: Seed before each Motley trial
- **WHEN** a Motley trial runs
- **THEN** the seed command ran first with the trial's user id, the trial's store copy and the run's database file of the trial's dataset as an absolute path, and the agent receives the same user id

#### Scenario: Warm-up per dataset
- **WHEN** a run selects `motley` with a `bench` task and a `jaffle` task
- **THEN** two warm-up organizations are seeded under two different user ids, each from its own dataset's store and database

#### Scenario: Seed failure ends the trial
- **WHEN** the seed command exits with an error for a trial
- **THEN** that trial ends with end reason `error`, its error carries the seed's error output, and no agent is started

#### Scenario: Seed timeout leaves no processes
- **WHEN** the seed command, and a process it started, run past the seed timeout
- **THEN** the trial ends with end reason `error` and neither process survives

#### Scenario: Warm-up failure stops the run
- **WHEN** the warm-up seed fails, or the Motley server cannot be reached or refuses the request
- **THEN** the run stops before any trial with an error naming the cause

#### Scenario: Motley metadata
- **WHEN** a run with a Motley profile completes
- **THEN** its metadata records the Motley URL, the server name and version reported by `initialize`, and the Motley server's tool count, tool-list size and instructions size from the warm-up session

### Requirement: Datasets of a run
A run SHALL build, or load from a given build directory, only the datasets its selected tasks use. A given build
directory SHALL be the build root holding one subdirectory per dataset; a run MUST refuse to start when the
subdirectory of any dataset it needs is missing or incomplete, naming every such dataset. Truth for each task SHALL be
computed on its own dataset.

#### Scenario: Only needed datasets built
- **WHEN** a run selects only `bench` tasks and no build directory is given
- **THEN** the Jaffle dataset is not built

#### Scenario: Missing dataset reported
- **WHEN** a run selects `bench` and `jaffle` tasks with a build directory that holds neither subdirectory
- **THEN** it refuses to start naming both `bench` and `jaffle`

### Requirement: Lookups run without truth
A run SHALL compute no truth for a lookup and SHALL grade it from the task and the submission alone; a run holding
only lookups SHALL still build their dataset, since the agent searches its store.

#### Scenario: Lookup trial graded
- **WHEN** a run holds one lookup and one question
- **THEN** truth is computed for the question only, both trials are graded, and both results lines carry a verdict
