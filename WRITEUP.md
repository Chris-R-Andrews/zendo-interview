# Root cause identifier — write-up

## Summary

A **Root cause analysis** screen that takes a device from "nearly full" to a
one-sentence explanation an operator can act on. The sentence says when the load
rose, which racks are outside their normal range, which tenants they belong to,
and where they are in the power path and on the floor. For example:

> Load increased 151.3 kW (44% → 94% of capacity) from 22:23 UTC. 7 racks above
> their normal range account for +149.6 kW: Nimbus Systems, Hall B row AU. The
> other 13 racks changed by +1.7 kW.

Around that sentence, the screen shows:
- the same answer as four labelled facts: when, how much, cause, whose and where
- the racks themselves, with a floor map beside them showing where they are
- breakdowns by tenant and by the next level of the power tree
- a chart with the change marked on it

The floor plan also shows live warnings: racks and cabinets above 80% of their
rating, or above capacity.

## How a user finds a root cause

The screen answers in order of the questions an operator asks: the answer at
the top, who and why on the left, where and when on the right.

1. **Start from the alert.** Open the **Root cause analysis** tab. On the left,
   **Devices above 80%** lists every PDU, UPS and the MSB above 80% now, hottest
   first, with those that were above 80% earlier in the last 24 h folded
   beneath. It refreshes every 30 s. You can also start from any PDU, UPS or MSB
   in the floor plan or power path: the details panel has a **Root cause
   analysis →** link.
2. **Read the findings.** Select a device. The analysis compares the last
   10 minutes with the hour before the load rose. Four labelled facts give the
   answer: **when** it rose (in up to three steps), **how much**, the **cause**
   (how many racks are outside their own normal range, and their share of the
   rise), and **whose** racks they are and **where** (tenant, and PDU, UPS or
   row). The full summary sentence sits beneath, ready to paste into a ticket.
   If nothing stands out, it says so: either a rise in which no rack is outside
   its normal range (ordinary variation spread across many racks), or no
   significant rise. A device can be full without having risen, so then the
   facts say what makes up its load now: each tenant's share, the largest PDU,
   UPS or row, and racks above 80% of their own rating. A link searches the
   last 24 h for an earlier rise.
3. **Narrow it down (left).** The racks table lists the largest of the flagged
   racks: baseline and current load, the change and its share of the rise, and
   load against the rack's own rating. **Show all** includes every rack. Below
   it, the **Contribution by tenant** and **by PDU** (or UPS, or row)
   breakdowns show where the change landed.
4. **See where it is (right).** A compact floor map, zoomed to the flagged
   racks, shows them in red, with the analysed device's busways lit and
   everything else dimmed. Hovering a rack in the table picks it out on the map;
   clicking a rack on the map picks out its row. This shows at a glance whether
   the rise is in one row or spread across a hall. **Open floor plan →** opens
   the full plan with the same highlight.
5. **Check when (right).** The chart shades the baseline hour and the current
   10 minutes, and marks each change point, the 80% line and capacity. Click any
   point to re-run the analysis at that moment, for example the peak of an
   incident that has already passed. **Return to live** goes back to the
   present. The lookback is 3, 6, 12 or 24 h.

The device, time and lookback live in the URL
(`#/analysis?device=…&at=…&lookback=…`), so an analysis can be shared or
reloaded. All times on this screen are UTC.

**Example incidents:** with the simulator running, `make scenarios` creates four
repeatable incidents to try it on:

| Scenario | Set-up | What the analysis finds |
|---|---|---|
| A | One tenant on a shared PDU | B-PDU-03 → Nimbus Systems, row AU, at the exact minute it started |
| B | A 60-minute ramp across Hall C | One rise across 78 racks and 4 tenants. The UPS's knock-on alerts on C-PDU-01 and C-PDU-05 share its onset. |
| C | Two overlapping increases under D-UPS-2 | Two steps, attributed to D-PDU-07 and D-PDU-08 |
| D | Hall E, untouched (control) | No significant increase |

## What I built

**Backend** (FastAPI, following the existing routers → services → repositories
layering):

