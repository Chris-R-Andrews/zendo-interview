import { useEffect, useMemo, useRef, useState } from 'react'
import { AnalysisChart } from './AnalysisChart'
import {
  api,
  type DatacenterFloor,
  type DeviceAlert,
  type GroupChange,
  type PowerNode,
  type RackChange,
  type RootCauseAnalysis,
} from './api'
import { FloorPlan, type FloorHighlight, type FloorSelection } from './FloorPlan'
import { fmtDeltaKw, fmtKw, fmtPct, fmtUtcTime, parseUtc } from './format'
import { floorAnalysisHref } from './links'
import { useFetch, type FetchState } from './useFetch'

const ALERTS_REFRESH_MS = 30_000
const ANALYSIS_REFRESH_MS = 60_000 // readings land once a minute
const LOOKBACKS = [3, 6, 12, 24]
const DEFAULT_LOOKBACK = 6
const MAX_LOOKBACK = LOOKBACKS[LOOKBACKS.length - 1]
const TYPE_LABELS: Record<string, string> = { msb: 'Main switchboard', ups: 'UPS', pdu: 'PDU', rack_pdu: 'Rack PDU' }
const HOT_RACK_PCT = 80 // without a rise, racks above this share of their own rating are picked out
const MAX_GROUPS = 5 // breakdown rows shown before the rest are summed into one
const DEFAULT_RACK_ROWS = 10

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
const time = (timestamp: string) => fmtUtcTime(parseUtc(timestamp))

export function RootCauseScreen({ datacenterId, params }: { datacenterId: number; params: URLSearchParams }) {
  const selection = readSelection(params)
  const set = (change: Partial<Selection>) => navigate({ ...selection, ...change })
  // Fetched once for the screen, not per device.
  const floor = useFetch(`floor:${datacenterId}`, () => api.floor(datacenterId))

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
            floor={floor}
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
  if (alerts.status === 'loading') return <p className="muted">Loading…</p>
  if (alerts.status === 'error') return <p className="error">{alerts.error.message}</p>
  const overNow = alerts.data.filter((a) => a.over_now)
  const earlier = alerts.data.filter((a) => !a.over_now)
  const items = (list: DeviceAlert[]) => (
    <ul className="alert-list">
      {list.map((alert) => (
        <li key={alert.device_id}>
          <AlertItem alert={alert} selected={alert.device_id === selectedId} onSelect={() => onSelect(alert)} />
        </li>
      ))}
    </ul>
  )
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
          {items(overNow)}
        </>
      )}
      {earlier.length > 0 && (
        // Open when the selected device is in it, so the selection stays visible.
        <details className="alert-earlier" open={earlier.some((a) => a.device_id === selectedId) || undefined}>
          <summary className="alert-group">Below 80% now · {earlier.length}</summary>
          {items(earlier)}
        </details>
      )}
    </>
  )
}

