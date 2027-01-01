# home-energy-agent

**Ask Claude to run the dishwasher "whenever's cheapest before 7am", and get a plan with the reasoning.**

UK dynamic tariffs like Octopus Agile change price every half-hour, sometimes going negative overnight or at sunny middays. Shifting a dishwasher, washing machine or EV charge into the cheap half-hours saves real money, but nobody wants to check prices every evening. This MCP server lets an agent do it: fetch the live prices, find the cheapest window before your deadline, explain the saving, and schedule the smart plug once you agree.

> **Status:** MVP. The planner and MCP tools are tested against a sample day. The live price client is built to Octopus's current API format (checked against real responses) but hasn't had a long live run yet. Scheduling is **dry-run**: it records what it would switch rather than switching a real plug. Smart plug backends are next. See [PRD](docs/PRD.md).

## Example

> **You:** Run the dishwasher whenever it's cheapest before 7am, and add 20 kWh to the car.
>
> **Agent:** Dishwasher 04:00–06:00: 2.4 kWh at an average 6.1p/kWh, about £0.15. Starting now would cost £0.89, so this saves £0.74.
> Car 03:00–06:00: 20 kWh at 6.4p/kWh, about £1.28 instead of £7.44 now. Prices tonight range from 4.7p to 39.6p, peaking at 18:00. Shall I schedule both?

*(Output from the bundled sample day, which is illustrative rather than real prices.)*

## Tools

| Tool | Does |
|---|---|
| `get_prices(hours)` | Upcoming half-hourly prices with the cheapest and dearest slots |
| `list_appliances` | What can be scheduled, from `config/home.yaml` |
| `plan_load(appliance, deadline, kwh?)` | Cheapest time before a deadline, with cost, saving and a plain-English explanation |
| `commit_plan(plan_id, replace?)` | Schedules an agreed plan on the appliance's plug (dry-run). Won't schedule an appliance twice unless told to replace its existing run |
| `get_schedule` / `cancel(appliance)` | See what's scheduled, or cancel an appliance's upcoming runs (finished runs stay on record) |

## How it plans

- **Block loads** (dishwasher, washing machine) must run in one go: it slides a window across the known prices and picks the cheapest unbroken stretch.
- **Energy loads** (EV, home battery) need *N* kWh by a deadline and can be split: it takes the cheapest half-hours and puts any partial half-hour on the dearest of them.
- It only uses prices that have been published. Agile's next-day prices usually appear around 4pm, so a plan made at lunchtime for tomorrow morning will say so rather than guess.
- The agent proposes; you agree; then it schedules. It never commits a plan on its own.

## Try it

```bash
git clone https://github.com/harris-product/home-energy-agent
cd home-energy-agent
pip install -e ".[dev]"
pytest                                       # 28 tests
energy-agent config/home.yaml --sample       # offline sample day
energy-agent config/home.yaml                # live Octopus Agile prices
```

Set your region letter in `config/home.yaml` (it's the last letter of your Agile tariff code; London is C). No Octopus account or API key is needed for prices.

## Repo map

| Path | What's there |
|---|---|
| `src/energy_agent/prices.py` | Octopus public API client and Agile product discovery |
| `src/energy_agent/planner.py` | Cheapest-window and cheapest-slots planning, explanations |
| `src/energy_agent/actuators.py` | Dry-run actuator (smart plug interface) |
| `src/energy_agent/server.py` | MCP tools |
| `config/home.yaml` | Region and appliances |
| `docs/` | PRD, decision log, deployment log |

## Licence

MIT
