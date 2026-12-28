## MODIFIED Requirements

### Requirement: Deterministic dataset build
The build SHALL generate a DuckDB database with tables `regions`, `customers`, `orders`, `returns`, `events` and a view
`orders_flat`, in the column layout of SLayer's comparison probe dataset, plus the benchmark's tables `products`,
`order_items`, `campaigns`, `campaign_members`, `cities`, `accounts`, `account_balances`, `carriers` and `shipments`,
at realistic size (on the order of 200 customers and 5,000 orders over 2023–2025). Each order's `order_items` lines
SHALL sum, in `line_amount`, to the order's `amount` to the cent. Beyond the probe columns, `customers` SHALL have the
list column `tags VARCHAR[]`, and `products` SHALL have the list column `ratings INTEGER[]` (ratings 1–5).
`account_balances` SHALL hold one balance per account and snapshot date, the snapshot dates being month ends, with
each account belonging to one customer. The database SHALL also have a second schema, `archive`, holding a table
`shipments` with the columns of the main schema's `shipments` and other rows. Building twice with the same seed MUST
yield identical table contents. Different seeds MUST yield different contents.

#### Scenario: Same seed, same tables
- **WHEN** the dataset is built twice with the default seed into two directories
- **THEN** every table's canonical content hash (rows sorted by all columns) is equal across the two builds, the tables of the `archive` schema included

#### Scenario: Different seed, different tables
- **WHEN** the dataset is built with two different seeds
- **THEN** the `orders` content hashes differ, and so do the `customers.tags` and `products.ratings` contents

#### Scenario: Schema matches the probe layout
- **WHEN** the dataset is built
- **THEN** the probe tables have exactly the probe dataset's columns and types plus the benchmark's added column `customers.tags VARCHAR[]`, every table's keys and foreign keys are declared, and `orders_flat` joins orders to customers and regions with left joins

#### Scenario: Items add up to orders
- **WHEN** the dataset is built
- **THEN** for every order, the sum of its items' `line_amount` equals its `amount` within 0.005

#### Scenario: One table name in two schemas
- **WHEN** the dataset is built
- **THEN** `main.shipments` and `archive.shipments` both exist with the same columns, and no row of one is a row of the other

### Requirement: Planted edge cases
The built dataset SHALL contain each of these edge cases, each verifiable by a query: a customer with no orders; a
customer with a NULL region; a city that appears in two regions, in `customers` and in `cities`; a region with no
customers; orders with a NULL `customer_id`; at least one calendar month inside the order date range with no orders; a
month with returns but no orders; a return with a NULL `customer_id`; events with sub-hour timestamps falling into
different quarter-hour buckets; an event on the last day of a month after midnight; two orders of one region with equal
amounts and more than one item each; a customer with orders in two or more campaigns; in each of `customers.tags` and
`products.ratings`, a list with a repeated element, a list holding a NULL element next to non-NULL ones, an empty list
and a NULL list; customers holding both tags `vip` and `eu`; a region where, by number of orders in 2025, the third and
fourth customers are tied; events whose date in UTC differs from their date in `America/Los_Angeles`; a city with at
least one day without orders in a month in which it has orders; an account that has snapshots but none on some quarter
end inside its snapshot range, and a quarter in which accounts have more than one snapshot; and, for every trap task,
a witness that makes the trap's naive query differ from the truth.

#### Scenario: Every planted case is present
- **WHEN** the dataset is built with the default seed
- **THEN** each edge-case invariant query returns the expected non-empty (or, for gaps, empty) result

#### Scenario: List edge cases present
- **WHEN** the dataset is built with the default seed
- **THEN** `customers.tags` and `products.ratings` each hold a list with a repeated element, a list with a NULL element next to non-NULL ones, an empty list and a NULL list, and at least one customer's tags contain both `vip` and `eu`

#### Scenario: Tie at the top-three cut
- **WHEN** customers are ranked by number of orders in 2025 within each region
- **THEN** in at least one region the customers in third and fourth place have the same number of orders

