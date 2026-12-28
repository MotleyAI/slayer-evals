---
description: '"Shipping spend" leaves out shipments carried by Own Fleet'
entities:
- bench.shipments
- bench.shipments.cost
- bench.shipments.carrier_id
- bench.carriers.name
---
Shipping spend is what we pay outside carriers: the sum of shipments.cost over the shipments of every carrier except the one named 'Own Fleet' (carriers.name = 'Own Fleet'). Own Fleet shipments are internal transfers whose cost is booked elsewhere, so they are left out of shipping spend.
