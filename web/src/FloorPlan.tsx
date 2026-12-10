import { useEffect, useMemo, useRef, useState } from 'react'
import type { Busway, DatacenterFloor, DeviceLoadNow, FloorDevice, FloorSpace, SuiteFloor } from './api'
import { fmtDeltaKw, fmtKw, fmtPct } from './format'

// World units are metres. A rack's footprint is its width along the row and its
// depth across it; in the rack's own frame the busway runs behind it, along +y.
const FOOTPRINT: Record<string, { width: number; depth: number }> = {
  standard: { width: 1.0, depth: 1.2 },
  shallow: { width: 1.0, depth: 0.9 },
  large: { width: 1.1, depth: 1.2 },
}
const CABINET = { width: 2.2, depth: 1.0 }
const MAX_ZOOM = 24
const BUSWAY_OFFSET = 0.95 // rack centre to busway centreline
const BUSWAY_OVERHANG = 0.6 // busway runs past the end racks by this much
const SUITE_LABEL_OFFSET = 0.8 // suite name sits this far above its hall
const PADDING = 1.0
const FOCUS_PADDING = 6.0 // metres around highlighted racks when zooming to them
const WARNING_PCT = 80 // of capacity: drawn amber; above 100%, red
const COMPACT_ASPECT = 1.5 // width over height of the compact map's view

/** Each device's load now, by device id (rack PDUs included). */
export type LiveLoads = Map<number, DeviceLoadNow>

/** The class for a device's load against its capacity, if it needs one. */
function loadClass(load: DeviceLoadNow | undefined): string | null {
  if (!load) return null
  if (load.utilization_pct > 100) return 'over-capacity'
  if (load.utilization_pct > WARNING_PCT) return 'over-warning'
  return null
}

export type FloorSelection = { kind: 'rack'; spaceId: number } | { kind: 'device'; deviceId: number }

/** Racks to pick out, from a root cause analysis: each with its load change. The
 * plan zooms to them and dims every rack that is neither one of them nor fed
 * by the analysed device. */
export interface FloorHighlight {
  deviceId: number // the analysed device: lit like a selection
  // By rack id; `note` replaces the tooltip's default "+x kW from baseline" line.
  racks: Map<number, { changeKw: number; note?: string }>
  focusRackId?: number | null // one rack picked out, e.g. the one hovered in a table
}

type Placed = FloorSpace & { x: number; y: number }
type ViewBox = { x: number; y: number; width: number; height: number }
type Point = [number, number]
type Hover = { left: number; top: number } & (
  | { kind: 'space'; space: FloorSpace; suite: string; flag: string | null; load: DeviceLoadNow | null }
  | { kind: 'busway'; busway: Busway; rackCount: number; feeder: string | null }
  | { kind: 'device'; device: FloorDevice; load: DeviceLoadNow | null }
)

interface Props {
  floor: DatacenterFloor
  selection: FloorSelection | null
  onSelect: (selection: FloorSelection) => void
  highlight?: FloorHighlight | null
  /** Live loads: racks and cabinets above 80% of capacity are marked. Not drawn
   * while an analysis is highlighted, so its racks stand out alone. */
  loads?: LiveLoads | null
  /** A small inline map: no instructions line, only the reset button. */
  compact?: boolean
}