- `api/services/root_cause.py` is the analysis. It is pure functions with no
  database access, so it can be unit-tested in isolation.
  1. **Change detection** on the device's per-minute total. It looks for the
     split that best separates a lower "before" from a higher "after" (a
     CUSUM-style score). It walks the split back to where a ramp started, then
     searches either side of it again (binary segmentation) to find up to three
     steps. A step must be at least 3% of the device's capacity. Each split must
     leave a full hour of baseline before it, and is found once 2 minutes of
     readings follow it, so a device that went red a minute ago is explained
     straight away. Steps with no plateau between them are joined, so a slow
     ramp reads as one rise.
  2. **Attribution.** Each rack's change is its mean over the current 10 minutes
     (or since the step, if that is more recent) minus its mean over the
     baseline hour. The racks' changes sum exactly to
     the device's change, so nothing is left unexplained.
  3. **Abnormal racks.** A rack is abnormal when its current load is above its
     own normal range by more than 5% of its rating, and it also rose by more
     than 5% of its rating. Its normal range tops out at the 99th percentile of
     its 10-minute means over the 24 h before the change. This separates a genuine change
     from the simulator's daily cycles and hourly batch jobs, which a "largest
     rise" ranking mistakes for causes.
  4. **Grouping and summary.** Racks are grouped by tenant and by the next level
     down: UPS for the MSB, PDU for a UPS, row for a PDU. When the load rose in
     more than one step, each step is also split by tenant and by that next
     level down, measured from just before it to just before the next, so the
     summary says which tenant and which PDU or row caused which step. Each group carries its
     share of the rise and its share of current load. The summary and the four
     findings shown above it are built from those groups, in one place
     (`root_cause_findings.py`): from the rise when there is one, otherwise
     from who holds the load now.
- `GET /api/devices/{id}/root-cause?at=&lookback_hours=` runs the analysis.
  `GET /api/datacenters/{id}/alerts` lists devices above 80% now or within the
  window.
- `GET /api/datacenters/{id}/live-loads` returns every device's load and
  percentage of capacity now, rack PDUs included. The floor plan uses it for its
  warnings.
- **Performance:** two small, contained changes.
  - The analysis loads rack readings straight into numpy arrays, instead of a
    Python object per reading (`PowerRepository.readings_by_device`). MSB
    analysis went from 2.75 s to 1.3 s with identical input.
  - SQLite runs in WAL mode, so the simulator's writes every minute don't block
    the API's reads.
  - PDU and UPS analyses take 0.05–0.14 s. Alerts take about 1.1 s; see
    "Decisions" for why I left that.
- `jobs/scenarios.py` and `make scenarios`: the repeatable incidents above. Each
  spike is sized from live load, so they work at any time of day.

**Frontend** (React, using the existing design tokens, so light and dark themes
both work):
- The Root cause analysis screen (`RootCauseScreen.tsx`, `AnalysisChart.tsx`).
- The floor plan's analysis highlight and live warnings (`FloorPlan.tsx`). The
  same component draws the compact map on the analysis screen.
- The details panel's link into the analysis.

**Tests:** the Python suite went from 71 to 122 tests, all passing:
- unit tests of the analysis on synthetic data
- one test using the simulator's own load model with a single-tenant spike
- API tests against a seeded database
- repository tests

The frontend had no tests; it now has 11 (Vitest) for its logic: which racks
to highlight and list, formatting and links. `make test` runs both.

## Running it

The README's steps work unchanged: `make install`, `make seed`,
`make simulate`, `make run-api`, `make web`. Added:

- `make scenarios` (with the simulator running) creates the four incidents. It
  can be rerun after restarting the simulator.
- No new dependencies and no schema changes.

## Decisions and trade-offs

- **Infer the cause from readings.** The database holds no record of changes:
  no deployments, tickets or work orders. The simulator's spikes exist only in
  its memory. So "which change" means *when* the load moved and *on which
  racks*, found from the data. I chose a statistical method I can explain line
  by line over anything learned, because an operator has to trust the result
  and I have to be able to walk through it.
- **A rack is judged against its own normal range.** This was the most
  important choice. The simulator adds daily cycles, and hourly batch jobs on
  about a fifth of racks, so ranking racks by their rise flags noise. Comparing
  each rack with its own history before the change finds the racks that
  genuinely changed. A rise with no abnormal racks is then reported as ordinary
  variation, which is a useful answer in its own right.
- **Thresholds are fixed constants** (3% of capacity, 99th percentile plus 5% of
  rating). I tuned them on the scenarios, each change driven by an observed
  failure:
  - onsets a few minutes off
  - two steps merged into one
  - a ramp split into three
  - a small second step missed at 5% (hence 3%)
  They are not validated on real telemetry (see Next steps).
