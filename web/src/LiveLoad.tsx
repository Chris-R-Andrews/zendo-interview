import { api } from './api'
import { fmtKw, fmtPct } from './format'
import { useFetch } from './useFetch'

const REFRESH_MS = 5_000 // raw samples land every 5 seconds

const clockTime = new Intl.DateTimeFormat(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' })

/** The device's load right now, from the raw 5-second samples. */
export function LiveLoad({ deviceId }: { deviceId: number }) {
  const live = useFetch(`live:${deviceId}`, () => api.live(deviceId), { refreshMs: REFRESH_MS })

  if (live.status === 'loading') return <p className="live muted">Loading live load…</p>
  if (live.status === 'error') return <p className="live error">{live.error.message}</p>
  const { load_kw, utilization_pct, as_of, reporting_devices } = live.data
  if (load_kw === null) return <p className="live muted">No live samples in the last minute.</p>
  return (
    <div className="live">
      <div>
        <span className="live-dot" aria-hidden />
        <strong>{fmtKw(load_kw)}</strong> now · {fmtPct(utilization_pct)} of capacity
      </div>
      <div className="muted">
        {/* The API's timestamps are naive UTC. */}
        As of {as_of && clockTime.format(new Date(`${as_of}Z`))} · {reporting_devices} rack PDU
        {reporting_devices === 1 ? '' : 's'} reporting
      </div>
    </div>
  )
}