export function FloorPlan({ floor, selection, onSelect, highlight = null, loads = null, compact = false }: Props) {
  const [hover, setHover] = useState<Hover | null>(null)
  const { suites, bounds } = useMemo(() => layout(floor), [floor])
  // The compact map is squarer than the building, so zoomed-in racks aren't a thin strip.
  const aspect = compact ? COMPACT_ASPECT : bounds.width / bounds.height
  const focus = useMemo(
    () => (highlight ? focusOn(floor, highlight, aspect) : null),
    [floor, highlight, aspect],
  )
  const { view, zoomed, reset, svgRef, dragged } = useZoomPan(bounds, aspect, focus, compact)

  if (suites.every((s) => s.placed.length === 0)) return <p className="muted">No suite has placed spaces.</p>

  // A selected device lights up the cabinets it feeds (a UPS's PDUs), every
  // busway it or they feed, and every space on them.
  const selectedDeviceId = litDeviceId(selection, highlight)
  const litDevices = new Set(
    selectedDeviceId === null
      ? []
      : [
          selectedDeviceId,
          ...floor.suites
            .flatMap((suite) => suite.devices)
            .filter((d) => d.parent_id === selectedDeviceId)
            .map((d) => d.device_id),
        ],
  )
  const litSpaces = new Set(
    selection?.kind === 'rack'
      ? [selection.spaceId]
      : floor.suites
          .flatMap((suite) => suite.busways)
          .filter((b) => litDevices.has(b.device_id))
          .flatMap((b) => b.space_ids),
  )

  const warnings = highlight ? null : loads

  const at = (event: React.MouseEvent) => ({ left: event.clientX + 12, top: event.clientY + 12 })

  return (
    <div className={`floor-plan${compact ? ' compact' : ''}`} onMouseLeave={() => setHover(null)}>
      <div className="floor-controls muted">
        {compact ? 'Scroll to zoom, drag to pan' : 'Click a rack, PDU or UPS for details · scroll to zoom, drag to pan'}
        {zoomed && <button onClick={reset}>Reset view</button>}
      </div>
      <svg
        ref={svgRef}
        viewBox={`${view.x} ${view.y} ${view.width} ${view.height}`}
        role="img"
        aria-label="Datacenter floor plan: every suite with its busways and power cabinets"
        // A drag that pans shouldn't also select whatever it started on.
        onClickCapture={(event) => dragged.current && event.stopPropagation()}
      >
        {floor.perimeter && (
          <polygon className="building" points={floor.perimeter.map((p) => p.join(',')).join(' ')} />
        )}
        {suites.map(({ suite, placed, busways, rowLabels }) => (
          <g key={suite.suite_id} transform={`translate(${suite.origin_x} ${suite.origin_y})`}>
            {suite.perimeter && (
              <polygon className="perimeter" points={suite.perimeter.map((p) => p.join(',')).join(' ')} />
            )}
            <text className="suite-label" x={0} y={-SUITE_LABEL_OFFSET}>
              {suite.name}
            </text>
            {rowLabels.map((label) => (
              <text key={label.row} x={label.x} y={label.y} className="row-label">
                {label.row}
              </text>
            ))}
            {busways.map(({ busway, from, to, rackCount }) => (
              <g
                key={`${busway.device_id}:${busway.row}`}
                onClick={() => onSelect({ kind: 'device', deviceId: busway.device_id })}
                onMouseMove={(event) =>
                  setHover({
                    kind: 'busway',
                    busway,
                    rackCount,
                    feeder: suite.devices.find((d) => d.device_id === busway.device_id)?.name ?? null,
                    ...at(event),
                  })
                }
              >
                <line className="busway-hit" x1={from[0]} y1={from[1]} x2={to[0]} y2={to[1]} />
                <line
                  className={litDevices.has(busway.device_id) ? 'busway selected' : 'busway'}
                  x1={from[0]}
                  y1={from[1]}
                  x2={to[0]}
                  y2={to[1]}
                />
              </g>
            ))}
            {placed.map((space) => {
              const { width, depth } = FOOTPRINT[space.size] ?? FOOTPRINT.standard
              const occupied = space.rack_id !== null
              const classes = ['space', occupied ? 'occupied' : 'empty']
              const highlighted = space.rack_id !== null ? highlight?.racks.get(space.rack_id) : undefined
              const load = space.rack_id !== null ? loads?.get(space.device_id) : undefined
              const warning = space.rack_id !== null ? loadClass(warnings?.get(space.device_id)) : null
              if (warning) classes.push(warning)
              if (space.rack_id !== null && space.rack_id === highlight?.focusRackId) classes.push('focused')
              if (highlighted) classes.push('contributor')
              else if (litSpaces.has(space.space_id)) classes.push('selected')
              else if (highlight) classes.push('dimmed')
              return (
                <g
                  key={space.space_id}
                  transform={`translate(${space.x} ${space.y}) rotate(${space.rotation ?? 0})`}
                  onClick={() => occupied && onSelect({ kind: 'rack', spaceId: space.space_id })}
                  onMouseMove={(event) =>
                    setHover({
                      kind: 'space',
                      space,
                      suite: suite.name,
                      flag: highlighted ? highlightNote(highlighted) : null,
                      load: load ?? null,
                      ...at(event),
                    })
                  }
                >
                  {occupied && (
                    <>
                      <line className="tap-off" x1={0} y1={depth / 2} x2={0} y2={BUSWAY_OFFSET} />
                      <circle className="tap-off-box" cx={0} cy={BUSWAY_OFFSET} r={0.12} />
                    </>
                  )}
                  <rect
                    className={classes.join(' ')}
                    x={-width / 2}
                    y={-depth / 2}
                    width={width}
                    height={depth}
                    rx={0.08}
                  />
                </g>
              )
            })}
            {suite.devices.map((device) => (
              <g
                key={device.device_id}
                className={[
                  'cabinet',
                  device.device_type,
                  litDevices.has(device.device_id) && 'selected',
                  loadClass(warnings?.get(device.device_id)),
                ]
                  .filter(Boolean)
                  .join(' ')}
                transform={`translate(${device.x} ${device.y}) rotate(${device.rotation ?? 0})`}
                onClick={() => onSelect({ kind: 'device', deviceId: device.device_id })}
                onMouseMove={(event) =>
                  setHover({ kind: 'device', device, load: loads?.get(device.device_id) ?? null, ...at(event) })
                }
              >
                <rect
                  x={-CABINET.width / 2}
                  y={-CABINET.depth / 2}
                  width={CABINET.width}
                  height={CABINET.depth}
                  rx={0.06}
                />
                <text className="cabinet-label" y={0.1}>
                  {device.name}
                </text>
              </g>
            ))}
          </g>
        ))}
      </svg>
      {hover && <Tooltip hover={hover} />}
    </div>
  )
}

