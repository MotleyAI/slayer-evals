---
created_at: '2026-11-06T10:40:44.974086Z'
description: Unit COGS and gross margin per product come from supplies (bill of materials per sku)
entities:
- demo_database.supplies
- demo_database.supplies.sku
- demo_database.products.name
- demo_database.products.price
- demo_database.supplies.total_supply_cost
query:
  population: supplies
  metrics:
  - supplies.total_supply_cost
  dimensions:
  - supplies.sku
  - products.name
  - products.price
version: 2
---
supplies is the bill of materials: each row is one component consumed per unit of the product (sku). Unit COGS = sum of supplies.cost per sku (cents; total_supply_cost gives dollars). Gross margin per unit = products.price - unit COGS. For total COGS in a period, multiply each product's items.units_sold by its unit COGS. Current unit margins range from 89% (nutellaphone who dis?, $11.00 price, $1.21 COGS) to 65% (chai and mighty, $5.00 price, $1.75 COGS). chai and mighty is the #1 product by units in 2025 and the lowest-margin item on the menu.