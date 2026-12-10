import type { GroupChange, RootCauseAnalysis } from './api'
import { HOT_RACK_PCT, hasRise } from './analysisRacks'
import { fmtDeltaKw, fmtKw, fmtPct, fmtUtcTimestamp } from './format'

interface Fact {
  label: string
  value: string
  detail: string
  alert?: boolean
}

/** The key results in four boxes. After a rise: when, how much, which racks and
 * whose. Without a rise: what the current load is made of. */
export function Findings({ analysis, live }: { analysis: RootCauseAnalysis; live: boolean }) {
  const facts = hasRise(analysis) ? riseFacts(analysis) : loadFacts(analysis, live)
  return (
    <dl className="findings">
      {facts.map((fact) => (
        <div key={fact.label} className={fact.alert ? 'alert' : undefined}>
          <dt>{fact.label}</dt>
          <dd>{fact.value}</dd>
          <dd className="muted">{fact.detail}</dd>
        </div>
      ))}
    </dl>
  )
}

function riseFacts(analysis: RootCauseAnalysis): Fact[] {
  return [whenFact(analysis), riseFact(analysis), causeFact(analysis), whoseAndWhereFact(analysis)]
}

function whenFact(analysis: RootCauseAnalysis): Fact {
  const { steps } = analysis
  const firstOnset = fmtUtcTimestamp(steps[0].onset)
  if (steps.length === 1) {
    const baseline = `${fmtUtcTimestamp(analysis.baseline_start)}–${fmtUtcTimestamp(analysis.baseline_end)}`
    return { label: 'When', value: `${firstOnset} UTC`, detail: `Baseline ${baseline}` }
  }
  const eachStep = steps.map((step) => `${fmtDeltaKw(step.change_kw)} at ${fmtUtcTimestamp(step.onset)}`)
  return { label: 'When', value: `${steps.length} steps from ${firstOnset} UTC`, detail: eachStep.join(', ') }
}

function riseFact(analysis: RootCauseAnalysis): Fact {
  const percentages = `${analysis.baseline_pct.toFixed(0)}% → ${analysis.current_pct.toFixed(0)}% of capacity`
  return { label: 'Rise', value: fmtDeltaKw(analysis.change_kw), detail: percentages }
}

function causeFact(analysis: RootCauseAnalysis): Fact {
  const count = analysis.abnormal_rack_count
  if (count === 0) {
    return { label: 'Cause', value: 'No rack above normal range', detail: 'Routine variation across racks' }
  }
  return {
    label: 'Cause',
    value: `${count} ${count === 1 ? 'rack' : 'racks'} above normal range`,
    detail: `${fmtDeltaKw(analysis.abnormal_change_kw)}; other racks ${fmtDeltaKw(analysis.other_change_kw)}`,
    alert: true,
  }
}

function whoseAndWhereFact(analysis: RootCauseAnalysis): Fact {
  if (analysis.abnormal_rack_count === 0) {
    const [largest] = analysis.by_tenant
    return {
      label: 'Largest change',
      value: largest?.key ?? '—',
      detail: largest ? fmtDeltaKw(largest.change_kw) : '',
    }
  }
  const tenants = analysis.by_tenant.filter((group) => group.abnormal_rack_count > 0)
  const kind = analysis.downstream_kind
  if (!kind) {
    return { label: 'Tenant', value: namesOrCount(tenants, 'tenants'), detail: '' }
  }
  const places = analysis.by_downstream.filter((group) => group.abnormal_rack_count > 0)
  return { label: `Tenant and ${kind}`, value: namesOrCount(tenants, 'tenants'), detail: namesOrCount(places, `${kind}s`) }
}

function loadFacts(analysis: RootCauseAnalysis, live: boolean): Fact[] {
  const [largestTenant] = analysis.by_tenant
  return [
    { label: 'Rise', value: 'None significant', detail: `In the last ${analysis.lookback_hours} h` },
    {
      label: live ? 'Load now' : 'Load at analysis time',
      value: fmtKw(analysis.current_kw),
      detail: `${analysis.current_pct.toFixed(0)}% of capacity`,
    },
    {
      label: 'Largest tenant',
      value: largestTenant?.key ?? '—',
      detail: largestTenant ? `${fmtPct(largestTenant.load_share_pct)} of the load` : '',
    },
    largestPlaceAndHotRacksFact(analysis),
  ]
}

function largestPlaceAndHotRacksFact(analysis: RootCauseAnalysis): Fact {
  const hotRacks = analysis.racks.filter((rack) => rack.current_pct_of_capacity > HOT_RACK_PCT).length
  const hotRacksText = `${hotRacks} ${hotRacks === 1 ? 'rack' : 'racks'} above ${HOT_RACK_PCT}% of rating`
  const [largestPlace] = analysis.by_downstream
  if (!largestPlace) {
    return { label: `Racks above ${HOT_RACK_PCT}% of rating`, value: String(hotRacks), detail: '', alert: hotRacks > 0 }
  }
  return {
    label: `Largest ${analysis.downstream_kind}`,
    value: largestPlace.key,
    detail: `${fmtPct(largestPlace.load_share_pct)} of the load · ${hotRacksText}`,
    alert: hotRacks > 0,
  }
}

function namesOrCount(groups: GroupChange[], plural: string) {
  if (groups.length === 0) return '—'
  if (groups.length > 2) return `${groups.length} ${plural}`
  return groups.map((group) => group.key).join(' and ')
}
