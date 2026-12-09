/** The floor plan's key. Load warnings are listed only while they are drawn. */
export function Legend({ warnings = true }: { warnings?: boolean }) {
  return (
    <div className="legend">
      <span className="legend-item">
        <span className="swatch rack" />
        Occupied
      </span>
      <span className="legend-item">
        <span className="swatch empty" />
        Empty space
      </span>
      <span className="legend-item">
        <span className="swatch busway" />
        Busway
      </span>
      <span className="legend-item">
        <span className="swatch cabinet" />
        PDU
      </span>
      <span className="legend-item">
        <span className="swatch cabinet ups" />
        UPS
      </span>
      {warnings && (
        <>
          <span className="legend-item">
            <span className="swatch over-warning" />
            Above 80%
          </span>
          <span className="legend-item">
            <span className="swatch over-capacity" />
            Above capacity
          </span>
        </>
      )}
    </div>
  )
}