- **Tried to simplify rise detection, and kept it.** On review, its stacked
  rules (walk back to a ramp's start twice, then nudge forward on sharp steps)
  looked like overfitting, so I tried removing them and scored every simulator
  spike at fixed times:
  - without the forward nudge, every sharp step is placed about 5 minutes
    early, and 9 tests fail
  - with one walk-back instead of two, a 60-minute ramp splits into two steps
  - walking back until the onset stops moving places a 3-hour ramp 15 minutes
    late instead of 8

  Each rule earns its place, and the existing tests catch removing any of them.
- **A sudden jump is treated differently from a gradual ramp.** Pinning the
  test clock showed that a spike landing on the morning climb was joined to
  that climb and dated 1–2 hours early. Now, if most of a rise happens within
  3 minutes, it is a jump: its start is measured against the load just before
  it, and it is never joined to an earlier ramp. The spike test now passes at
  every hour of the day, and the 15 simulator incidents score as before.
- **A rack's normal range is learned from before the baseline hour.** When
  two incidents overlap, the earlier one can be too small to be a step of its
  own and fall inside the later one's baseline hour. Learning the normal
  range up to the step counted that rise as normal, and its racks were
  missed. Learning it only from before the baseline hour flags 425 more racks
  across the saved analyses, 95% of them in a real incident, and finds every
  rack in the 15 test incidents (3 were missed before).
- **The summary reports kW, not percentages.** When other racks fall, the
  abnormal racks can be "121% of the increase", which reads as an error. kW for
  the abnormal racks plus kW for the rest always adds up and always reads
  plainly.
- **Its own screen, not a section of the details panel.** An investigation
  needs room for a chart, two breakdowns and a table, and a URL that can be
  shared.
- **The answer first, then the evidence.** A second review found the first
  layout put the racks (the actual answer) below the fold at 1440×900, behind a
  paragraph, four key figures that repeated it, and the chart. I sketched three
  layouts and combined two: labelled facts at the top, who and why on the
  left, where and when on the right. The floor map reuses the floor plan
  component instead of a new drawing, so the analysis no longer needs a trip to
  another tab to see where the racks are. The facts at the top come from the
  API, built by the same code as the summary, so the two can't disagree.
- **Operational language.** Labels use the terms an operations team uses:
  root cause analysis, change point, baseline, normal range, above capacity.
  Nothing conversational.
- **24 h of history, any lookback.** Every rack's normal range uses 24 h of
  data. Rises are searched for only in the lookback (default 6 h), so a rise
  from yesterday doesn't hide today's.
- **Scenarios before code.** I built the incidents first, so every stage was
  checked against a known answer, in the database and in the browser, before
  being trusted.
- **Then tested against incidents I didn't design.** Thresholds tuned on my
  own scenarios could simply fit them. So I scored the analysis against the
  racks each spike really landed on, for the brief's own
  `make spike DEVICE=A-UPS-1 MINUTES=30` and for spikes chosen to break it:
  - one that has ended
  - one just above and one just below the threshold
  - one on a single rack
  - two tenants on one PDU
  - a three-hour ramp

  Three problems came out of it, all fixed and covered by tests:
  - **Fresh spikes.** In the first minutes of the brief's example, the alert
    list showed 95% while the analysis said "no significant increase", then
    placed the rise 8 minutes early. A step had to be 10 minutes old before it
    could be found.
  - **Slow ramps.** A three-hour ramp was reported as three steps.
  - **Wording.** "1 rack above their normal range", and two tenants not named.

  After the fixes every case finds every spiked rack with no false positives,
  and a fresh spike is explained at the exact minute within 45 seconds.

  The one gap left was a device that is full but did not rise in the lookback:
  a spike 10 hours old left E-PDU-01 at 94% with only "no significant
  increase". It now reports the load's make-up (Cirrus Cloud 46%, row AY, two
  racks above 80% of their rating, which are the spiked racks), and the 24 h
  link finds the rise at 10:44.
- **Measured the slow queries, built only the cheap fixes.** I profiled every
  endpoint. Alerts (1.26 s) and the MSB chart (0.31 s) spend their time in
  SQLite summing 1.44 M readings. I designed and benchmarked a per-PDU,
  per-minute roll-up table, which took alerts to 0.17 s and the chart to
  0.04 s. Then I reverted it.
  - Keeping it correct meant updating it on every write, including the
    simulator's rewrites of past readings. SQLite triggers made the simulator's
    startup backfill 4× slower. Updating it in the provided ingestion code
    worked, but added a second copy of the data that any other writer could
    silently leave stale.
  - At this size, alerts at about 1 s, refreshed every 30 s, are acceptable.
    The roll-up is the right design at scale (next steps), but not worth that
    complexity in this slice.
- **Live floor warnings are a cheap extension.** I measured first: live load
  for all 1,061 devices takes about 40 ms. The warnings are hidden while an
  analysis is highlighted, so its red racks can't be confused with "above
  capacity".
