import { api, type DeviceAlert, type PowerNode } from './api'
import { deviceTypeLabel, fmtDuration, fmtPct, fmtUtcTimestamp } from './format'
import { useFetch } from './useFetch'

const ALERTS_REFRESH_MS = 30_000
const ANALYSABLE_TYPES = ['msb', 'ups', 'pdu'] as const

/** Devices above 80% now, then devices that were above 80% earlier in the last
 * 24 hours. The earlier list is collapsed unless the selected device is in it. */
export function AlertList({
  datacenterId,
  selectedId,
  onSelect,
}: {
  datacenterId: number
  selectedId: number | null
  onSelect: (alert: DeviceAlert) => void
}) {
  const alerts = useFetch(`alerts:${datacenterId}`, () => api.alerts(datacenterId), { refreshMs: ALERTS_REFRESH_MS })
  if (alerts.status === 'loading') return <p className="muted">Loading…</p>
  if (alerts.status === 'error') return <p className="error">{alerts.error.message}</p>

  const overNow = alerts.data.filter((alert) => alert.over_now)
  const overEarlier = alerts.data.filter((alert) => !alert.over_now)
  const selectedIsEarlier = overEarlier.some((alert) => alert.device_id === selectedId)
  const list = (items: DeviceAlert[]) => <Alerts alerts={items} selectedId={selectedId} onSelect={onSelect} />

  return (
    <>
      <div className="panel-header">
        <h2>Devices above 80%</h2>
        <span className="muted">Last 24 h</span>
      </div>
      {alerts.data.length === 0 && <p className="muted">No device has exceeded 80% of capacity in the last 24 hours.</p>}
      {overNow.length > 0 && (
        <>
          <h3 className="alert-group">Above 80% now · {overNow.length}</h3>
          {list(overNow)}
        </>
      )}
      {overEarlier.length > 0 && (
        <details className="alert-earlier" open={selectedIsEarlier || undefined}>
          <summary className="alert-group">Below 80% now · {overEarlier.length}</summary>
          {list(overEarlier)}
        </details>
      )}
    </>
  )
}

function Alerts({
  alerts,
  selectedId,
  onSelect,
}: {
  alerts: DeviceAlert[]
  selectedId: number | null
  onSelect: (alert: DeviceAlert) => void
}) {
  return (
    <ul className="alert-list">
      {alerts.map((alert) => (
        <li key={alert.device_id}>
          <AlertItem alert={alert} selected={alert.device_id === selectedId} onSelect={() => onSelect(alert)} />
        </li>
      ))}
    </ul>
  )
}

function AlertItem({ alert, selected, onSelect }: { alert: DeviceAlert; selected: boolean; onSelect: () => void }) {
  return (
    <button className={`alert-item${selected ? ' selected' : ''}`} aria-pressed={selected} onClick={onSelect}>
      <span className="alert-name">
        {alert.name}
        <span className="muted"> · {deviceTypeLabel(alert.device_type)}</span>
      </span>
      <span className={`badge ${alert.over_now ? 'critical' : 'resolved'}`}>{fmtPct(alert.current_pct)} now</span>
      <span className="muted alert-detail">
        Peak {fmtPct(alert.peak_pct)} at {fmtUtcTimestamp(alert.peak_at)} UTC · {fmtDuration(alert.minutes_over)} above
        80%
      </span>
    </button>
  )
}

/** A dropdown to analyse any MSB, UPS or PDU, including ones without an alert. */
export function DevicePicker({
  datacenterId,
  selectedId,
  onSelect,
}: {
  datacenterId: number
  selectedId: number | null
  onSelect: (deviceId: number) => void
}) {
  const nodes = useFetch(`tree:${datacenterId}`, () => api.powerTree(datacenterId))
  if (nodes.status !== 'ok') return null

  const devicesOfType = (type: PowerNode['device_type']) =>
    nodes.data.filter((node) => node.device_type === type).sort((a, b) => a.name.localeCompare(b.name))
  const selectDevice = (value: string) => {
    if (value) onSelect(Number(value))
  }

  return (
    <label className="device-picker">
      <span className="muted">Analyse any device</span>
      <select value={selectedId ?? ''} onChange={(event) => selectDevice(event.target.value)}>
        <option value="">Select a device…</option>
        {ANALYSABLE_TYPES.map((type) => (
          <optgroup key={type} label={deviceTypeLabel(type)}>
            {devicesOfType(type).map((node) => (
              <option key={node.device_id} value={node.device_id}>
                {node.name} ({fmtPct(node.utilization_pct)})
              </option>
            ))}
          </optgroup>
        ))}
      </select>
    </label>
  )
}
