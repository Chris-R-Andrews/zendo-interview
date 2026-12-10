# Root cause identifier — write-up

## Summary

A **Root cause analysis** screen that takes a device from "nearly full" to an
explanation an operator can act on: when the load rose, which racks are outside
their normal range, which tenants they belong to, and where they are in the
power path and on the floor. For example:

> Load increased 82.9 kW (61% → 89% of capacity) in 2 steps: +43.6 kW from
> 18:48 UTC (Helix AI, Hall E row AA) and +38.9 kW from 19:48 UTC (Meridian
> Bank, Hall E row AB). 11 racks above their normal range account for
> +89.0 kW: Helix AI and Meridian Bank, Hall E row AA and Hall E row AB. The
> other 12 racks changed by −6.2 kW.

## How a user finds a root cause

1. **Start from the alert.** The **Root cause analysis** tab lists every PDU,
   UPS and the MSB above 80% now, with those above 80% earlier in the last
   24 h folded beneath. Any PDU, UPS or MSB on the floor plan or power path
   also has a **Root cause analysis →** link in its details panel.
2. **Read the findings.** Four labelled facts answer the question: **when**
   the load rose (in up to three steps, each with its tenant and place), **how
   much**, the **contributing racks** (how many are above their normal range)
   and **whose and where**. The summary sentence beneath is ready to paste into a
   ticket. If no rack stands out, it says so. A device can also be full
   without having risen; then the facts say what its load is made of.
3. **Narrow it down (left).** The racks table, then the load change by tenant
   and by PDU, UPS or row.
4. **See where it is (right).** A floor map zoomed to the flagged racks.
   Hovering a rack in the table picks it out on the map, and clicking a rack
   on the map picks out its row.
5. **Check when (right).** The load chart marks the baseline hour, the current
   10 minutes and each step. The lookback is 3, 6, 12 or 24 h.

The device, time and lookback are in the URL, so an analysis can be shared.
Times are UTC.

**Example incidents:** with the simulator running, `make scenarios` creates
four repeatable incidents:

| Scenario | Set-up | What the analysis finds |
|---|---|---|
| A | One tenant on a shared PDU | B-PDU-03 → Nimbus Systems, row AU, at the minute it started |
| B | A 60-minute ramp across Hall C | One rise, 71 racks flagged under 4 PDUs |
| C | Two increases under D-UPS-2 | Two steps: D-PDU-07, then D-PDU-08 |
| D | Hall E, untouched (control) | No significant increase |

## What I built

**Backend** (following the existing routers → services → repositories layers):

- `api/services/root_cause.py`: the analysis, as pure functions with no
  database access.
  1. **When.** Find the minute that best splits the device's load into a
     lower "before" and a higher "after", work back to where that rise began,
     then search either side for more, up to three steps. A step must be at
     least 3% of capacity. A rise is found 2 minutes after it starts.
  2. **Which racks.** Each rack's change is its load now minus its load in
     the hour before the first step. The racks' changes add up exactly to the
     device's change.
  3. **Which are abnormal.** A rack is flagged when it is above its own normal
     range (learned from the previous 24 h) and has risen, both by more than 5%
     of its rating.
  4. **Whose and where.** Racks are grouped by tenant and by the next device
     down (UPS, PDU or row). With several steps, each step is split the same
     way, so each step is traced to its own tenant and place.
- `api/services/root_cause_findings.py`: the summary and the four findings,
  built by the same functions, so they always agree.
- Endpoints: `GET /api/devices/{id}/root-cause` (the analysis) and
  `GET /api/datacenters/{id}/alerts` (devices above 80%).
- `GET /api/datacenters/{id}/live-loads`, for live warnings on the floor plan.
- Two performance changes: rack readings load straight into numpy arrays
  through a raw database cursor (MSB analysis 2.75 s → 1.3 s on this
  machine; ties that query to SQLite), and SQLite runs in WAL mode so the
  simulator's writes don't block the API.
- `jobs/scenarios.py` (`make scenarios`): the example incidents, sized from
  live load so they work at any time of day.

**Frontend:** the analysis screen, the compact floor map (the existing
floor plan component in a smaller form), live warnings on the floor plan, and
the link from the details panel.

**Tests:** Python tests went from 71 to 127. They cover the analysis on
synthetic data, a spike from the simulator's own load model (checked at every
hour of the day), gaps in the readings, the API on a seeded database, and
the new queries. The
frontend has 11 new Vitest tests for its logic. `make test` runs both.

## Running it

The README's steps work unchanged. Added:
- `make scenarios` (with the simulator running) creates the example
  incidents.
- `make test` also runs the frontend tests. Vitest is the one new (dev)
  dependency. No schema changes.

## Decisions and trade-offs

- **Infer the cause from the readings.** Nothing records changes (no
  deployments or work orders), so "which change" means when the load moved
  and on which racks. It shows where the extra load is, not the operational
  event behind it (a new workload, a batch job, a faulty meter), so the screen
  says "contributing racks", not "cause". When no rack stands out, it says
  the readings don't single out a source, rather than guessing. I chose a
  statistical method I can explain line by line, because an operator has to
  trust it.