- **Left alone:** `pyproject.toml`. It lists `httpx2` rather than `httpx`, which
  looked like a possible typosquat, so I checked it before installing. It is
  genuine: published from `pydantic/httpx2` with attested provenance, and the
  dependency Starlette's test client now prefers.

## What I'd do next

1. **Alert on racks over their own rating.** A single rack at 112% of its
   rating is invisible at its PDU (2% of 300 kW) and not in the alert list,
   although the floor plan shows it red.
2. **Compare tenants with their contracts.** `client_contracts` holds each
   tenant's contracted power per hall. "Nimbus Systems is 40 kW over its
   contracted 200 kW in Hall B" is a strong, actionable "why", and the data is
   already there.
3. **Record what changed, not just when.** Bringing in change records
   (deployments, moves, work orders) and showing them on the chart would turn
   "a rise at 22:23" into "the rise at 22:23 followed ticket X".
4. **Analyse the MSB from its UPSs.** At the MSB the smallest detectable step
   (3% of capacity) is 360 kW, so a single-hall incident never registers there,
   and the analysis takes 1.3 s. Better: find the step in the MSB's total,
   attribute it to UPSs, then analyse only the UPS that rose.
5. **Validate the thresholds on real telemetry.** They may need to be set per
   site. Pin down ramp onsets more precisely too: a ramp is reported a few
   minutes after it starts. Fitting a piecewise-linear model would locate the
   knee.
6. **Prepare for scale.** At much larger sites or longer windows: the per-PDU
   roll-up I benchmarked (alerts 1.26 s → 0.17 s), maintained at ingest; coarser
   intervals for long windows; the before/after averages computed in SQL, and a
   time-series store (for example TimescaleDB continuous aggregates) in place
   of SQLite.
7. **Component tests.** The frontend tests cover its logic (which racks to
   show, formatting, links); the screens themselves I checked by hand in the
   browser. Rendering tests would need a DOM test library.
8. **Small polish:** the existing busway colour is close to the warning amber,
   and times are UTC only.

## How I used AI tools

I used **Claude Code** (desktop app, Claude Opus 5.5) throughout. It wrote most
of the code; I directed the work, made the product decisions, and reviewed and
checked each step before it was committed.

- **How we worked.** Audit, plan, then one step at a time: repository queries,
  analysis, endpoints, screen, floor plan, warnings, performance. Each step
  ended with tests, a check against the live scenarios, and a commit. The AI
  kept a running log of what was asked, what it did, what I decided and how it
  was checked. This write-up is drawn from that log.
- **Decisions I made or overrode:**
  - a separate screen, where the AI had suggested the details panel
  - professional language: I rejected its proposed heading "Why is it this
    full?"
  - floor-plan highlighting kept as a stretch goal, then built
  - live warnings for racks as well as cabinets
  - measure before optimising; then, on reviewing the whole submission against
    "a focused slice beats a sprawling one", revert the roll-up the AI had
    built and keep only the two small fixes
  - leave `pyproject.toml` alone but verify `httpx2` first
  - progress measured rather than trusting the AI's time estimates, which ran
    high
- **How the output was checked, not just accepted:**
  - Every analysis change was driven by running it against the live scenarios.
    The first version had onsets a few minutes off, merged two steps and split
    a ramp; all were found this way, not by the unit tests.
  - When I reviewed the work against the brief, I asked the AI to test against
    incidents we hadn't designed, starting with the brief's own example, scored
    against the racks each spike really landed on. That found the fresh-spike
    and slow-ramp problems above.
  - Every UI change was checked in a browser. That caught:
    - sideways scrolling
    - a chart squeezed into 24 h
    - "−0%" shares
    - "Current load" shown for a past time
    - a details sheet covering the floor plan
  - Every optimisation was measured on a copy of the live database and checked
    for identical results.
- **Mistakes it made that review caught:**
  - a repository method named "for datacenter" that ignored the datacenter
  - a garbled timezone line
  - a test whose assertions only ran under a condition
  - a test fixture that inserted a timestamp in the wrong format
  - running `npx` before dependencies were installed, which fetched tools
    outside the lockfile; the lockfile change it caused was reverted
- **Understanding it.** I can walk through and extend every part: the analysis
  is a set of small pure functions with named constants, and the "Decisions"
  above are the reasons behind them.

## Time spent

About **[X] hours**. <!-- TODO before submitting: fill in. The commits run from 21:37 (baseline) to 23:04, plus the audit and planning before the baseline, plus this write-up. -->