/** Every suite laid out in its own frame, and the building's bounds. */
function layout(floor: DatacenterFloor) {
  const suites = floor.suites.map(layoutSuite)
  // Without a building outline, frame whatever the suites hold.
  const points: Point[] =
    floor.perimeter ??
    suites.flatMap(({ suite, placed }) =>
      [
        ...(suite.perimeter ?? []),
        ...placed.map((s): Point => [s.x, s.y]),
        ...suite.devices.map((d): Point => [d.x, d.y]),
      ].map(([x, y]): Point => [x + suite.origin_x, y + suite.origin_y]),
    )
  const xs = points.map((p) => p[0])
  const ys = points.map((p) => p[1])
  const minX = Math.min(...xs) - PADDING
  const minY = Math.min(...ys) - PADDING
  const bounds: ViewBox = {
    x: minX,
    y: minY,
    width: Math.max(...xs) - minX + PADDING,
    height: Math.max(...ys) - minY + PADDING,
  }
  return { suites, bounds }
}

function layoutSuite(suite: SuiteFloor) {
  const placed = suite.spaces.filter((s): s is Placed => s.x !== null && s.y !== null)
  const byId = new Map(placed.map((s) => [s.space_id, s]))

  // Each busway is the line through its spaces' tap-off points, overhanging the ends.
  const busways = suite.busways.flatMap((busway) => {
    const members = busway.space_ids.flatMap((id) => byId.get(id) ?? [])
    if (members.length === 0) return []
    members.sort((a, b) => a.position - b.position)
    const first = tapPoint(members[0])
    const last = tapPoint(members[members.length - 1])
    const length = Math.hypot(last[0] - first[0], last[1] - first[1])
    const [ux, uy] = length > 0 ? [(last[0] - first[0]) / length, (last[1] - first[1]) / length] : [0, 1]
    const from: Point = [first[0] - ux * BUSWAY_OVERHANG, first[1] - uy * BUSWAY_OVERHANG]
    const to: Point = [last[0] + ux * BUSWAY_OVERHANG, last[1] + uy * BUSWAY_OVERHANG]
    const rackCount = members.filter((s) => s.rack_id !== null).length
    return [{ busway, from, to, rackCount }]
  })

  const byRow = new Map<string, Placed[]>()
  for (const space of placed) byRow.set(space.row, [...(byRow.get(space.row) ?? []), space])
  const rowLabels = [...byRow].map(([row, members]) => ({
    row,
    x: members.reduce((sum, s) => sum + s.x, 0) / members.length,
    y: Math.min(...members.map((s) => s.y)) - 1.0,
  }))

  return { suite, placed, busways, rowLabels }
}

