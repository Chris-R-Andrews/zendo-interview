import { useMemo, useState } from 'react'
import { AnalysisChart } from './AnalysisChart'
import { api, type DatacenterFloor, type DeviceAlert, type RootCauseAnalysis } from './api'
import { HOT_RACK_PCT, hasRise, pickedRacks, shownRacks } from './analysisRacks'
import { Breakdown } from './Breakdown'
import { AlertList, DevicePicker } from './DeviceList'
import { Findings } from './Findings'
import { FloorPlan, type FloorHighlight, type FloorSelection } from './FloorPlan'
import { deviceTypeLabel, fmtKw, fmtPct, fmtUtcTimestamp } from './format'
import { floorAnalysisHref } from './links'
import { RackTable, type RackFocus } from './RackTable'
import { useFetch, type FetchState } from './useFetch'

const ANALYSIS_REFRESH_MS = 60_000
const LOOKBACKS = [3, 6, 12, 24]
const DEFAULT_LOOKBACK = 6
const LONGEST_LOOKBACK = LOOKBACKS[LOOKBACKS.length - 1]

/** The device, time and lookback being analysed. Stored in the URL, e.g. #/analysis?device=…&at=…&lookback=… */
interface Selection {
  deviceId: number | null
  at: string | null // naive UTC ISO, as the API speaks it; null for now
  lookback: number
}

type SelectionChange = (change: Partial<Selection>) => void

function readSelection(params: URLSearchParams): Selection {
  const device = Number(params.get('device'))
  const lookback = Number(params.get('lookback'))
  return {
    deviceId: Number.isInteger(device) && device > 0 ? device : null,
    at: params.get('at'),
    lookback: LOOKBACKS.includes(lookback) ? lookback : DEFAULT_LOOKBACK,
  }
}

function showSelection(selection: Selection) {
  const params = new URLSearchParams()
  if (selection.deviceId !== null) params.set('device', String(selection.deviceId))
  if (selection.at) params.set('at', selection.at)
  if (selection.lookback !== DEFAULT_LOOKBACK) params.set('lookback', String(selection.lookback))
  window.location.hash = `#/analysis${params.size ? `?${params}` : ''}`
}

/** A date in the format the API expects: UTC, to the minute, without a time zone. */
const toApiTime = (date: Date) => date.toISOString().slice(0, 16)

/** The time to analyse for an alert: now if the device is still over, otherwise when it peaked. */
const analysisTimeFor = (alert: DeviceAlert) => (alert.over_now ? null : alert.peak_at.slice(0, 16))

export function RootCauseScreen({ datacenterId, params }: { datacenterId: number; params: URLSearchParams }) {
  const selection = readSelection(params)
  const change: SelectionChange = (changes) => showSelection({ ...selection, ...changes })
  const floor = useFetch(`floor:${datacenterId}`, () => api.floor(datacenterId))

  return (
    <main className="rca">
      <aside className="panel rca-devices">
        <AlertList
          datacenterId={datacenterId}
          selectedId={selection.deviceId}
          onSelect={(alert) => change({ deviceId: alert.device_id, at: analysisTimeFor(alert) })}
        />
        <DevicePicker
          datacenterId={datacenterId}
          selectedId={selection.deviceId}
          onSelect={(deviceId) => change({ deviceId, at: null })}
        />
      </aside>
      <section className="rca-main">
        {selection.deviceId === null ? (
          <NothingSelected />
        ) : (
          <Analysis
            key={selection.deviceId}
            deviceId={selection.deviceId}
            at={selection.at}
            lookback={selection.lookback}
            floor={floor}
            onChange={change}
          />
        )}
      </section>
    </main>
  )
}

function NothingSelected() {
  return (
    <div className="panel">
      <h2>Root cause analysis</h2>
      <p className="muted">
        Select a device to identify when its load increased and which racks, tenants and downstream devices the
        increase is attributable to.
      </p>
    </div>
  )
}

