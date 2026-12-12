# PRD: Home energy agent

**Owner:** Harris · **Status:** MVP (live prices, dry-run scheduling)

## Problem

Dynamic tariffs reward flexibility, but only if someone acts on prices that change every half-hour and are published the afternoon before. Most households on Agile either check the app manually, use rigid timers, or don't bother. The value leaks away.

## Users

- **Primary:** a household on Octopus Agile with a few shiftable loads (dishwasher, washing machine, EV).
- **Later:** small businesses with flexible loads (pumps, chillers, chargers): the same problem at a scale where it matters more.

## Goals

1. One sentence ("before 7am") turns into a concrete, costed plan.
2. Every plan explains itself: when, how much, the saving, and why.
3. Nothing is switched without the person agreeing to that plan.
4. It works offline for demos and tests.

## Non-goals

- Forecasting prices beyond what's published.
- Controlling heating or heat pumps (comfort constraints need a different model).
- Supplier switching advice.

## Success measures

| Measure | Target |
|---|---|
| Average cost per kWh of shifted loads vs. household average | ≥ 40% lower |
| Plans the person accepts without editing | ≥ 80% |
| Loads that miss their deadline | 0 |
| Monthly saving shown in `get_schedule` history | Visible and accurate to ±5% |

## Risks

| Risk | Mitigation |
|---|---|
| Appliance doesn't resume after its plug turns on | Document per appliance; test before trusting; some need a "delay start" instead |
| Product code changes when Octopus launches a new Agile version | Auto-discovery from the product catalogue, with a pin option |
| Prices not yet published | Planner refuses and says when they're expected |
| Smart plug cloud outages | Prefer local-API plugs (Shelly) for the real backend |

## Milestones

1. ✅ Live Agile prices, block and energy planning, explanations, dry-run scheduling, tests
2. ⏳ Shelly local-API plug backend
3. ⏳ Monthly savings report from actual schedules
4. ⏳ Carbon intensity as an optional second objective
5. ⏳ Run at home for a month and log the results
