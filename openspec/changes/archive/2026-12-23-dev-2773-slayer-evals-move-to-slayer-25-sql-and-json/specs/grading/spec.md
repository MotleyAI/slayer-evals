## MODIFIED Requirements

### Requirement: Trace flags
The verdict SHALL carry informational booleans that do not affect `passed`: `used_python` (any call to the Python
tool), `raw_sql` (any `sql` call, or any argument of a SLayer or Motley tool that carries SQL over the source tables: a
dataset `source` that is a query rather than a table name, a field's `expression` or `filter`, an aggregation's
`expression`, dataset filters (`add_filters`), or such SQL inside an inline population or extension of a `query`
stage; the pre-2.0 spellings of each — a model's or column's `sql`, a column `filter`, an aggregation `formula`, model
filters, SQL inside an inline `source_model` — SHALL count too), `slayer_sql` (any SLayer `query` call with a non-empty
top-level `sql` statement, which does not by itself make `raw_sql` true), `edited_models` (any `create_dataset` or
`edit_dataset` call, or the pre-2.0 `create_model` or `edit_model`), `query_errors` and `several_queries` (more than
one `query` or `sql` call). `query_errors` SHALL be true iff a data tool call returned an error, where the data tools are
every SLayer tool in the SLayer profiles, the `sql` tool in `sql+python`, and Motley's `query`, `inspect`, `search`,
`create_model`, `edit_model`, `delete`, `save_memory` and `switch_branch` in the Motley profiles. A verdict written
before `slayer_sql` existed SHALL read it as false.

#### Scenario: Flags from a trace
- **WHEN** a trace has two `query` calls, one failed, a `create_dataset` whose `source` is a SELECT statement, and a Python call
- **THEN** `several_queries`, `query_errors`, `edited_models`, `raw_sql` and `used_python` are all true, and `passed` depends only on `correct` and `single_query`

#### Scenario: Table source is not raw SQL
- **WHEN** a trace's only dataset edit is a `create_dataset` whose `source` is the table name `orders`
- **THEN** `edited_models` is true and `raw_sql` is false

#### Scenario: SLayer SQL is not raw SQL
- **WHEN** a `slayer-sql` trace's only queries are `query` calls with a top-level `sql` statement
- **THEN** `slayer_sql` is true and `raw_sql` is false

#### Scenario: Pre-2.0 spellings still flagged
- **WHEN** a trace has a `query` whose inline `source_model` carries a column `sql`
- **THEN** `raw_sql` is true

#### Scenario: Flags from a raw-SQL trace
- **WHEN** a `sql+python` trace has two `sql` calls, one failed
- **THEN** `raw_sql`, `query_errors` and `several_queries` are true and `edited_models` and `slayer_sql` are false

#### Scenario: Motley product-tool errors are not query errors
- **WHEN** a `motley` trace has a failed `create_document` call and no other failed call
- **THEN** `query_errors` is false, and it is true when an `inspect` or `query` call fails instead

## ADDED Requirements

### Requirement: Trial measures
Grading SHALL compute, as a function of the task, its truth, the trace and the verdict only, a trial's measures:
- the trace's turn count, and the number of calls per tool;
- the number of failed `query` or `sql` calls before the first successful one, or of all failed ones when none
  succeeded, and the 1-based call index of the first successful one, if any;
- help reads, and help reads before the first `query` or `sql` call: in the SLayer profiles one per help topic an
  `inspect` call requests (each `help:<topic>` reference, each of a list counting once, and one for a listing of the
  topics with entity type `help` and no reference); in the Motley profiles one per `memory:help.*` reference of an
  `inspect` call; none in `sql+python`;
- argument errors and SLayer errors, partitioning the data tool calls that returned an error: an argument error is one
  whose arguments do not fit the tool's declared input (the input-schema validation error of the MCP server, SLayer's
  refusal of an argument the tool does not take, or a validation error of the query object), recognised first from the
  error's exception class and then from its text; every other error of a data tool is a SLayer error;
- the first correct call — for a `match` task the first `query` or `sql` call whose own result matches the truth, for
  an error or warning task the first call that produced an expected kind — and its elapsed time, both absent when there
  is none;
- the total tokens: input, cache read, cache write and output tokens of the trial's usage;
- the struggle signals the trace shows: `help_before_query` (a help read before the first `query` or `sql` call),
  `repeated_error` (two consecutive calls of the same tool returning the same error text, after whitespace is
  normalized), `assembled_answer` (`correct` but not `single_query`, with at least two successful `query` or `sql`
  calls) and `long_exploration` (at least 5 calls other than `query`, `sql`, the Python tool and `submit_answer` before
  the first `query` or `sql` call, or at least 5 such calls and none).
The trial with no agent run (`auto_fail`) SHALL have measures with zero counts, no first correct call and no struggle
signals.

#### Scenario: Failed queries before the first success
- **WHEN** a trace's calls are `inspect`, a failed `query`, a failed `query`, a successful `query`
- **THEN** the measures record 2 failed queries before the first success, at call 4

#### Scenario: Help reads counted per topic
- **WHEN** a `slayer` trace has `inspect(reference=['help:time', 'help:queries'], entity_type='help')`, then `inspect(entity_type='help')`, then a `query`
- **THEN** it has 3 help reads, all before the first query, and the `help_before_query` signal

#### Scenario: Argument errors apart from SLayer errors
- **WHEN** a trace has a `query` refused for an argument the tool does not take, a `query` failing input-schema validation, and a `query` failing with `TimeDimensionFieldError`
- **THEN** it has 2 argument errors and 1 SLayer error, and `query_errors` is true

#### Scenario: First correct call and its time
- **WHEN** call 3 is the first `query` whose result matches the truth and its result arrived 12.5 s after the prompt
- **THEN** the first correct call is 3 at 12.5 s

#### Scenario: Repeated identical error
- **WHEN** two consecutive `query` calls return the same error text apart from whitespace
- **THEN** the trial has the `repeated_error` signal, and it does not when another call sits between them or the texts differ

#### Scenario: Long exploration
- **WHEN** a trace makes 5 `inspect` or `search` calls before its first `query`, and another makes 4
- **THEN** the first has the `long_exploration` signal and the second does not

#### Scenario: Assembled answer
- **WHEN** a correct trial has no single query matching the truth and three successful `query` calls
- **THEN** it has the `assembled_answer` signal