function Analysis({
  deviceId,
  at,
  lookback,
  floor,
  onChange,
}: {
  deviceId: number
  at: string | null
  lookback: number
  floor: FetchState<DatacenterFloor>
  onChange: SelectionChange
}) {
  const analysis = useFetch(`rca:${deviceId}:${lookback}:${at ?? 'now'}`, () => api.rootCause(deviceId, lookback, at), {
    refreshMs: at ? undefined : ANALYSIS_REFRESH_MS,
  })
  const loaded = analysis.status === 'ok' ? analysis.data : null
  const [showAllRacks, setShowAllRacks] = useState(false)
  const rackFocus = useRackFocus()

  if (analysis.status === 'loading') return <Message text="Analysing…" />
  if (analysis.status === 'error') {
    const notFound = analysis.error.message.startsWith('404')
    return <Message text={notFound ? `No power device with id ${deviceId}.` : analysis.error.message} error />
  }
  if (!loaded) return null

  const selectRackOnMap = (selected: FloorSelection) => {
    const rack = analysedRackAt(selected, floor, loaded)
    if (!rack) return
    rackFocus.togglePin(rack.rack_id)
    if (!shownRacks(loaded, showAllRacks).includes(rack)) setShowAllRacks(true)
  }
  const rose = hasRise(loaded)

  return (
    <>
      <AnalysisHeader analysis={loaded} at={at} lookback={lookback} onChange={onChange} />
      <div className="rca-body">
        <div className="rca-column">
          <RackTable analysis={loaded} showAll={showAllRacks} onShowAll={setShowAllRacks} focus={rackFocus} />
          <div className="rca-groups">
            <Breakdown title={`${rose ? 'Contribution' : 'Load'} by tenant`} groups={loaded.by_tenant} rose={rose} />
            {loaded.downstream_kind && (
              <Breakdown
                title={`${rose ? 'Contribution' : 'Load'} by ${loaded.downstream_kind}`}
                groups={loaded.by_downstream}
                rose={rose}
              />
            )}
          </div>
        </div>
        <div className="rca-column">
          <FloorMapPanel
            analysis={loaded}
            floor={floor}
            at={at}
            lookback={lookback}
            focusedRackId={rackFocus.focusedRackId}
            onSelect={selectRackOnMap}
          />
          <LoadChartPanel analysis={loaded} onSelectTime={(time) => onChange({ at: toApiTime(time) })} />
        </div>
      </div>
    </>
  )
}

function useRackFocus(): RackFocus {
  const [hoveredRackId, setHoveredRackId] = useState<number | null>(null)
  const [pinnedRackId, setPinnedRackId] = useState<number | null>(null)
  return {
    focusedRackId: hoveredRackId ?? pinnedRackId,
    pinnedRackId,
    hover: setHoveredRackId,
    togglePin: (rackId) => setPinnedRackId(rackId === pinnedRackId ? null : rackId),
  }
}

/** The rack in the analysis that was clicked on the map, or null if the click
 * was on something else. */
function analysedRackAt(selected: FloorSelection, floor: FetchState<DatacenterFloor>, analysis: RootCauseAnalysis) {
  if (selected.kind !== 'rack' || floor.status !== 'ok') return null
  for (const suite of floor.data.suites) {
    const space = suite.spaces.find((candidate) => candidate.space_id === selected.spaceId)
    if (space) return analysis.racks.find((rack) => rack.rack_id === space.rack_id) ?? null
  }
  return null
}

function Message({ text, error = false }: { text: string; error?: boolean }) {
  return (
    <div className="panel">
      <p className={error ? 'error' : 'muted'}>{text}</p>
    </div>
  )
}

