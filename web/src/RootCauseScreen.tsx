import { useState } from 'react'
import { AnalysisChart } from './AnalysisChart'
import { api, type DeviceAlert, type GroupChange, type PowerNode, type RackChange, type RootCauseAnalysis } from './api'
import { fmtDeltaKw, fmtKw, fmtPct, fmtUtcTime, parseUtc } from './format'
import { floorAnalysisHref } from './links'
import { useFetch } from './useFetch'

const ALERTS_REFRESH_MS = 30_000
const ANALYSIS_REFRESH_MS = 60_000 // readings land once a minute
const LOOKBACKS = [3, 6, 12, 24]
const DEFAULT_LOOKBACK = 6
const TYPE_LABELS: Record<string, string> = { msb: 'Main switchboard', ups: 'UPS', pdu: 'PDU', rack_pdu: 'Rack PDU' }
const DOWNSTREAM_TITLES: Record<string, string> = {
  UPS: 'Contribution by UPS',
  PDU: 'Contribution by PDU',
  row: 'Contribution by row',
}

/** The analysis state, as kept in the URL: #/analysis?device=…&at=…&lookback=… */
interface Selection {
  deviceId: number | null
  at: string | null // naive UTC ISO, as the API speaks it; null for now
  lookback: number
}

function readSelection(params: URLSearchParams): Selection {
  const device = Number(params.get('device'))
  const lookback = Number(params.get('lookback'))
  return {
    deviceId: Number.isInteger(device) && device > 0 ? device : null,
    at: params.get('at'),
    lookback: LOOKBACKS.includes(lookback) ? lookback : DEFAULT_LOOKBACK,
  }
}

function navigate(selection: Selection) {
  const params = new URLSearchParams()
  if (selection.deviceId !== null) params.set('device', String(selection.deviceId))
  if (selection.at) params.set('at', selection.at)
  if (selection.lookback !== DEFAULT_LOOKBACK) params.set('lookback', String(selection.lookback))
  window.location.hash = `#/analysis${params.size ? `?${params}` : ''}`
}

/** Naive UTC ISO to the minute, as the API expects for `at`. */
const toApiTime = (date: Date) => date.toISOString().slice(0, 16)

export function RootCauseScreen({ datacenterId, params }: { datacenterId: number; params: URLSearchParams }) {
  const selection = readSelection(params)
  const set = (change: Partial<Selection>) => navigate({ ...selection, ...change })

  return (
    <main className="rca">
      <aside className="panel rca-devices">
        <AlertList
          datacenterId={datacenterId}
          selectedId={selection.deviceId}
          onSelect={(alert) =>
            // A device that is no longer over is analysed at its peak.
            set({ deviceId: alert.device_id, at: alert.over_now ? null : alert.peak_at.slice(0, 16) })
          }
        />
        <DevicePicker datacenterId={datacenterId} selectedId={selection.deviceId} onSelect={(deviceId) => set({ deviceId, at: null })} />
      </aside>
      <section className="rca-main">
        {selection.deviceId === null ? (
          <div className="panel">
            <h2>Root cause analysis</h2>
            <p className="muted">
              Select a device to identify when its load increased and which racks, tenants and downstream devices the
              increase is attributable to.
            </p>
          </div>
        ) : (
          <Analysis
            key={selection.deviceId}
            selection={{ ...selection, deviceId: selection.deviceId }}
            onChange={set}
          />
        )}
      </section>
    </main>
  )
}

