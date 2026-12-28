## bench-active-customers

An active customer in a period (a year, a quarter, a month) is a customer with at least three rows in `orders` whose
`order_date` falls in that period (`orders.customer_id = customers.id`). A customer with one or two orders in the
period is not active. Orders of every `status` count, and each customer counts once.

## bench-campaign-reach

Campaign reach is the number of distinct `campaign_members.customer_id` of a campaign whose `joined_date` is no later
than `campaigns.start_date` plus 14 days (`campaign_members.campaign_id = campaigns.id`). Later joiners are left out.

## bench-premium-accounts

A premium account is a row of `accounts` with `credit_limit >= 5000`, whatever its `kind`. Every other account is a
standard account.

## bench-shipped-tonnage

Shipped tonnage is reported in metric tonnes. `shipments.weight_kg` is in kilograms, so shipped tonnage is
`SUM(weight_kg) / 1000.0`. Never report it in kilograms.

## bench-shipping-spend

Shipping spend is `SUM(shipments.cost)` over the shipments of every carrier except the one named 'Own Fleet'
(`shipments.carrier_id = carriers.id`, `carriers.name <> 'Own Fleet'`). Own Fleet shipments are internal transfers
and are left out.