- **Judge each rack against its own normal range.** The most important
  choice. The simulator adds daily cycles and hourly batch jobs, so ranking
  racks by how much they rose flags noise. Comparing each rack with its own
  history finds the racks that really changed, and "no rack is outside its
  normal range" is a useful answer in itself.
- **The normal range is learned from before the baseline hour.** Otherwise a
  smaller rise already under way when a bigger one lands counts as normal,
  and its racks are missed.
- **Rise detection has several rules, each fixing a real failure.** Working
  back to a ramp's start (twice, as one pass splits a long ramp in two),
  stepping forward on a sharp step (or it is placed 5 minutes early),
  treating a sudden jump differently from a ramp (or a spike during the
  morning climb is joined to the climb and dated hours early), and joining
  steps with no plateau between them. I tried removing each one; each removal
  breaks a test or a scored incident.
- **Missing readings are not zero.** A gap is filled with the rack's last
  reading, so a rack that pauses and resumes doesn't look like a rise (it
  did before a review caught it). The summary says when racks have stopped
  reporting or readings are missing, so a quiet rack isn't mistaken for an
  idle one.
- **The thresholds are heuristics tuned on simulated data**: a step is at
  least 3% of the device's capacity; the baseline is the hour before it; up
  to 3 steps; a rack's normal range is the 99th percentile of its 10-minute
  average; it is abnormal at 5% of its rating above that. They are constants
  at the top of `root_cause.py` and would need checking on real telemetry.
  Because the step size scales with capacity, a rise clear on a PDU can be
  too small to register on the MSB.
- **The answer first, then the evidence.** The findings sit at the top, who
  and why on the left, where and when on the right. Reusing the floor plan
  component as a compact map means the user never has to switch tabs to see
  where the racks are.
- **The summary reports kW, not percentages.** When other racks fall, the
  flagged racks can be "121% of the increase", which reads as an error.
- **Measured the slow queries, built only the cheap fixes.** A pre-computed
  per-minute table took the alerts query from 1.26 s to 0.17 s, but keeping it
  correct meant updating it on every write, including the simulator's rewrites
  of the past. At this size, about 1 s every 30 s is acceptable, so I reverted
  it.
- **How I checked it.** I built the example incidents first, then also tried
  spikes designed to break the analysis: the brief's own example, one that had
  ended, one just below the threshold, two tenants on one PDU, a three-hour
  ramp. A local scoring script (not part of the submission) compared the
  flagged racks with the racks each spike really hit. That found three
  problems, all now fixed and covered by tests: fresh spikes weren't found for
  10 minutes, slow ramps came out as several steps, and some wording was
  wrong.
- **Left alone:** `pyproject.toml` lists `httpx2`, which looked like a possible
  typosquat. I checked it before installing: it is genuine, published from
  `pydantic/httpx2`.

## What I'd do next

1. **Alert on racks over their own rating.** One rack at 112% of its rating
   is 2% of its PDU, so it never raises an alert.
2. **Compare tenants with their contracts.** `client_contracts` already holds
   each tenant's contracted power per hall: "Nimbus Systems is 40 kW over its
   contract in Hall B" is a strong "why".
3. **Record what changed.** Showing deployments or work orders on the chart
   would turn "a rise at 22:23" into "the rise followed ticket X".
4. **Analyse the MSB from its UPSs.** At the MSB the smallest step it can
   find is 360 kW, so a single-hall incident doesn't register there.
5. **Prepare for scale.** The pre-computed per-minute table, maintained at
   ingest; coarser buckets for long windows; a time-series store instead of
   SQLite.
6. **Component tests** for the screens, which I checked by hand in a browser.

## How I used AI tools

I used **Claude Code** (Claude Opus 5.5) throughout. It wrote most of the
code; I directed the work, made the product decisions, and reviewed each step
before it was committed.

- **How we worked:** plan, then one step at a time (queries, analysis,
  endpoints, screen, floor map), each ending with tests, a check against the
  example incidents, and a commit. Then reviews of the whole thing against the
  brief, each producing a list of fixes.
- **Decisions I made or overrode:** a separate screen rather than the details
  panel; professional wording rather than its conversational headings;
  measuring before optimising, then reverting the pre-computed table it had
  built; cutting work that went beyond the brief; readable code over clever
  code.
- **How the output was checked:** every analysis change against the example
  incidents and a scoring of the flagged racks; every UI change in a browser;
  every refactor by comparing hundreds of analyses before and after for
  identical output.
- **Mistakes that review caught:** a query that ignored its datacenter
  argument, tests that depended on the time of day they ran, a test whose
  assertions only ran under a condition, a spike dated hours early when it
  landed on the morning climb, and missing readings counted as zero load.

## Time spent

About **3 hours**: 1 hour on the initial implementation, and 2 hours on
refinement and testing.
