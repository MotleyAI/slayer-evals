## MODIFIED Requirements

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

## ADDED Requirements

### Requirement: Lookups run without truth
A run SHALL compute no truth for a lookup and SHALL grade it from the task and the submission alone; a run holding
only lookups SHALL still build their dataset, since the agent searches its store.

#### Scenario: Lookup trial graded
- **WHEN** a run holds one lookup and one question
- **THEN** truth is computed for the question only, both trials are graded, and both results lines carry a verdict