function AlertItem({ alert, selected, onSelect }: { alert: DeviceAlert; selected: boolean; onSelect: () => void }) {
  return (
    <button className={`alert-item${selected ? ' selected' : ''}`} aria-pressed={selected} onClick={onSelect}>
      <span className="alert-name">
        {alert.name}
        <span className="muted"> · {TYPE_LABELS[alert.device_type]}</span>
      </span>
      <span className={`badge ${alert.over_now ? 'critical' : 'resolved'}`}>
        {fmtPct(alert.current_pct)} now
      </span>
      <span className="muted alert-detail">
        Peak {fmtPct(alert.peak_pct)} at {time(alert.peak_at)} UTC · {fmtDuration(alert.minutes_over)} above 80%
      </span>
    </button>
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

/** The racks an analysis picks out: those above their normal range after a rise,
 * or, without one, those close to their own rating. */
function pickedRacks(a: RootCauseAnalysis): RackChange[] {
  return a.steps.length > 0
    ? a.racks.filter((r) => r.abnormal)
    : a.racks.filter((r) => r.current_pct_of_capacity > HOT_RACK_PCT)
}

/** The racks the table lists: by default the largest few the analysis picks
 * out, or else the top of the list (largest change after a rise, largest load
 * without one); every rack with `showAll`. */
function shownRacks(a: RootCauseAnalysis, showAll: boolean): RackChange[] {
  if (showAll) return a.racks
  const picked = pickedRacks(a)
  return (picked.length > 0 ? picked : a.racks).slice(0, DEFAULT_RACK_ROWS)
}

function Analysis({
  selection,
  floor,
  onChange,
}: {
  selection: Selection & { deviceId: number }
  floor: FetchState<DatacenterFloor>
  onChange: (change: Partial<Selection>) => void
}) {
  const { deviceId, at, lookback } = selection
  const analysis = useFetch(
    `rca:${deviceId}:${lookback}:${at ?? 'now'}`,
    () => api.rootCause(deviceId, lookback, at),
    // Live analyses follow new readings; one pinned to a time does not change.
    { refreshMs: at ? undefined : ANALYSIS_REFRESH_MS },
  )
  // A rack hovered in the table, or clicked on the map: picked out on both.
  const [hovered, setHovered] = useState<number | null>(null)
  const [pinned, setPinned] = useState<number | null>(null)
  const [showAll, setShowAll] = useState(false)
  const a = analysis.status === 'ok' ? analysis.data : null

  const highlight = useMemo<FloorHighlight | null>(() => {
    if (!a) return null
    const rose = a.steps.length > 0
    return {
      deviceId: a.device_id,
      racks: new Map(
        pickedRacks(a).map((r) => [
          r.rack_id,
          { changeKw: r.change_kw, note: rose ? undefined : `${fmtPct(r.current_pct_of_capacity)} of its own rating` },
        ]),
      ),
    }
  }, [a])

  if (analysis.status === 'loading') return <div className="panel"><p className="muted">Analysing…</p></div>
  if (analysis.status === 'error') {
    const notFound = analysis.error.message.startsWith('404')
    return (
      <div className="panel">
        <p className="error">{notFound ? `No power device with id ${deviceId}.` : analysis.error.message}</p>
      </div>
    )
  }
  if (!a) return null
  const rose = a.steps.length > 0

  const selectOnMap = (selected: FloorSelection) => {
    if (selected.kind !== 'rack' || floor.status !== 'ok') return
    const space = floor.data.suites.flatMap((s) => s.spaces).find((s) => s.space_id === selected.spaceId)
    const rack = a.racks.find((r) => r.rack_id === space?.rack_id)
    if (!rack) return // a rack beneath some other device
    setPinned(rack.rack_id === pinned ? null : rack.rack_id)
    if (!shownRacks(a, showAll).includes(rack)) setShowAll(true)
  }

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
              {at ? 'Analysed at' : 'Live, as of'} {time(a.analysed_at)} UTC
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
        <Findings analysis={a} live={!at} />
        <p className="rca-summary">{a.summary}</p>
        {/* A device can be full because of a rise older than the window. */}
        {!rose && lookback < MAX_LOOKBACK && (
          <p className="muted rca-hint">
            Nothing rose in this window.{' '}
            <button className="link-button" onClick={() => onChange({ lookback: MAX_LOOKBACK })}>
              Search the last {MAX_LOOKBACK} h
            </button>{' '}
            for an earlier rise.
          </p>
        )}
      </div>

      <div className="rca-body">
        {/* Who and why */}
        <div className="rca-column">
          <RackTable
            analysis={a}
            showAll={showAll}
            onShowAll={setShowAll}
            focusRackId={hovered ?? pinned}
            pinnedRackId={pinned}
            onHover={setHovered}
            onPin={(id) => setPinned(id === pinned ? null : id)}
          />
          <div className="rca-groups">
            <Breakdown title={rose ? 'Contribution by tenant' : 'Load by tenant'} groups={a.by_tenant} rose={rose} />
            {a.downstream_kind && (
              <Breakdown
                title={`${rose ? 'Contribution' : 'Load'} by ${a.downstream_kind}`}
                groups={a.by_downstream}
                rose={rose}
              />
            )}
          </div>
        </div>

        {/* Where and when */}
        <div className="rca-column">
          <div className="panel rca-map">
            <div className="panel-header">
              <h3>On the floor</h3>
              <a className="analysis-link" href={floorAnalysisHref(deviceId, at, lookback === DEFAULT_LOOKBACK ? null : lookback)}>
                Open floor plan →
              </a>
            </div>
            {floor.status === 'error' && <p className="error">{floor.error.message}</p>}
            {floor.status === 'loading' && <p className="muted">Loading…</p>}
            {floor.status === 'ok' && highlight && (
              <FloorPlan
                // Re-zoom when the analysis moves to another time or window.
                key={`${at}:${lookback}`}
                floor={floor.data}
                selection={null}
                onSelect={selectOnMap}
                highlight={{ ...highlight, focusRackId: hovered ?? pinned }}
                compact
              />
            )}
            <p className="muted chart-legend">
              <span className="legend-swatch picked" />{' '}
              {rose ? 'Above normal range' : `Above ${HOT_RACK_PCT}% of own rating`}
              <span className="legend-swatch fed" /> Fed by {a.name}
            </p>
          </div>
          <div className="panel">
            <div className="panel-header">
              <h3>Load</h3>
              <span className="muted">
                Baseline {time(a.baseline_start)}–{time(a.baseline_end)} · current {time(a.current_start)}–
                {time(a.analysed_at)} UTC
              </span>
            </div>
            <div className="rca-chart">
              <AnalysisChart analysis={a} onSelectTime={(t) => onChange({ at: toApiTime(t) })} />
            </div>
            <p className="muted chart-legend">
              <span className="legend-swatch baseline" /> Baseline
              <span className="legend-swatch current" /> Current
              <span className="legend-swatch step" /> Change point · select a point to analyse that time
            </p>
          </div>
        </div>
      </div>
    </>
  )
}

interface Fact {
  label: string
  value: string
  detail: string
  alert?: boolean
}

/** The answer in four labelled facts: when, how much, which racks, whose and
 * where; or, without a rise, what the load is made of. */
function Findings({ analysis: a, live }: { analysis: RootCauseAnalysis; live: boolean }) {
  return (
    <dl className="findings">
      {(a.steps.length > 0 ? riseFacts(a) : loadFacts(a, live)).map((fact) => (
        <div key={fact.label} className={fact.alert ? 'alert' : undefined}>
          <dt>{fact.label}</dt>
          <dd>{fact.value}</dd>
          <dd className="muted">{fact.detail}</dd>
        </div>
      ))}
    </dl>
  )
}

function riseFacts(a: RootCauseAnalysis): Fact[] {
  const [first] = a.steps
  const abnormal = a.abnormal_rack_count
  const tenants = a.by_tenant.filter((g) => g.abnormal_rack_count > 0)
  const places = a.by_downstream.filter((g) => g.abnormal_rack_count > 0)
  return [
    {
      label: 'When',
      value: a.steps.length === 1 ? `${time(first.onset)} UTC` : `${a.steps.length} steps from ${time(first.onset)} UTC`,
      detail:
        a.steps.length === 1
          ? `Baseline ${time(a.baseline_start)}–${time(a.baseline_end)}`
          : a.steps.map((s) => `${fmtDeltaKw(s.change_kw)} at ${time(s.onset)}`).join(', '),
    },
    {
      label: 'Rise',
      value: fmtDeltaKw(a.change_kw),
      detail: `${a.baseline_pct.toFixed(0)}% → ${a.current_pct.toFixed(0)}% of capacity`,
    },
    abnormal > 0
      ? {
          label: 'Cause',
          value: `${abnormal} ${abnormal === 1 ? 'rack' : 'racks'} above normal range`,
          detail: `${fmtDeltaKw(a.abnormal_change_kw)}; other racks ${fmtDeltaKw(a.other_change_kw)}`,
          alert: true,
        }
      : { label: 'Cause', value: 'No rack above normal range', detail: 'Routine variation across racks' },
    abnormal > 0
      ? {
          label: a.downstream_kind ? `Tenant and ${a.downstream_kind}` : 'Tenant',
          value: namedOrCounted(tenants, 'tenants'),
          detail: a.downstream_kind ? namedOrCounted(places, `${a.downstream_kind}s`) : '',
        }
      : {
          label: 'Largest change',
          value: a.by_tenant[0]?.key ?? '—',
          detail: a.by_tenant[0] ? fmtDeltaKw(a.by_tenant[0].change_kw) : '',
        },
  ]
}

function loadFacts(a: RootCauseAnalysis, live: boolean): Fact[] {
  const hot = a.racks.filter((r) => r.current_pct_of_capacity > HOT_RACK_PCT).length
  const [tenant] = a.by_tenant
  const [place] = a.by_downstream
  return [
    { label: 'Rise', value: 'None significant', detail: `In the last ${a.lookback_hours} h` },
    {
      label: live ? 'Load now' : 'Load at analysis time',
      value: fmtKw(a.current_kw),
      detail: `${a.current_pct.toFixed(0)}% of capacity`,
    },
    {
      label: 'Largest tenant',
      value: tenant?.key ?? '—',
      detail: tenant ? `${fmtPct(tenant.load_share_pct)} of the load` : '',
    },
    place
      ? {
          label: `Largest ${a.downstream_kind}`,
          value: place.key,
          detail: `${fmtPct(place.load_share_pct)} of the load · ${hot} ${hot === 1 ? 'rack' : 'racks'} above ${HOT_RACK_PCT}% of rating`,
          alert: hot > 0,
        }
      : {
          label: `Racks above ${HOT_RACK_PCT}% of rating`,
          value: String(hot),
          detail: '',
          alert: hot > 0,
        },
  ]
}

function namedOrCounted(groups: GroupChange[], plural: string) {
  if (groups.length === 0) return '—'
  return groups.length <= 2 ? groups.map((g) => g.key).join(' and ') : `${groups.length} ${plural}`
}

/** A breakdown by tenant or downstream group: each group's change from baseline
 * when the device rose, or its share of the current load when it didn't. The
 * largest few are shown; the rest are summed into one row. */
function Breakdown({ title, groups, rose }: { title: string; groups: GroupChange[]; rose: boolean }) {
  const size = (g: GroupChange) => (rose ? Math.abs(g.change_kw) : g.current_kw)
  // Groups with racks above their normal range are always shown.
  const shown = groups.filter((g, i) => i < MAX_GROUPS || g.abnormal_rack_count > 0)
  const rest = groups.filter((g) => !shown.includes(g))
  const largest = Math.max(...groups.map(size), 0.001)
  const restKw = rest.reduce((sum, g) => sum + (rose ? g.change_kw : g.current_kw), 0)
  const restShare = rest.reduce((sum, g) => sum + g.load_share_pct, 0)
  return (
    <div className="panel">
      <div className="panel-header">
        <h3>{title}</h3>
        <span className="muted">{rose ? 'Change from baseline' : 'Share of current load'}</span>
      </div>
      <table className="contribution">
        <tbody>
          {shown.map((group) => (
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
                  className={`bar${rose && group.change_kw < 0 ? ' negative' : ''}${group.abnormal_rack_count > 0 ? ' abnormal' : ''}`}
                  style={{ width: `${(size(group) / largest) * 100}%` }}
                />
              </td>
              <td className="num">{rose ? fmtDeltaKw(group.change_kw) : fmtKw(group.current_kw)}</td>
              <td className="num muted">{rose ? fmtShare(group.share_pct, group.change_kw) : fmtPct(group.load_share_pct)}</td>
            </tr>
          ))}
          {rest.length > 0 && (
            <tr className="rest">
              <th scope="row" className="muted">
                {rest.length} more
              </th>
              <td />
              <td className="num muted">{rose ? fmtDeltaKw(restKw) : fmtKw(restKw)}</td>
              <td className="num muted">{rose ? '' : fmtPct(restShare)}</td>
            </tr>
          )}
        </tbody>
      </table>
    </div>
  )
}

function RackTable({
  analysis: a,
  showAll,
  onShowAll,
  focusRackId,
  pinnedRackId,
  onHover,
  onPin,
}: {
  analysis: RootCauseAnalysis
  showAll: boolean
  onShowAll: (showAll: boolean) => void
  focusRackId: number | null
  pinnedRackId: number | null
  onHover: (rackId: number | null) => void
  onPin: (rackId: number) => void
}) {
  const rose = a.steps.length > 0
  const picked = pickedRacks(a)
  const shown = shownRacks(a, showAll)
  const upstream = a.device_type === 'msb' || a.device_type === 'ups' // racks span several PDUs
  // A PDU or UPS feeds one hall: name it once, in the header.
  const suites = new Set(a.racks.map((r) => r.suite_name))
  const suite = suites.size === 1 ? [...suites][0] : null
  return (
    <div className="panel">
      <div className="panel-header">
        <h3>{rose ? 'Contributing racks' : 'Racks by current load'}</h3>
        <span className="muted">
          {showAll
            ? `All ${a.racks.length} racks, largest ${rose ? 'change' : 'load'} first`
            : picked.length > 0
              ? `${picked.length} of ${a.racks.length} racks ${rose ? 'above their normal range' : `above ${HOT_RACK_PCT}% of their rating`}${
                  picked.length > shown.length ? `; largest ${shown.length} shown` : ''
                }`
              : rose
                ? `Largest ${shown.length} changes of ${a.racks.length}; none above their normal range`
                : `Largest ${shown.length} loads of ${a.racks.length} racks`}
          {(a.racks.length > shown.length || showAll) && (
            <button className="link-button" onClick={() => onShowAll(!showAll)}>
              {showAll ? 'Show fewer' : `Show all ${a.racks.length}`}
            </button>
          )}
        </span>
      </div>
      <div className="table-scroll">
        <table className="rack-table">
          <thead>
            <tr>
              <th>Rack</th>
              <th>Tenant</th>
              <th>{suite ? `${suite} row` : 'Location'}</th>
              {upstream && <th>PDU</th>}
              <th className="num">Baseline → current</th>
              <th className="num">Change</th>
              {rose && <th className="num">Share</th>}
              <th className="num" title="Current load against the rack PDU's rating">
                Of rating
              </th>
            </tr>
          </thead>
          <tbody>
            {shown.map((rack) => (
              <RackRow
                key={rack.rack_id}
                rack={rack}
                rose={rose}
                suite={suite}
                upstream={upstream}
                focused={rack.rack_id === focusRackId}
                pinned={rack.rack_id === pinnedRackId}
                onHover={onHover}
                onPin={onPin}
              />
            ))}
          </tbody>
        </table>
      </div>
      <p className="muted chart-legend">
        {rose && (
          <>
            <span className="legend-swatch marker" /> Above normal range ·{' '}
          </>
        )}
        Hover or select a rack to find it on the floor
      </p>
    </div>
  )
}

function RackRow({
  rack,
  rose,
  suite,
  upstream,
  focused,
  pinned,
  onHover,
  onPin,
}: {
  rack: RackChange
  rose: boolean
  suite: string | null // the one hall every rack is in, if so
  upstream: boolean
  focused: boolean
  pinned: boolean
  onHover: (rackId: number | null) => void
  onPin: (rackId: number) => void
}) {
  const ref = useRef<HTMLTableRowElement>(null)
  // A rack selected on the map scrolls into view here.
  useEffect(() => {
    if (pinned) ref.current?.scrollIntoView({ block: 'nearest' })
  }, [pinned])
  const classes = [rack.abnormal && 'abnormal', focused && 'focused'].filter(Boolean).join(' ')
  return (
    <tr
      ref={ref}
      className={classes || undefined}
      onMouseEnter={() => onHover(rack.rack_id)}
      onMouseLeave={() => onHover(null)}
      onClick={() => onPin(rack.rack_id)}
      title={`${rack.abnormal ? 'Above' : 'Within'} its normal range (top ${fmtKw(rack.normal_max_kw)} before the change)`}
    >
      <td>{rack.rack_name ?? `Rack ${rack.rack_id}`}</td>
      <td>{rack.client_name ?? 'Unassigned'}</td>
      <td>
        {suite ? '' : `${rack.suite_name} `}
        {rack.row}-{rack.position}
      </td>
      {upstream && <td>{rack.pdu_name ?? '—'}</td>}
      <td className="num">
        {rack.baseline_kw.toFixed(1)} → {fmtKw(rack.current_kw)}
      </td>
      <td className="num">{fmtDeltaKw(rack.change_kw)}</td>
      {rose && <td className="num muted">{fmtShare(rack.share_pct, rack.change_kw)}</td>}
      <td
        className={`num${rack.current_pct_of_capacity > 100 ? ' over-rating' : ''}`}
        title={`Rating ${fmtKw(rack.capacity_kw)}`}
      >
        {rack.current_pct_of_capacity.toFixed(0)}%
      </td>
    </tr>
  )
}

/** A share of the increase, shown only for what rose. */
function fmtShare(share: number | null, changeKw: number) {
  return share !== null && changeKw > 0 ? `${share.toFixed(0)}%` : ''
}

function fmtDuration(minutes: number) {
  if (minutes < 60) return `${minutes} min`
  const hours = Math.floor(minutes / 60)
  return `${hours} h ${minutes % 60} min`
}
