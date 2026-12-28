# grading Specification

## Purpose
Scores one trial deterministically on two questions — is the answer correct, and is it exactly the result of a single
SLayer query — and records informational flags about the trace, from the task, its truth, the agent's submission and
its normalized trace.

## Requirements

### Requirement: Deterministic, self-contained verdict
A verdict SHALL be a function of (task, truth, submission, trace) only, where the trace carries the trial's profile and
a lookup has no truth: no file, network or database access, no agent or SDK objects. It SHALL report two booleans —
`correct` and `single_query` — each with human-readable reasons, and `passed` = both. A trial without a submission MUST
fail both with reason `no submission`. In profile `sql+python`, a task that names a saved SLayer definition
(`uses_saved`) MUST fail both with a reason naming the definitions, and a lookup of kind `metric` MUST fail both with a
reason naming its reference as a saved SLayer metric, whatever the trace holds.

#### Scenario: Same inputs, same verdict
- **WHEN** a verdict is computed twice from identical inputs
- **THEN** the two verdicts are equal

#### Scenario: Missing submission
- **WHEN** the trace ends without a submission
- **THEN** `correct` and `single_query` are false and the reasons say `no submission`

#### Scenario: Saved definition auto-fails raw SQL
- **WHEN** a task with `uses_saved: [monthly_rev]` is graded for profile `sql+python`
- **THEN** `correct` and `single_query` are false and the reasons name `monthly_rev`

#### Scenario: Metric lookup auto-fails raw SQL
- **WHEN** a lookup of kind `metric` with reference `orders.aov` is graded for profile `sql+python`, and a lookup of kind `field` is graded there with a right answer
- **THEN** the first fails both criteria with a reason naming `orders.aov`, and the second is correct

### Requirement: Table comparison
Two tables SHALL match when, after column resolution, the key and value columns' rows are equal as multisets
(or as sequences when `ordered`), with numeric values equal within `tolerance`, NULL equal only to NULL (or, when the
task sets `null_as_zero`, NULL also equal to 0 in value columns), NaN treated as NULL, and dates and timestamps compared
after normalization to ISO form. A list-valued cell SHALL compare as the set of its normalized non-NULL elements,
ignoring element order and repeats, with numeric elements equal within `tolerance`; in a column whose truth cells are
lists, a result cell holding JSON list text or comma-separated text SHALL compare as the set of its elements the same
way, while text in any other column is compared as text. NULL SHALL NOT equal an empty list. Column resolution SHALL
map each truth column to a result column by exact name, else by `.name` suffix, else by a flattened `a__b` form; a
truth column that resolves by name to more than one column MUST make the match fail with a reason naming it. Truth
columns that resolve by name to no column SHALL be matched by values: the tables match if some one-to-one assignment
of those truth columns to the result columns not already used makes the rows match, preferring, when several do, the
assignment whose result column names are closest to the truth names; if none does, the match fails with a reason
naming those columns. A successful match SHALL record the column mapping it used, and the verdict SHALL carry the
mappings of its correctness and single-query matches. Extra result columns SHALL be ignored unless `columns_exact`. The
row counts MUST be equal, except that when the task sets `extra_zero_rows`, extra result rows whose key the truth does
not hold and whose values are all 0 or NULL SHALL be ignored.

#### Scenario: Order-insensitive match with tolerance
- **WHEN** a result has the truth rows in a different order and a value off by 1e-9
- **THEN** the tables match

#### Scenario: Ambiguous column fails
- **WHEN** truth column `name` matches both `customers.name` and `regions.name` in the result
- **THEN** the match fails with a reason naming `name` as ambiguous

#### Scenario: Columns matched by values
- **WHEN** a result names its columns `orders.customers.regions.name` and `orders.rev` for truth columns `region` and `revenue`, with matching rows
- **THEN** the tables match and the recorded mapping is `region` → `orders.customers.regions.name`, `revenue` → `orders.rev`

