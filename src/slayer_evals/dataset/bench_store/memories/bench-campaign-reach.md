---
description: '"Campaign reach" counts the members who joined within 14 days of the campaign start'
entities:
- bench.campaign_members
- bench.campaign_members.joined_date
- bench.campaigns.start_date
---
Campaign reach is the number of distinct customers who joined a campaign within 14 days of its start date (campaign_members.joined_date no later than campaigns.start_date plus 14 days). Members who joined later are late joiners and are left out of reach.