function AlertList({
  datacenterId,
  selectedId,
  onSelect,
}: {
  datacenterId: number
  selectedId: number | null
  onSelect: (alert: DeviceAlert) => void
}) {
  const alerts = useFetch(`alerts:${datacenterId}`, () => api.alerts(datacenterId), { refreshMs: ALERTS_REFRESH_MS })
  return (
    <>
      <div className="panel-header">
        <h2>Devices above 80%</h2>
        <span className="muted">Last 24 h</span>
      </div>
      {alerts.status === 'loading' && <p className="muted">Loading…</p>}
      {alerts.status === 'error' && <p className="error">{alerts.error.message}</p>}
      {alerts.status === 'ok' && alerts.data.length === 0 && (
        <p className="muted">No device has exceeded 80% of capacity in the last 24 hours.</p>
      )}
      {alerts.status === 'ok' && alerts.data.length > 0 && (
        <ul className="alert-list">
          {alerts.data.map((alert) => (
            <li key={alert.device_id}>
              <button
                className={`alert-item${alert.device_id === selectedId ? ' selected' : ''}`}
                aria-pressed={alert.device_id === selectedId}
                onClick={() => onSelect(alert)}
              >
                <span className="alert-name">
                  {alert.name}
                  <span className="muted"> · {TYPE_LABELS[alert.device_type]}</span>
                </span>
                <span className={`badge ${alert.over_now ? 'critical' : 'resolved'}`}>
                  {alert.over_now ? `${fmtPct(alert.current_pct)} now` : 'Below 80% now'}
                </span>
                <span className="muted alert-detail">
                  Peak {fmtPct(alert.peak_pct)} at {fmtUtcTime(parseUtc(alert.peak_at))} UTC · {fmtDuration(alert.minutes_over)} above 80%
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </>
  )
}

/** Any MSB, UPS or PDU, for analysing a device that has not raised an alert. */
function DevicePicker({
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
  const byType = (type: PowerNode['device_type']) =>
    nodes.data.filter((n) => n.device_type === type).sort((a, b) => a.name.localeCompare(b.name))
  return (
    <label className="device-picker">
      <span className="muted">Analyse any device</span>
      <select value={selectedId ?? ''} onChange={(event) => event.target.value && onSelect(Number(event.target.value))}>
        <option value="">Select a device…</option>
        {(['msb', 'ups', 'pdu'] as const).map((type) => (
          <optgroup key={type} label={TYPE_LABELS[type]}>
            {byType(type).map((node) => (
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

function Analysis({
  selection,
  onChange,
}: {
  selection: Selection & { deviceId: number }
  onChange: (change: Partial<Selection>) => void
}) {
  const { deviceId, at, lookback } = selection
  const analysis = useFetch(
    `rca:${deviceId}:${lookback}:${at ?? 'now'}`,
    () => api.rootCause(deviceId, lookback, at),
    // Live analyses follow new readings; one pinned to a time does not change.
    { refreshMs: at ? undefined : ANALYSIS_REFRESH_MS },
  )

  if (analysis.status === 'loading') return <div className="panel"><p className="muted">Analysing…</p></div>
  if (analysis.status === 'error') {
    const notFound = analysis.error.message.startsWith('404')
    return (
      <div className="panel">
        <p className="error">{notFound ? `No power device with id ${deviceId}.` : analysis.error.message}</p>
      </div>
    )
  }
  const a = analysis.data

  return (
    <>
      <div className="panel">
        <div className="panel-header">
          <div>
            <h2>{a.name}</h2>
            <span className="muted">
              {TYPE_LABELS[a.device_type] ?? a.device_type} · capacity {fmtKw(a.capacity_limit_kw)}
            </span>
          </div>
          <div className="rca-controls">
            <span className="muted">
              {at ? 'Analysed at' : 'Live, as of'} {fmtUtcTime(parseUtc(a.analysed_at))} UTC
            </span>
            {at && (
              <button className="link-button" onClick={() => onChange({ at: null })}>
                Return to live
              </button>
            )}
            <nav className="tabs" aria-label="Lookback window">
              {LOOKBACKS.map((hours) => (
                <button key={hours} aria-pressed={hours === lookback} onClick={() => onChange({ lookback: hours })}>
                  {hours} h
                </button>
              ))}
            </nav>
          </div>
        </div>
        <p className="rca-summary">{a.summary}</p>
        {/* A device can be full because of a rise older than the window. */}
        {a.steps.length === 0 && lookback < LOOKBACKS[LOOKBACKS.length - 1] && (
          <p className="muted rca-hint">
            Nothing rose in this window.{' '}
            <button className="link-button" onClick={() => onChange({ lookback: LOOKBACKS[LOOKBACKS.length - 1] })}>
              Search the last {LOOKBACKS[LOOKBACKS.length - 1]} h
            </button>{' '}
            for an earlier rise.
          </p>
        )}
        <KeyFigures analysis={a} live={!at} />
        <div className="rca-chart">
          <AnalysisChart analysis={a} onSelectTime={(time) => onChange({ at: toApiTime(time) })} />
        </div>
        <p className="muted chart-legend">
          <span className="legend-swatch baseline" /> Baseline period
          <span className="legend-swatch current" /> Current period
          <span className="legend-swatch step" /> Change point · select a point on the chart to analyse that time
        </p>
      </div>
      <div className="rca-groups">
        {/* With a rise: who it came from. Without one: who holds the load now. */}
        <Contribution
          title={a.steps.length > 0 ? 'Contribution by tenant' : 'Load by tenant'}
          groups={a.by_tenant}
          hasRise={a.steps.length > 0}
        />
        {a.downstream_kind && (
          <Contribution
            title={
              a.steps.length > 0
                ? (DOWNSTREAM_TITLES[a.downstream_kind] ?? `Contribution by ${a.downstream_kind}`)
                : `Load by ${a.downstream_kind}`
            }
            groups={a.by_downstream}
            hasRise={a.steps.length > 0}
          />
        )}
      </div>
      <RackTable analysis={a} floorHref={floorAnalysisHref(deviceId, at, lookback === DEFAULT_LOOKBACK ? null : lookback)} />
    </>
  )
}

function KeyFigures({ analysis: a, live }: { analysis: RootCauseAnalysis; live: boolean }) {
  const time = (timestamp: string) => fmtUtcTime(parseUtc(timestamp))
  return (
    <dl className="key-figures">
      <div>
        <dt>Baseline</dt>
        <dd>
          {fmtKw(a.baseline_kw)} <span className="muted">({a.baseline_pct.toFixed(0)}%)</span>
        </dd>
        <dd className="muted">
          {time(a.baseline_start)}–{time(a.baseline_end)} UTC
        </dd>
      </div>
      <div>
        <dt>{live ? 'Current' : 'At analysis time'}</dt>
        <dd>
          {fmtKw(a.current_kw)} <span className="muted">({a.current_pct.toFixed(0)}%)</span>
        </dd>
        <dd className="muted">
          {time(a.current_start)}–{time(a.analysed_at)} UTC
        </dd>
      </div>
      <div>
        <dt>Change</dt>
        <dd className={a.steps.length > 0 ? 'increase' : undefined}>{fmtDeltaKw(a.change_kw)}</dd>
        <dd className="muted">
          {a.steps.length === 0
            ? 'No significant increase'
            : a.steps.map((s) => `${fmtDeltaKw(s.change_kw)} at ${time(s.onset)}`).join(', ')}
        </dd>
      </div>
      <div>
        <dt>Racks above normal range</dt>
        <dd>{a.abnormal_rack_count}</dd>
        <dd className="muted">
          {a.abnormal_rack_count > 0 ? `${fmtDeltaKw(a.abnormal_change_kw)}; other racks ${fmtDeltaKw(a.other_change_kw)}` : '—'}
        </dd>
      </div>
    </dl>
  )
}

/** Horizontal bars of each group's change, scaled to the largest. */
/** A breakdown by tenant or downstream group: each group's change from
 * baseline when the device rose, or its share of the current load when it
 * didn't. */
function Contribution({ title, groups, hasRise }: { title: string; groups: GroupChange[]; hasRise: boolean }) {
  const size = (g: GroupChange) => (hasRise ? Math.abs(g.change_kw) : g.current_kw)
  const largest = Math.max(...groups.map(size), 0.001)
  return (
    <div className="panel">
      <div className="panel-header">
        <h3>{title}</h3>
        <span className="muted">{hasRise ? 'Change from baseline' : 'Share of current load'}</span>
      </div>
      <table className="contribution">
        <tbody>
          {groups.map((group) => (
            <tr key={group.key}>
              <th scope="row">
                {group.key}
                <div className="muted">
                  {group.rack_count} {group.rack_count === 1 ? 'rack' : 'racks'}
                  {group.abnormal_rack_count > 0 && (
                    <span className="abnormal-count"> · {group.abnormal_rack_count} above normal range</span>
                  )}
                </div>
              </th>
              <td className="bar-cell">
                <div
                  className={`bar${hasRise && group.change_kw < 0 ? ' negative' : ''}${group.abnormal_rack_count > 0 ? ' abnormal' : ''}`}
                  style={{ width: `${(size(group) / largest) * 100}%` }}
                />
              </td>
              <td className="num">{hasRise ? fmtDeltaKw(group.change_kw) : fmtKw(group.current_kw)}</td>
              <td className="num muted">
                {hasRise ? fmtShare(group.share_pct, group.change_kw, hasRise) : fmtPct(group.load_share_pct)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

const DEFAULT_RACK_ROWS = 10

function RackTable({ analysis: a, floorHref }: { analysis: RootCauseAnalysis; floorHref: string }) {
  const [showAll, setShowAll] = useState(false)
  const abnormal = a.racks.filter((r) => r.abnormal)
  const hasRise = a.steps.length > 0
  // By default: every rack above its normal range, or else the top of the list:
  // the largest changes after a rise, the largest loads without one.
  const shown = showAll ? a.racks : abnormal.length > 0 ? abnormal : a.racks.slice(0, DEFAULT_RACK_ROWS)
  return (
    <div className="panel">
      <div className="panel-header">
        <div className="sheet-title">
          <h3>{hasRise ? 'Contributing racks' : 'Racks by current load'}</h3>
          {abnormal.length > 0 && (
            <a className="analysis-link" href={floorHref}>
              Show on floor plan →
            </a>
          )}
        </div>
        <span className="muted">
          {showAll
            ? `All ${a.racks.length} racks, largest ${hasRise ? 'change' : 'load'} first`
            : abnormal.length > 0
              ? `${abnormal.length} of ${a.racks.length} racks above their normal range`
              : hasRise
                ? `Largest ${shown.length} changes of ${a.racks.length} racks; none above their normal range`
                : `Largest ${shown.length} loads of ${a.racks.length} racks`}
          {a.racks.length > shown.length || showAll ? (
            <button className="link-button" onClick={() => setShowAll(!showAll)}>
              {showAll ? 'Show fewer' : `Show all ${a.racks.length}`}
            </button>
          ) : null}
        </span>
      </div>
      <div className="table-scroll">
        <table className="rack-table">
          <thead>
            <tr>
              <th>Rack</th>
              <th>Tenant</th>
              <th>Location</th>
              <th>PDU</th>
              <th className="num">Baseline</th>
              <th className="num">Current</th>
              <th className="num">Change</th>
              <th className="num">Share</th>
              <th className="num">Load vs rating</th>
              <th className="num">Normal max</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((rack) => (
              <RackRow key={rack.rack_id} rack={rack} hasRise={a.steps.length > 0} />
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

function RackRow({ rack, hasRise }: { rack: RackChange; hasRise: boolean }) {
  const overRating = rack.current_pct_of_capacity > 100
  return (
    <tr className={rack.abnormal ? 'abnormal' : undefined}>
      <td>{rack.rack_name ?? `Rack ${rack.rack_id}`}</td>
      <td>{rack.client_name ?? 'Unassigned'}</td>
      <td>
        {rack.suite_name}, row {rack.row}, pos. {rack.position}
      </td>
      <td>{rack.pdu_name ?? '—'}</td>
      <td className="num">{fmtKw(rack.baseline_kw)}</td>
      <td className="num">{fmtKw(rack.current_kw)}</td>
      <td className="num">{fmtDeltaKw(rack.change_kw)}</td>
      <td className="num muted">{fmtShare(rack.share_pct, rack.change_kw, hasRise)}</td>
      <td className={`num${overRating ? ' over-rating' : ''}`} title={`Rating ${fmtKw(rack.capacity_kw)}`}>
        {rack.current_pct_of_capacity.toFixed(0)}%
      </td>
      <td className="num muted">{fmtKw(rack.normal_max_kw)}</td>
      <td>
        <span className={`badge ${rack.abnormal ? 'critical' : 'neutral'}`}>
          {rack.abnormal ? 'Above normal range' : 'Within normal range'}
        </span>
      </td>
    </tr>
  )
}

/** A share of the increase, shown only for what rose during a rise. */
function fmtShare(share: number | null, changeKw: number, hasRise: boolean) {
  return hasRise && share !== null && changeKw > 0 ? `${share.toFixed(0)}%` : ''
}

function fmtDuration(minutes: number) {
  if (minutes < 60) return `${minutes} min`
  const hours = Math.floor(minutes / 60)
  return `${hours} h ${minutes % 60} min`
}