#### Scenario: Truncated result fails
- **WHEN** a result holds 20 of the truth's 25 rows
- **THEN** the tables do not match and the reason gives both row counts

#### Scenario: Ordered task
- **WHEN** a task sets `ordered` and the result has the right rows in the wrong order
- **THEN** the tables do not match

#### Scenario: NULL as zero
- **WHEN** the truth has NULL revenue for a month and the result has 0
- **THEN** the tables match if the task sets `null_as_zero`, and do not match otherwise

#### Scenario: List cells compare as sets
- **WHEN** a truth cell is `['eu', 'vip']` and the result cell is `['vip', 'eu', 'vip']`, `['vip', 'eu', NULL]`, `'["vip","eu"]'` or `'vip, eu'`
- **THEN** the cells are equal; and a result cell `['vip']` or NULL is not equal

#### Scenario: Numeric list elements within tolerance
- **WHEN** a truth cell is `[1.5, 2.0]` and the result cell is `[2.0000000001, 1.5]`, or `[1.5, 2.1]`
- **THEN** the first is equal and the second is not

#### Scenario: Text outside list columns stays text
- **WHEN** a truth column holds the text `'vip, eu'` and the result holds `['vip', 'eu']`
- **THEN** the cells are not equal

#### Scenario: Extra zero row for an empty group
- **WHEN** a task sets `extra_zero_rows`, the truth has rows for East and North, and the result has those rows plus `Arctic, 0`
- **THEN** the tables match; they do not match if the extra row is `Arctic, 2` or `North, 0`, or if the task does not set `extra_zero_rows`

### Requirement: Correctness criterion
For a `match` task, `correct` SHALL be true iff the submitted table matches the truth. For an error or warning task in
a SLayer or Motley profile, `correct` SHALL be true iff the submitted message contains at least one `message_any`
phrase (case-insensitive) and either the trace contains a call that produced one of the expected error or warning kinds
(exception class for errors, warning `kind` for warnings) or, for an error task, the submission has no rows. For a
warning task whose answer must match, `correct` SHALL additionally require that the submitted table matches the truth,
and the reasons SHALL state each of the three conditions. The exception class of an error result SHALL be read from
either the `Error executing tool <tool>: <Class>: ...` form or a result that starts with `<Class>: ...` where the class
name ends in `Error` or `Exception`. In `sql+python`, `correct` SHALL be true iff the message contains at least one
`message_any` phrase and, for an error task, the submission has no rows, and, for a warning task whose answer must
match, the submitted table matches the truth.

For a lookup, `correct` SHALL be true iff the submission is exactly one row with exactly one cell whose text, after
trimming whitespace and removing surrounding quotes or backticks, equals the lookup's `reference` or one of its
`accept` entries, ignoring case. The reason SHALL state the name given and the name expected, or that the submission is
not a single cell.

#### Scenario: Right answer
- **WHEN** the submission equals the truth table
- **THEN** `correct` is true

#### Scenario: Refusal surfaced
- **WHEN** a warning task's submission message mentions a `message_any` phrase and the trace has the warning
- **THEN** `correct` is true

#### Scenario: Refusal without the error
- **WHEN** in `slayer` an error task's submission has no rows and its message mentions a `message_any` phrase, and no call produced the error
- **THEN** `correct` is true, and it is false if the submission has rows

#### Scenario: Raw-SQL refusal
- **WHEN** in `sql+python` an error task's submission has no rows and its message mentions a `message_any` phrase
- **THEN** `correct` is true, and it is false if the submission has rows

#### Scenario: Raw-SQL warning answer
- **WHEN** in `sql+python` a warning task's submission has rows and its message mentions a `message_any` phrase
- **THEN** `correct` is true, and it is false if the message mentions none

