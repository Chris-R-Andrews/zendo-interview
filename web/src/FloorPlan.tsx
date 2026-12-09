import { useEffect, useMemo, useRef, useState } from 'react'
import type { Busway, DatacenterFloor, FloorDevice, FloorSpace, SuiteFloor } from './api'
import { fmtKw } from './format'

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

export type FloorSelection = { kind: 'rack'; spaceId: number } | { kind: 'device'; deviceId: number }

type Placed = FloorSpace & { x: number; y: number }
type ViewBox = { x: number; y: number; width: number; height: number }
type Point = [number, number]
type Hover = { left: number; top: number } & (
  | { kind: 'space'; space: FloorSpace; suite: string }
  | { kind: 'busway'; busway: Busway; rackCount: number; feeder: string | null }
  | { kind: 'device'; device: FloorDevice }
)

interface Props {
  floor: DatacenterFloor
  selection: FloorSelection | null
  onSelect: (selection: FloorSelection) => void
}

export function FloorPlan({ floor, selection, onSelect }: Props) {
  const [hover, setHover] = useState<Hover | null>(null)
  const { suites, bounds } = useMemo(() => layout(floor), [floor])
  const { view, zoomed, reset, svgRef, dragged } = useZoomPan(bounds)

  if (suites.every((s) => s.placed.length === 0)) return <p className="muted">No suite has placed spaces.</p>

  // A selected device lights up the cabinets it feeds (a UPS's PDUs), every
  // busway it or they feed, and every space on them.
  const selectedDeviceId = selection?.kind === 'device' ? selection.deviceId : null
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

  const at = (event: React.MouseEvent) => ({ left: event.clientX + 12, top: event.clientY + 12 })

  return (
    <div className="floor-plan" onMouseLeave={() => setHover(null)}>
      <div className="floor-controls muted">
        Click a rack, PDU or UPS for details · scroll to zoom, drag to pan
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
              if (litSpaces.has(space.space_id)) classes.push('selected')
              return (
                <g
                  key={space.space_id}
                  transform={`translate(${space.x} ${space.y}) rotate(${space.rotation ?? 0})`}
                  onClick={() => occupied && onSelect({ kind: 'rack', spaceId: space.space_id })}
                  onMouseMove={(event) => setHover({ kind: 'space', space, suite: suite.name, ...at(event) })}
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
                className={`cabinet ${device.device_type}${litDevices.has(device.device_id) ? ' selected' : ''}`}
                transform={`translate(${device.x} ${device.y}) rotate(${device.rotation ?? 0})`}
                onClick={() => onSelect({ kind: 'device', deviceId: device.device_id })}
                onMouseMove={(event) => setHover({ kind: 'device', device, ...at(event) })}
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

/** Wheel zooms about the cursor and dragging pans, both kept inside `bounds`. */
function useZoomPan(bounds: ViewBox) {
  const [view, setView] = useState(bounds)
  const viewRef = useRef(view)
  useEffect(() => {
    viewRef.current = view
  })
  const svgRef = useRef<SVGSVGElement>(null)
  const dragged = useRef(false)

  useEffect(() => {
    const svg = svgRef.current
    if (!svg) return
    const clamp = (next: ViewBox): ViewBox => {
      const width = Math.min(Math.max(next.width, bounds.width / MAX_ZOOM), bounds.width)
      const height = (width * bounds.height) / bounds.width
      return {
        width,
        height,
        x: Math.min(Math.max(next.x, bounds.x), bounds.x + bounds.width - width),
        y: Math.min(Math.max(next.y, bounds.y), bounds.y + bounds.height - height),
      }
    }
    // Registered by hand: React's onWheel is passive, so it can't stop the page scrolling.
    const onWheel = (event: WheelEvent) => {
      event.preventDefault()
      const rect = svg.getBoundingClientRect()
      const fx = (event.clientX - rect.left) / rect.width
      const fy = (event.clientY - rect.top) / rect.height
      setView((prev) => {
        const width = prev.width * Math.exp(event.deltaY * 0.0015)
        const height = (width * bounds.height) / bounds.width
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
  }, [bounds])

  return {
    view,
    zoomed: view.width < bounds.width,
    reset: () => setView(bounds),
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
    </div>
  )
}