/** The device whose busways are lit: the selected one, or with nothing
 * selected, the analysed one. */
function litDeviceId(selection: FloorSelection | null, highlight: FloorHighlight | null): number | null {
  if (selection?.kind === 'device') return selection.deviceId
  if (selection === null) return highlight?.deviceId ?? null
  return null
}

function highlightNote(highlighted: { changeKw: number; note?: string }) {
  return highlighted.note ?? `${fmtDeltaKw(highlighted.changeKw)} from baseline · above normal range`
}

/** A view of the highlighted racks with some floor around them; with none
 * highlighted, of every space the device feeds. Null when none is placed. */
function focusOn(floor: DatacenterFloor, highlight: FloorHighlight, aspect: number): ViewBox | null {
  const fedSpaces = highlight.racks.size > 0 ? null : spacesFedBy(floor, highlight.deviceId)
  const isInFocus = (space: FloorSpace) =>
    fedSpaces ? fedSpaces.has(space.space_id) : space.rack_id !== null && highlight.racks.has(space.rack_id)

  const points: Point[] = []
  for (const suite of floor.suites) {
    for (const space of suite.spaces) {
      if (isInFocus(space) && space.x !== null && space.y !== null) {
        points.push([space.x + suite.origin_x, space.y + suite.origin_y])
      }
    }
  }
  return points.length > 0 ? viewAround(points, aspect) : null
}

function viewAround(points: Point[], aspect: number): ViewBox {
  const xs = points.map(([x]) => x)
  const ys = points.map(([, y]) => y)
  const spanX = Math.max(...xs) - Math.min(...xs) + 2 * FOCUS_PADDING
  const spanY = Math.max(...ys) - Math.min(...ys) + 2 * FOCUS_PADDING
  const width = Math.max(spanX, spanY * aspect)
  const height = width / aspect
  const centreX = (Math.max(...xs) + Math.min(...xs)) / 2
  const centreY = (Math.max(...ys) + Math.min(...ys)) / 2
  return { x: centreX - width / 2, y: centreY - height / 2, width, height }
}

/** Every space on a busway fed by the device or by the cabinets it feeds. */
function spacesFedBy(floor: DatacenterFloor, deviceId: number): Set<number> {
  const feeders = new Set([deviceId])
  for (const suite of floor.suites) {
    for (const device of suite.devices) {
      if (device.parent_id === deviceId) feeders.add(device.device_id)
    }
  }
  const spaces = new Set<number>()
  for (const suite of floor.suites) {
    for (const busway of suite.busways) {
      if (feeders.has(busway.device_id)) busway.space_ids.forEach((spaceId) => spaces.add(spaceId))
    }
  }
  return spaces
}

function sameView(a: ViewBox, b: ViewBox) {
  const close = (p: number, q: number) => Math.abs(p - q) < 1e-6
  return close(a.width, b.width) && close(a.x, b.x) && close(a.y, b.y)
}

/** Keep a view inside `bounds`, at the given aspect ratio and zoom limits. */
function clampView(next: ViewBox, bounds: ViewBox, aspect: number): ViewBox {
  const widest = Math.min(bounds.width, bounds.height * aspect)
  const width = Math.min(Math.max(next.width, widest / MAX_ZOOM), widest)
  const height = width / aspect
  return {
    width,
    height,
    x: Math.min(Math.max(next.x, bounds.x), bounds.x + bounds.width - width),
    y: Math.min(Math.max(next.y, bounds.y), bounds.y + bounds.height - height),
  }
}

/** Wheel zooms about the cursor and dragging pans, both kept inside `bounds`.
 * Starts at `focus` when given, else the whole building. Reset returns to the
 * whole building, or with `resetToFocus`, to where it started. */
