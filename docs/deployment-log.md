# Deployment log

| Date | What I tried | What happened | What I changed |
|---|---|---|---|
| 2026-12 | Built the planner and MCP tools against a sample day | 13 tests pass; overnight dishwasher plan saves ~£0.74 vs running at 6pm on the sample day | Added an offline `--sample` mode so the demo works without network access |
| 2026-12 | Checked the price client against Octopus's live API responses | Current import product is AGILE-24-10-01; response fields match the parser. Development sandbox couldn't call the API directly | First live run at home is the next entry |
