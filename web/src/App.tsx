import { useEffect, useState } from 'react'
import { api, type DatacenterFloor } from './api'
import { DetailsPanel } from './DetailsPanel'
import { DeviceDetails } from './DeviceDetails'
import { FloorPlan, type FloorSelection } from './FloorPlan'
import { Legend } from './Legend'
import { PowerTree } from './PowerTree'
import { RackDetails } from './RackDetails'
import { RootCauseScreen } from './RootCauseScreen'
import { useFetch } from './useFetch'

const DATACENTER_ID = 1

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
      {screen === 'floor' && <FloorScreen />}
      {screen === 'power' && <PowerScreen />}
      {screen === 'analysis' && <RootCauseScreen datacenterId={DATACENTER_ID} params={params} />}
    </div>
  )
}

function FloorScreen() {
  const floor = useFetch(`floor:${DATACENTER_ID}`, () => api.floor(DATACENTER_ID))
  const [selection, setSelection] = useState<FloorSelection | null>(null)
  const selected = floor.status === 'ok' && selection ? find(floor.data, selection) : null
  const close = () => setSelection(null)

  return (
    <main>
      <section className="panel">
        <div className="panel-header">
          <h2>Floor plan</h2>
          <Legend />
        </div>
        {floor.status === 'loading' && <p className="muted">Loading…</p>}
        {floor.status === 'error' && <p className="error">{floor.error.message}</p>}
        {floor.status === 'ok' && <FloorPlan floor={floor.data} selection={selection} onSelect={setSelection} />}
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