function useZoomPan(bounds: ViewBox, aspect: number, focus: ViewBox | null = null, resetToFocus = false) {
  const initial = focus ?? bounds
  const [view, setView] = useState(() => clampView(initial, bounds, aspect))
  const viewRef = useRef(view)
  useEffect(() => {
    viewRef.current = view
  })
  const svgRef = useRef<SVGSVGElement>(null)
  const dragged = useRef(false)

  useEffect(() => {
    const svg = svgRef.current
    if (!svg) return
    const clamp = (next: ViewBox) => clampView(next, bounds, aspect)
    // Registered by hand: React's onWheel is passive, so it can't stop the page scrolling.
    const onWheel = (event: WheelEvent) => {
      event.preventDefault()
      const rect = svg.getBoundingClientRect()
      const fx = (event.clientX - rect.left) / rect.width
      const fy = (event.clientY - rect.top) / rect.height
      setView((prev) => {
        const width = prev.width * Math.exp(event.deltaY * 0.0015)
        const height = width / aspect
        return clamp({
          width,
          height,
          x: prev.x + fx * prev.width - fx * width,
          y: prev.y + fy * prev.height - fy * height,
        })
      })
    }
    let start: { x: number; y: number; view: ViewBox } | null = null
    const onDown = (event: PointerEvent) => {
      start = { x: event.clientX, y: event.clientY, view: viewRef.current }
      dragged.current = false
    }
    const onMove = (event: PointerEvent) => {
      if (!start) return
      const dx = event.clientX - start.x
      const dy = event.clientY - start.y
      if (!dragged.current && Math.hypot(dx, dy) < 4) return
      dragged.current = true
      const scale = start.view.width / svg.getBoundingClientRect().width
      setView(clamp({ ...start.view, x: start.view.x - dx * scale, y: start.view.y - dy * scale }))
    }
    const onUp = () => {
      start = null
    }
    svg.addEventListener('wheel', onWheel, { passive: false })
    svg.addEventListener('pointerdown', onDown)
    window.addEventListener('pointermove', onMove)
    window.addEventListener('pointerup', onUp)
    return () => {
      svg.removeEventListener('wheel', onWheel)
      svg.removeEventListener('pointerdown', onDown)
      window.removeEventListener('pointermove', onMove)
      window.removeEventListener('pointerup', onUp)
    }
  }, [bounds, aspect])

  const home = clampView(resetToFocus ? initial : bounds, bounds, aspect)
  return {
    view,
    zoomed: !sameView(view, home),
    reset: () => setView(home),
    svgRef,
    dragged,
  }
}

/** Where a space's tap-off meets the busway, in world coordinates. */
function tapPoint(space: Placed): Point {
  const theta = ((space.rotation ?? 0) * Math.PI) / 180
  return [space.x - BUSWAY_OFFSET * Math.sin(theta), space.y + BUSWAY_OFFSET * Math.cos(theta)]
}

function Tooltip({ hover }: { hover: Hover }) {
  const style = { left: hover.left, top: hover.top }
  if (hover.kind === 'busway') {
    return (
      <div className="tooltip" style={style}>
        <strong>Busway · row {hover.busway.row}</strong>
        {hover.feeder && <div>Fed by {hover.feeder}</div>}
        <div className="muted">{hover.rackCount} racks connected</div>
      </div>
    )
  }
  if (hover.kind === 'device') {
    return (
      <div className="tooltip" style={style}>
        <strong>{hover.device.name}</strong>
        <div className="muted">
          {hover.device.device_type.toUpperCase()} · {fmtKw(hover.device.capacity_limit_kw)}
        </div>
        <LoadLine load={hover.load} />
      </div>
    )
  }
  const { space } = hover
  return (
    <div className="tooltip" style={style}>
      <strong>{space.rack_name ?? 'Empty space'}</strong>
      <div className="muted">
        {hover.suite} · row {space.row} · position {space.position}
      </div>
      {space.rack_id !== null && <div>{space.client_name ?? 'Unassigned'}</div>}
      {space.rack_id !== null && <LoadLine load={hover.load} />}
      {hover.flag !== null && <div className="tooltip-alert">{hover.flag}</div>}
    </div>
  )
}

/** Load now and share of capacity, flagged when above 80% or above capacity. */
function LoadLine({ load }: { load: DeviceLoadNow | null }) {
  if (!load) return null
  const level = loadClass(load)
  return (
    <div className={level ? `tooltip-${level}` : undefined}>
      {fmtKw(load.load_kw)} now · {fmtPct(load.utilization_pct)} of capacity
      {level === 'over-capacity' ? ' · above capacity' : level === 'over-warning' ? ' · above 80%' : ''}
    </div>
  )
}
