import { useRef, useState, type ReactNode } from 'react'
import { DeviceChart } from './DeviceChart'
import { LiveLoad } from './LiveLoad'
import { analysisHref } from './links'

const DEFAULT_HEIGHT = 380
const MIN_HEIGHT = 220
const TOP_CLEARANCE = 48 // the sheet never grows closer than this to the top of the screen

// The height the sheet was last dragged to, so it reopens at that size.
let lastHeight = DEFAULT_HEIGHT

interface Props {
  title: string
  /** The device whose load is charted: for a rack, the rack PDU in its space. */
  deviceId: number
  onClose: () => void
  /** Offer root cause analysis of the device (PDUs, UPSs and the MSB). */
  analysable?: boolean
  /** The selection's metadata, as a <dl>. */
  children: ReactNode
}

/** A sheet pinned to the bottom of the screen, over the page, for a selected rack
 * or device: its metadata beside its load over time. Drag its top edge to resize. */
export function DetailsPanel({ title, deviceId, onClose, analysable = false, children }: Props) {
  const [height, setHeight] = useState(lastHeight)
  const drag = useRef<{ y: number; height: number } | null>(null)

  const resize = (next: number) => {
    lastHeight = Math.min(Math.max(next, MIN_HEIGHT), window.innerHeight - TOP_CLEARANCE)
    setHeight(lastHeight)
  }

  return (
    <>
      {/* Scroll room, so the sheet never hides the bottom of the page for good. */}
      <div aria-hidden style={{ height }} />
      <section className="sheet" aria-label={`${title} details`} style={{ height }}>
        <div
          className="sheet-handle"
          role="separator"
          aria-orientation="horizontal"
          aria-label="Resize details"
          onPointerDown={(event) => {
            drag.current = { y: event.clientY, height }
            event.currentTarget.setPointerCapture(event.pointerId)
          }}
          onPointerMove={(event) => drag.current && resize(drag.current.height + drag.current.y - event.clientY)}
          onPointerUp={() => {
            drag.current = null
          }}
        />
        <div className="sheet-content">
          <div className="panel-header">
            <div className="sheet-title">
              <h2>{title}</h2>
              {analysable && (
                <a className="analysis-link" href={analysisHref(deviceId)}>
                  Root cause analysis →
                </a>
              )}
            </div>
            <button className="close" aria-label="Close details" onClick={onClose}>
              ×
            </button>
          </div>
          <div className="details-body">
            <div className="details">
              <LiveLoad deviceId={deviceId} />
              {children}
            </div>
            <div className="details-chart">
              <DeviceChart key={deviceId} deviceId={deviceId} />
            </div>
          </div>
        </div>
      </section>
    </>
  )
}
