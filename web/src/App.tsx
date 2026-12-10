import { useEffect, useMemo, useState } from 'react'
import { api, type DatacenterFloor, type DeviceLoadNow, type RootCauseAnalysis } from './api'
import { DetailsPanel } from './DetailsPanel'
import { DeviceDetails } from './DeviceDetails'
import { FloorPlan, type FloorHighlight, type FloorSelection, type LiveLoads } from './FloorPlan'
import { Legend } from './Legend'
import { analysisHref } from './links'
import { PowerTree } from './PowerTree'
import { RackDetails } from './RackDetails'
import { RootCauseScreen } from './RootCauseScreen'
import { useFetch } from './useFetch'

const DATACENTER_ID = 1
const DEFAULT_LOOKBACK_HOURS = 6
const LIVE_LOADS_REFRESH_MS = 10_000

const SCREENS = { floor: 'Floor plan', power: 'Power path', analysis: 'Root cause analysis' } as const
type Screen = keyof typeof SCREENS

interface Route {
  screen: Screen
  params: URLSearchParams
}

/** The screen and its parameters from the URL hash (#/floor, #/power,
 * #/analysis?device=…), so they survive a reload and can be shared. */
function useRoute(): Route {
  const read = (): Route => {
    const [path, query = ''] = window.location.hash.replace(/^#\/?/, '').split('?')
    const screen = (path in SCREENS ? path : 'floor') as Screen
    return { screen, params: new URLSearchParams(query) }
  }
  const [route, setRoute] = useState(read)
  useEffect(() => {
    const onChange = () => setRoute(read())
    window.addEventListener('hashchange', onChange)
    return () => window.removeEventListener('hashchange', onChange)
  }, [])
  return route
}

export default function App() {
  const { screen, params } = useRoute()
  return (
    <div className="app">
      <header>
        <h1>Capacity Explorer</h1>
        <nav className="tabs" aria-label="Screens">
          {(Object.keys(SCREENS) as Screen[]).map((key) => (
            <a key={key} href={`#/${key}`} aria-current={key === screen ? 'page' : undefined}>
              {SCREENS[key]}
            </a>
          ))}
        </nav>
      </header>
      {screen === 'floor' && <FloorScreen key={params.toString()} params={params} />}
      {screen === 'power' && <PowerScreen />}
      {screen === 'analysis' && <RootCauseScreen datacenterId={DATACENTER_ID} params={params} />}
    </div>
  )
}

/** #/floor, or #/floor?analysis=<device>[&at=…&lookback=…] to draw a root cause
 * analysis on the plan: the analysed device's busways lit, its racks above their
 * normal range picked out, and the view zoomed to them. */
function FloorScreen({ params }: { params: URLSearchParams }) {
  const floor = useFetch(`floor:${DATACENTER_ID}`, () => api.floor(DATACENTER_ID))
  const { analysedDeviceId, at, lookback } = readFloorAnalysis(params)
  const analysis = useFetch(`floor-rca:${analysedDeviceId}:${lookback}:${at}`, () =>
    analysedDeviceId === null ? Promise.resolve(null) : api.rootCause(analysedDeviceId, lookback, at),
  )
  const result = analysis.status === 'ok' ? analysis.data : null
  const live = useFetch(`live-loads:${DATACENTER_ID}`, () => api.liveLoads(DATACENTER_ID), {
    refreshMs: LIVE_LOADS_REFRESH_MS,
  })
  const loads = useMemo(() => (live.status === 'ok' ? loadsByDevice(live.data) : null), [live])
  const highlight = useMemo(() => (result ? abnormalRacksHighlight(result) : null), [result])
  const [selection, setSelection] = useState<FloorSelection | null>(null)
  const selected = floor.status === 'ok' && selection ? find(floor.data, selection) : null
  const close = () => setSelection(null)

  return (
    <main>
      <section className="panel">
        <div className="panel-header">
          <h2>Floor plan</h2>
          <Legend warnings={analysedDeviceId === null} />
        </div>
        {result && highlight && <AnalysisBanner analysis={result} highlight={highlight} at={at} lookback={lookback} />}
        {floor.status === 'loading' && <p className="muted">Loading…</p>}
        {floor.status === 'error' && <p className="error">{floor.error.message}</p>}
        {/* With an analysis, wait for it, so the plan opens zoomed to its racks. */}
        {floor.status === 'ok' && (analysedDeviceId === null || analysis.status !== 'loading') && (
          <FloorPlan floor={floor.data} selection={selection} onSelect={setSelection} highlight={highlight} loads={loads} />
        )}
      </section>
      {/* One panel for either kind, so it stays put as the selection changes. */}
      {selected && (
        <DetailsPanel title={selected.title} deviceId={selected.deviceId} analysable={'analysable' in selected} onClose={close}>
          {selected.details}
        </DetailsPanel>
      )}
    </main>
  )
}

function readFloorAnalysis(params: URLSearchParams) {
  return {
    analysedDeviceId: Number(params.get('analysis')) || null,
    at: params.get('at'),
    lookback: Number(params.get('lookback')) || DEFAULT_LOOKBACK_HOURS,
  }
}

function loadsByDevice(loads: DeviceLoadNow[]): LiveLoads {
  const byDevice: LiveLoads = new Map()
  for (const load of loads) byDevice.set(load.device_id, load)
  return byDevice
}

function abnormalRacksHighlight(analysis: RootCauseAnalysis): FloorHighlight {
  const racks: FloorHighlight['racks'] = new Map()
  for (const rack of analysis.racks) {
    if (rack.abnormal) racks.set(rack.rack_id, { changeKw: rack.change_kw })
  }
  return { deviceId: analysis.device_id, racks }
}

function AnalysisBanner({
  analysis,
  highlight,
  at,
  lookback,
}: {
  analysis: RootCauseAnalysis
  highlight: FloorHighlight
  at: string | null
  lookback: number
}) {
  const count = highlight.racks.size
  const racksNote =
    count > 0
      ? `${count} ${count === 1 ? 'rack' : 'racks'} above their normal range shown in red`
      : 'no rack is above its normal range'
  return (
    <div className="analysis-banner">
      <span>
        <strong>Root cause analysis of {analysis.name}</strong> · {racksNote}
      </span>
      <span className="actions">
        <a className="analysis-link" href={analysisHref(analysis.device_id, at, lookback)}>
          ← Back to analysis
        </a>
        <a className="analysis-link" href="#/floor">
          Clear
        </a>
      </span>
    </div>
  )
}

/** What the details panel shows for the selected rack or device. */
function find(floor: DatacenterFloor, selection: FloorSelection) {
  for (const suite of floor.suites) {
    if (selection.kind === 'rack') {
      const space = suite.spaces.find((s) => s.space_id === selection.spaceId)
      if (space?.rack_id != null) {
        return {
          title: space.rack_name ?? 'Rack',
          // A rack's load is metered at the rack PDU in its space.
          deviceId: space.device_id,
          details: <RackDetails rackId={space.rack_id} suiteName={suite.name} />,
        }
      }
    } else {
      const device = suite.devices.find((d) => d.device_id === selection.deviceId)
      if (device)
        return { title: device.name, deviceId: device.device_id, analysable: true, details: <DeviceDetails device={device} /> }
    }
  }
  return null
}

function PowerScreen() {
  const suites = useFetch(`suites:${DATACENTER_ID}`, () => api.suites(DATACENTER_ID))
  const nodes = useFetch(`tree:${DATACENTER_ID}`, () => api.powerTree(DATACENTER_ID), { refreshMs: 10_000 })
  const [selectedId, setSelectedId] = useState<number | null>(null)
  const selected = nodes.status === 'ok' ? nodes.data.find((n) => n.device_id === selectedId) : undefined
  const error = suites.status === 'error' ? suites.error : nodes.status === 'error' ? nodes.error : null
  return (
    <main>
      <section className="panel">
        <div className="panel-header">
          <h2>Power path</h2>
          <span className="muted">Red is over 80% of capacity · select a device to see its load</span>
        </div>
        {error && <p className="error">{error.message}</p>}
        {!error && (suites.status === 'loading' || nodes.status === 'loading') && <p className="muted">Loading…</p>}
        {suites.status === 'ok' && nodes.status === 'ok' && (
          <PowerTree nodes={nodes.data} suites={suites.data} selectedId={selectedId} onSelect={setSelectedId} />
        )}
      </section>
      {selected && (
        <DetailsPanel title={selected.name} deviceId={selected.device_id} analysable onClose={() => setSelectedId(null)}>
          <DeviceDetails device={selected} />
        </DetailsPanel>
      )}
    </main>
  )
}