#### Scenario: Bare error class
- **WHEN** in `motley` an error task expects `TimeDimensionColumnError`, a call failed with `TimeDimensionColumnError: A time dimension must reference ...`, and the message mentions a `message_any` phrase
- **THEN** `correct` is true

#### Scenario: Labelled text is not an error class
- **WHEN** a failed call's result starts with `Invalid arguments: ...` or `SQL: ...`
- **THEN** no exception class is read from it

#### Scenario: Answer with a warning
- **WHEN** in `slayer` a warning task whose answer must match gets a submission whose table matches, whose message mentions a `message_any` phrase, and whose trace has the warning
- **THEN** `correct` is true; it is false if the table does not match, if the message mentions no phrase, or if no call returned the warning

#### Scenario: Answer with a warning in raw SQL
- **WHEN** in `sql+python` the same task gets a matching table and a message mentioning a phrase
- **THEN** `correct` is true, and it is false if the table does not match

#### Scenario: Lookup answered
- **WHEN** a lookup with reference `accounts.balance` and `accept: [customers.accounts.balance]` gets a one-cell submission `accounts.balance`, `` `Accounts.Balance` ``, `" accounts.balance "` or `customers.accounts.balance`
- **THEN** `correct` is true

#### Scenario: Lookup answered wrongly
- **WHEN** the same lookup gets the cell `accounts.limit`, `orders.accounts.balance`, `balance`, a submission of two rows, or a row of two cells
- **THEN** `correct` is false with a reason naming what was given

### Requirement: Single-query criterion
For a `match` task, `single_query` SHALL be true iff some successful call to SLayer's or Motley's `query` tool or to
the `sql` tool returns a result that itself matches the truth, so that the answer needed no combination of queries and
no post-processing. Which DSL features or SQL constructs that call uses is not checked: a task forces its intended
feature through its wording. The one exception is a task with `requires_args`: in a SLayer or Motley profile, a call
counts only if it also passed, as top-level arguments of the `query` tool, a value for every named argument that is
neither null nor an empty text, list or object; when a matching call lacks one, the reason SHALL name it. In
`sql+python`, `requires_args` SHALL be ignored. For an error or warning task, `single_query` SHALL be true iff some
call in the trace returned one of the expected kinds in a SLayer or Motley profile, or SHALL equal `correct` when no
call did and the task expects an error, and SHALL equal `correct` in `sql+python`. For a warning task whose answer must
match, `single_query` SHALL be true iff one call's result both matches the truth and carries one of the expected
warning kinds in a SLayer or Motley profile, and iff some `sql` call's result matches the truth in `sql+python`. For a
lookup, `single_query` SHALL equal `correct`. Results SHALL be parsed from markdown, a bare JSON array, a JSON object
with `data` and `warnings`, a JSON object with `columns` (names) and `rows` (lists), or a JSON object with `columns`
(objects with a unique `name`) and `rows` (records keyed by exactly those names); a truncation flag or a truncation
footer SHALL become a `truncated` warning. A JSON object matching none of these shapes SHALL not be parsed as a table.

#### Scenario: One query returns the answer
- **WHEN** a Q1 trace has a query whose result matches the truth
- **THEN** `single_query` is true, whatever functions the query uses

#### Scenario: One SQL statement returns the answer
- **WHEN** a `sql+python` trace has a `sql` call whose result matches the truth
- **THEN** `single_query` is true

#### Scenario: One Motley query returns the answer
- **WHEN** a `motley` trace has a `query` call whose JSON result, with column objects and records keyed `<model>.<column>`, matches the truth
- **THEN** `single_query` is true

#### Scenario: Answer combined from two queries
- **WHEN** the agent pulls per-city totals and per-region totals in two queries and submits the correctly combined table
- **THEN** `correct` is true and `single_query` is false

#### Scenario: Result parsing in both formats
- **WHEN** calls return markdown, a bare JSON array, a JSON object with `data` and `warnings`, a JSON object with `columns` and `rows`, Motley's JSON, or Motley's markdown with a SQL block, a footer and a trailing note
- **THEN** each is parsed into the same columns and rows for comparison