### Requirement: Store template
The build SHALL produce a SLayer store containing a DuckDB datasource named `bench` pointing at the built database,
with custom granularities `fiscal_year` (12 months starting April) and `quarter_hour` (15 minutes), and a second DuckDB
datasource named `archive` pointing at the `archive` schema of the same database file; a dataset per table and for
`orders_flat` in `bench`, and a dataset `shipments` in `archive`, so that the name `shipments` exists in both
datasources and no other dataset name does; relationships along the foreign keys and declared cardinalities
(`customers` to `cities` on both city and region); the list fields `customers.tags` and `products.ratings` declared as
lists with text and integer elements; `events.event_ts` declared as recorded in UTC; and the saved metrics,
query-backed datasets and saved queries the tasks rely on, among them the saved metrics `aov` and `period_share` (a
total as a share of the total of its period, whatever the other grouping) on `orders`, at least two further saved
metrics, and a saved query `tier_revenue` with a `{tier}` placeholder. The store SHALL hold five business-rule
memories: the three the memory tasks rely on and two that no task relies on, each linked to the entities it is about.
Every document SHALL be authored in SLayer 2.x spelling: building the store MUST fail when SLayer reports a deprecated
spelling in any of them. The store SHALL hold no help memories: SLayer serves its help topics itself.

#### Scenario: Store loads and answers
- **WHEN** a SLayer MCP server is started on a copy of the store template
- **THEN** `list_datasources` lists `bench` and `archive`, `datasets_summary` lists every dataset, and a `query` on `orders` returns rows

#### Scenario: Saved measure and saved query present
- **WHEN** the store template is built
- **THEN** dataset `orders` has the saved metrics `aov` and `period_share`, and the query-backed datasets `monthly_rev` and `tier_revenue` exist

#### Scenario: List columns usable
- **WHEN** a `query` on `customers` counts rows filtered by `contains(customers.tags, 'vip')`, and a `query` on `products` takes `avg(products.ratings.value)`
- **THEN** both return a row

#### Scenario: Deprecated spelling fails the build
- **WHEN** a committed dataset document uses a pre-2.0 key such as `sql_table` or `columns`
- **THEN** the store build fails naming the document

#### Scenario: No help memories
- **WHEN** the store template is built
- **THEN** it holds no help memory, and `inspect` of `help:intro` on a server over it returns the help topic

#### Scenario: Shared name needs its datasource
- **WHEN** a `query` counts the rows of `shipments` naming the `archive` datasource, and another naming `bench`
- **THEN** each returns the row count of its own schema's table, and existing dataset names such as `orders` still resolve without a datasource

#### Scenario: Time zone converts event timestamps
- **WHEN** a `query` buckets `events.event_ts` by hour with the time zone `America/Los_Angeles`
- **THEN** it returns Los Angeles hours and no `time_zone_undeclared` warning

#### Scenario: Saved query takes a variable
- **WHEN** `tier_revenue` is queried with `variables: {tier: gold}` and with `variables: {tier: silver}`
- **THEN** the two results differ and the first equals the revenue of gold customers

#### Scenario: Bench rules are searchable
- **WHEN** the SLayer `search` tool is called on the bench store with a memory task's rule term
- **THEN** the results include that rule's memory

## ADDED Requirements

### Requirement: Bench business rules text
The repository SHALL hold one plain-SQL text of the bench business rules: one section per bench memory, in the
memories' order, stating the same rule in table and column terms, without SLayer measures, aggregations or query
settings.

#### Scenario: One section per bench memory
- **WHEN** the bench rules text is checked against the bench memories
- **THEN** it has exactly one section per memory, titled with the memory's id, in the same order

#### Scenario: No SLayer vocabulary in the bench rules
- **WHEN** the bench rules text is checked
- **THEN** it names no SLayer saved metric, aggregation function spelling or query setting (for example `aov`, `period_share`, `partition_by`)
