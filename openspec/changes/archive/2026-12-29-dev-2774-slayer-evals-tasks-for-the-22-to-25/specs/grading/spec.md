## MODIFIED Requirements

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
