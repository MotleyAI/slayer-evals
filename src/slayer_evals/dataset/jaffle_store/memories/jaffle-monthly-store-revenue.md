---
created_at: '2026-11-06T10:40:41.863318Z'
description: 'Example query: monthly pre-tax net sales by store'
entities:
- demo_database.orders
- demo_database.stores.name
- demo_database.orders.ordered_at
- demo_database.orders.net_sales
query:
  population: orders
  metrics:
  - orders.net_sales
  dimensions:
  - stores.name
  time_dimensions:
  - field: orders.ordered_at
    granularity: month
  whole_periods_only: true
version: 2
---
Monthly sales by store: net_sales (pre-tax, dollars) by stores.name over month(ordered_at). Use net_sales rather than total_revenue so stores with different tax rates compare fairly (see jaffle-revenue-definition). Drop the current incomplete month (see jaffle-data-coverage).