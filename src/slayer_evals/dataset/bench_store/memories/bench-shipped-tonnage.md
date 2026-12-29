---
description: '"Shipped tonnage" is in metric tonnes: shipments.weight_kg divided by 1000'
entities:
- bench.shipments
- bench.shipments.weight_kg
---
Shipped tonnage is always reported in metric tonnes. shipments.weight_kg holds kilograms, so shipped tonnage is the sum of weight_kg divided by 1000. Never report it in kilograms.
