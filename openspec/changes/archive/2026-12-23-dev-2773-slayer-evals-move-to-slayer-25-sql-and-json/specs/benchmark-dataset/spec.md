## MODIFIED Requirements

### Requirement: Store template
The build SHALL produce a SLayer store containing a DuckDB datasource named `bench` pointing at the built database,
with custom granularities `fiscal_year` (12 months starting April) and `quarter_hour` (15 minutes); a dataset per table
and for `orders_flat`, with relationships along the foreign keys and declared cardinalities (`customers` to `cities` on
both city and region), and the list fields `customers.tags` and `products.ratings` declared as lists with text and
integer elements; and the saved metrics, query-backed datasets and saved queries the tasks rely on. Every document SHALL
be authored in SLayer 2.x spelling: building the store MUST fail when SLayer reports a deprecated spelling in any of
them. The store SHALL hold no help memories: SLayer serves its help topics itself.

#### Scenario: Store loads and answers
- **WHEN** a SLayer MCP server is started on a copy of the store template
- **THEN** `list_datasources` lists `bench`, `datasets_summary` lists every dataset, and a `query` on `orders` returns rows

#### Scenario: Saved measure and saved query present
- **WHEN** the store template is built
- **THEN** dataset `orders` has the saved metric `aov` and the query-backed dataset `monthly_rev` exists

#### Scenario: List columns usable
- **WHEN** a `query` on `customers` counts rows filtered by `contains(customers.tags, 'vip')`, and a `query` on `products` takes `avg(products.ratings.value)`
- **THEN** both return a row

#### Scenario: Deprecated spelling fails the build
- **WHEN** a committed dataset document uses a pre-2.0 key such as `sql_table` or `columns`
- **THEN** the store build fails naming the document

#### Scenario: No help memories
- **WHEN** the store template is built
- **THEN** it holds no help memory, and `inspect` of `help:intro` on a server over it returns the help topic

### Requirement: Jaffle store template
The build SHALL produce a SLayer store for the Jaffle dataset containing a DuckDB datasource named `demo_database`
pointing at the trial-relative Jaffle database file; the 7 models of `MotleyAI/my_model_repo` at commit `2221871`
(`customers`, `stores`, `products`, `orders`, `items`, `supplies`, `tweets`) as SLayer 2.x datasets, with their
relationships, saved metrics and descriptions, without sampled values; the 9 `jaffle-*` memories of that repository
(`jaffle-data-coverage`, `jaffle-money-in-cents`, `jaffle-monthly-store-revenue`, `jaffle-new-customers`,
`jaffle-product-margin`, `jaffle-revenue-definition`, `jaffle-sales-by-product`, `jaffle-same-store-growth`,
`jaffle-tweets-limits`) with their learning text and description verbatim and any saved query in SLayer 2.x spelling,
linked to their authored entities or, for a memory with a saved query, to the entities of that query. Building the
store MUST fail when SLayer reports a deprecated spelling in any of its documents. It SHALL hold no help memories and
no semantic-search index.

#### Scenario: Jaffle store loads and answers
- **WHEN** a SLayer MCP server is started on a copy of the Jaffle store template
- **THEN** `list_datasources` lists `demo_database`, `datasets_summary` lists the 7 datasets, and a `query` on `orders` returns rows

#### Scenario: Business rules are searchable
- **WHEN** the SLayer `search` tool is called on the Jaffle store with the words "revenue pre-tax"
- **THEN** the results include the memory `jaffle-revenue-definition`

#### Scenario: Memories carry their links
- **WHEN** the Jaffle store template is built
- **THEN** each of the 9 memories has its committed learning text and description and a non-empty set of linked entities, equal to its committed expected set
