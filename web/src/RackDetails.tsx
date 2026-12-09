import { api } from './api'
import { fmtKw, fmtPct } from './format'
import { useFetch } from './useFetch'

export function RackDetails({ rackId, suiteName }: { rackId: number; suiteName: string }) {
  const rack = useFetch(`rack:${rackId}`, () => api.rack(rackId))

  if (rack.status === 'loading') return <p className="muted">Loading…</p>
  if (rack.status === 'error') return <p className="error">{rack.error.message}</p>
  const data = rack.data
  return (
    <dl>
      <dt>Company</dt>
      <dd>{data.client_name ?? 'Unassigned'}</dd>
      <dt>Location</dt>
      <dd>
        {suiteName}, row {data.row}, position {data.position}
      </dd>
      <dt>Tap-off</dt>
      <dd>{tapOff(data.rated_amps, data.phases, data.voltage)}</dd>
      <dt>Capacity</dt>
      <dd>{fmtKw(data.capacity_limit_kw)}</dd>
      <dt>Avg utilization</dt>
      <dd>
        {fmtPct(data.avg_utilization_pct_24h)}{' '}
        <span className="muted">({fmtKw(data.avg_load_kw_24h)}, 24h)</span>
      </dd>
    </dl>
  )
}

function tapOff(amps: number | null, phases: number | null, voltage: number | null) {
  if (amps === null) return '—'
  return [`${amps} A`, phases && `${phases}φ`, voltage && `${voltage} V`].filter(Boolean).join(' · ')
}