function AnalysisHeader({
  analysis,
  at,
  lookback,
  onChange,
}: {
  analysis: RootCauseAnalysis
  at: string | null
  lookback: number
  onChange: SelectionChange
}) {
  const live = at === null
  return (
    <div className="panel">
      <div className="panel-header">
        <div>
          <h2>{analysis.name}</h2>
          <span className="muted">
            {deviceTypeLabel(analysis.device_type)} · capacity {fmtKw(analysis.capacity_limit_kw)}
          </span>
        </div>
        <div className="rca-controls">
          <span className="muted">
            {live ? 'Live, as of' : 'Analysed at'} {fmtUtcTimestamp(analysis.analysed_at)} UTC
          </span>
          {!live && (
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
      <Findings analysis={analysis} live={live} />
      <p className="rca-summary">{analysis.summary}</p>
      {!hasRise(analysis) && lookback < LONGEST_LOOKBACK && (
        <p className="muted rca-hint">
          Nothing rose in this window.{' '}
          <button className="link-button" onClick={() => onChange({ lookback: LONGEST_LOOKBACK })}>
            Search the last {LONGEST_LOOKBACK} h
          </button>{' '}
          for an earlier rise.
        </p>
      )}
    </div>
  )
}

function FloorMapPanel({
  analysis,
  floor,
  at,
  lookback,
  focusedRackId,
  onSelect,
}: {
  analysis: RootCauseAnalysis
  floor: FetchState<DatacenterFloor>
  at: string | null
  lookback: number
  focusedRackId: number | null
  onSelect: (selected: FloorSelection) => void
}) {
  const highlight = useMemo(() => floorHighlight(analysis), [analysis])
  const rose = hasRise(analysis)
  const fullPlanHref = floorAnalysisHref(analysis.device_id, at, lookback === DEFAULT_LOOKBACK ? null : lookback)
  return (
    <div className="panel rca-map">
      <div className="panel-header">
        <h3>On the floor</h3>
        <a className="analysis-link" href={fullPlanHref}>
          Open floor plan →
        </a>
      </div>
      {floor.status === 'error' && <p className="error">{floor.error.message}</p>}
      {floor.status === 'loading' && <p className="muted">Loading…</p>}
      {floor.status === 'ok' && (
        <FloorPlan
          key={`${at}:${lookback}`} // a new time or window zooms afresh
          floor={floor.data}
          selection={null}
          onSelect={onSelect}
          highlight={{ ...highlight, focusRackId: focusedRackId }}
          compact
        />
      )}
      <p className="muted chart-legend">
        <span className="legend-swatch picked" /> {rose ? 'Above normal range' : `Above ${HOT_RACK_PCT}% of own rating`}
        <span className="legend-swatch fed" /> Fed by {analysis.name}
      </p>
    </div>
  )
}

function floorHighlight(analysis: RootCauseAnalysis): FloorHighlight {
  const rose = hasRise(analysis)
  const racks: FloorHighlight['racks'] = new Map()
  for (const rack of pickedRacks(analysis)) {
    const note = rose ? undefined : `${fmtPct(rack.current_pct_of_capacity)} of its own rating`
    racks.set(rack.rack_id, { changeKw: rack.change_kw, note })
  }
  return { deviceId: analysis.device_id, racks }
}

function LoadChartPanel({
  analysis,
  onSelectTime,
}: {
  analysis: RootCauseAnalysis
  onSelectTime: (time: Date) => void
}) {
  const baseline = `${fmtUtcTimestamp(analysis.baseline_start)}–${fmtUtcTimestamp(analysis.baseline_end)}`
  const current = `${fmtUtcTimestamp(analysis.current_start)}–${fmtUtcTimestamp(analysis.analysed_at)}`
  return (
    <div className="panel">
      <div className="panel-header">
        <h3>Load</h3>
        <span className="muted">
          Baseline {baseline} · current {current} UTC
        </span>
      </div>
      <div className="rca-chart">
        <AnalysisChart analysis={analysis} onSelectTime={onSelectTime} />
      </div>
      <p className="muted chart-legend">
        <span className="legend-swatch baseline" /> Baseline
        <span className="legend-swatch current" /> Current
        <span className="legend-swatch step" /> Change point · select a point to analyse that time
      </p>
    </div>
  )
}
