---
description: An "active customer" in a period is one with at least three orders in that period
entities:
- bench.orders
- bench.orders.customer_id
- bench.orders.order_date
- bench.customers
---
An active customer in a period (a year, a quarter, a month) is a customer with at least three orders dated in that period. A customer with only one or two orders in the period is an occasional customer and does not count as active. Count orders of every status, and count each customer once.