#### Scenario: Truncated Motley result
- **WHEN** a Motley result is marked truncated, in JSON or by its markdown footer
- **THEN** the parsed result carries a `truncated` warning

#### Scenario: Malformed Motley result
- **WHEN** a Motley JSON result has a column object without a name, two columns with one name, or a record missing a column's key
- **THEN** it is not parsed as a table

#### Scenario: Required argument passed
- **WHEN** a task with `requires_args: [variables]` has, in `slayer`, a matching `query` call that passed `variables: {tier: gold}`
- **THEN** `single_query` is true

#### Scenario: Required argument missing
- **WHEN** the only matching `query` call of that task passed no `variables`, or `variables: {}`, while another, non-matching call passed them
- **THEN** `single_query` is false with a reason naming `variables`, and `correct` is true when the submitted table matches

#### Scenario: Required argument ignored in raw SQL
- **WHEN** a task with `requires_args: [limit]` and no `uses_saved` has, in `sql+python`, a `sql` call whose result matches the truth
- **THEN** `single_query` is true

#### Scenario: Warning on another call
- **WHEN** a warning task whose answer must match has one `query` call that matches the truth without a warning and another that carries the warning without matching
- **THEN** `single_query` is false, and it is true when one call does both

#### Scenario: Lookup has no query criterion
- **WHEN** a lookup is answered rightly after no `query` call at all
- **THEN** `single_query` is true, and it is false when the lookup is answered wrongly

### Requirement: Trace flags
The verdict SHALL carry informational booleans that do not affect `passed`: `used_python` (any call to the Python
tool), `raw_sql` (any `sql` call, or any argument of a SLayer or Motley tool that carries SQL over the source tables: a
dataset `source` that is a query rather than a table name, a field's `expression` or `filter`, an aggregation's
`expression`, dataset filters (`add_filters`), or such SQL inside an inline population or extension of a `query`
stage; the pre-2.0 spellings of each — a model's or column's `sql`, a column `filter`, an aggregation `formula`, model
filters, SQL inside an inline `source_model` — SHALL count too), `slayer_sql` (any SLayer `query` call with a non-empty
top-level `sql` statement, which does not by itself make `raw_sql` true), `written_join` (any SLayer or Motley `query`
call that writes a join itself: the word `JOIN`, in any case, in its top-level `sql` statement, or a non-empty `joins`
list in the population of any stage of its query object, also when the query object was passed as JSON text),
`edited_models` (any `create_dataset` or `edit_dataset` call, or the pre-2.0 `create_model` or `edit_model`),
`query_errors` and `several_queries` (more than one `query` or `sql` call). `query_errors` SHALL be true iff a data
tool call returned an error, where the data tools are every SLayer tool in the SLayer profiles, the `sql` tool in
`sql+python`, and Motley's `query`, `inspect`, `search`, `create_model`, `edit_model`, `delete`, `save_memory` and
`switch_branch` in the Motley profiles. A verdict written before `slayer_sql` or `written_join` existed SHALL read them
as false.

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

#### Scenario: Written join in a statement
- **WHEN** a trace's `query` call has the statement `select c.name from customers c join returns r on r.customer_id = c.id`, and another trace's only statement is `select customers.regions.name from orders` with a column named `joined_at`
- **THEN** `written_join` is true for the first and false for the second

#### Scenario: Written join in a query object
- **WHEN** a `query` call's population is `{dataset: customers, alias: c, joins: [{type: inner, dataset: returns, alias: r, on: ...}]}`, as an object or as JSON text, in its only stage or in the second of two
- **THEN** `written_join` is true

#### Scenario: Old verdict loads without the flag
- **WHEN** a verdict written without `written_join` is read
- **THEN** it loads with `written_join` false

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
