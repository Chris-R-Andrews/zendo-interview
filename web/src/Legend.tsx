export function Legend() {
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
    </div>
  )
}
