import { useState } from 'react'
import type { PowerNode, Suite } from './api'
import { fmtKw } from './format'

// Top-down: the root (MSB), a bus beneath it, then one column per suite. Each
// column lists the root's children in that suite (the UPSs), with every level
// below indented under its parent and hanging off the parent's trunk.
const CARD = { width: 168, height: 44 }
const INDENT = 28 // card x per level, and from the column's left edge
const TRUNK_INSET = 12 // a trunk's x, from its parent card's left edge
const COLUMN_GAP = 32
const ROW_PITCH = 56
const ROOT_Y = 0
const BUS_Y = CARD.height + 28
const HEADER_Y = BUS_Y + 30
const FIRST_CARD_Y = HEADER_Y + 16
const TOGGLE_WIDTH = 40 // hit area at a card's right end

type Row = { node: PowerNode; depth: number; hasChildren: boolean }

interface Props {
  nodes: PowerNode[]
  suites: Suite[]
  selectedId: number | null
  onSelect: (deviceId: number) => void
}

export function PowerTree({ nodes, suites, selectedId, onSelect }: Props) {
  // UPSs start collapsed, so the path opens at a glance: the MSB and what it feeds.
  const [collapsed, setCollapsed] = useState<ReadonlySet<number>>(
    () => new Set(nodes.filter((n) => n.device_type === 'ups').map((n) => n.device_id)),
  )
  const toggle = (deviceId: number) =>
    setCollapsed((prev) => {
      const next = new Set(prev)
      if (!next.delete(deviceId)) next.add(deviceId)
      return next
    })

  const root = nodes.find((n) => n.parent_id === null)
  if (!root) return <p className="muted">No power devices.</p>

  const childrenOf = new Map<number, PowerNode[]>()
  for (const node of nodes) {
    if (node.parent_id !== null) childrenOf.set(node.parent_id, [...(childrenOf.get(node.parent_id) ?? []), node])
  }
  for (const children of childrenOf.values()) children.sort((a, b) => a.name.localeCompare(b.name))

  // The rows a column shows: each node, then its children unless it's collapsed.
  const rowsUnder = (top: PowerNode[]): Row[] => {
    const rows: Row[] = []
    const visit = (node: PowerNode, depth: number) => {
      const children = childrenOf.get(node.device_id) ?? []
      rows.push({ node, depth, hasChildren: children.length > 0 })
      if (!collapsed.has(node.device_id)) children.forEach((child) => visit(child, depth + 1))
    }
    top.forEach((node) => visit(node, 0))
    return rows
  }

  const top = childrenOf.get(root.device_id) ?? []
  const groups = suites.map((suite) => ({ label: suite.name, top: top.filter((n) => n.suite_id === suite.id) }))
  const unassigned = top.filter((n) => !suites.some((s) => s.id === n.suite_id))
  if (unassigned.length > 0) groups.push({ label: 'Datacenter-wide', top: unassigned })
  const columns = collapsed.has(root.device_id)
    ? []
    : groups.filter((g) => g.top.length > 0).map((g) => ({ label: g.label, rows: rowsUnder(g.top) }))

  const deepest = Math.max(0, ...columns.flatMap((c) => c.rows.map((r) => r.depth)))
  const columnWidth = INDENT * (deepest + 1) + CARD.width + COLUMN_GAP
  const width = Math.max(columns.length * columnWidth - COLUMN_GAP, CARD.width)
  const tallest = Math.max(0, ...columns.map((c) => c.rows.length))
  const height = columns.length > 0 ? FIRST_CARD_Y + tallest * ROW_PITCH : CARD.height
  const rootX = width / 2 - CARD.width / 2
  const cardX = (col: number, depth: number) => col * columnWidth + INDENT * (depth + 1)
  const cardY = (row: number) => FIRST_CARD_Y + row * ROW_PITCH
  const midY = (row: number) => cardY(row) + CARD.height / 2

  return (
    <div className="power-tree">
      <svg width={width} height={height} role="img" aria-label="Power path: MSB, UPSs and the PDUs they feed">
        <g className="connector">
          {columns.length > 0 && (
            <>
              <line x1={width / 2} y1={ROOT_Y + CARD.height} x2={width / 2} y2={BUS_Y} />
              <line
                x1={cardX(0, -1) + TRUNK_INSET}
                y1={BUS_Y}
                x2={cardX(columns.length - 1, -1) + TRUNK_INSET}
                y2={BUS_Y}
              />
            </>
          )}
          {columns.map((column, col) => (
            <g key={column.label}>
              {column.rows.map((row, i) => {
                // The trunk this row hangs off: its parent's, or the column's from the bus.
                const parent = column.rows.findLastIndex((r, j) => j < i && r.depth === row.depth - 1)
                const trunkX = cardX(col, row.depth - 1) + TRUNK_INSET
                const trunkTop = parent === -1 ? BUS_Y : cardY(parent) + CARD.height
                return (
                  <g key={row.node.device_id}>
                    <line x1={trunkX} y1={trunkTop} x2={trunkX} y2={midY(i)} />
                    <line x1={trunkX} y1={midY(i)} x2={cardX(col, row.depth)} y2={midY(i)} />
                  </g>
                )
              })}
            </g>
          ))}
        </g>
        <Card
          node={root}
          x={rootX}
          y={ROOT_Y}
          selected={root.device_id === selectedId}
          collapsed={childrenOf.has(root.device_id) ? collapsed.has(root.device_id) : undefined}
          onSelect={onSelect}
          onToggle={toggle}
        />
        {columns.map((column, col) => (
          <g key={column.label}>
            <text className="column-label" x={cardX(col, 0)} y={HEADER_Y}>
              {column.label}
            </text>
            {column.rows.map((row, i) => (
              <Card
                key={row.node.device_id}
                node={row.node}
                x={cardX(col, row.depth)}
                y={cardY(i)}
                selected={row.node.device_id === selectedId}
                collapsed={row.hasChildren ? collapsed.has(row.node.device_id) : undefined}
                onSelect={onSelect}
                onToggle={toggle}
              />
            ))}
          </g>
        ))}
      </svg>
    </div>
  )
}

interface CardProps {
  node: PowerNode
  x: number
  y: number
  selected: boolean
  /** Whether its children are hidden; undefined when it has none to hide. */
  collapsed: boolean | undefined
  onSelect: (deviceId: number) => void
  onToggle: (deviceId: number) => void
}

function Card({ node, x, y, selected, collapsed, onSelect, onToggle }: CardProps) {
  const activate = (event: React.KeyboardEvent, action: () => void) => {
    if (event.key !== 'Enter' && event.key !== ' ') return
    event.preventDefault()
    event.stopPropagation()
    action()
  }
  return (
    <g
      className={`tree-card ${node.device_type}${node.over_limit ? ' over' : ''}${selected ? ' selected' : ''}`}
      transform={`translate(${x} ${y})`}
      role="button"
      tabIndex={0}
      aria-pressed={selected}
      onClick={() => onSelect(node.device_id)}
      onKeyDown={(event) => activate(event, () => onSelect(node.device_id))}
    >
      <rect width={CARD.width} height={CARD.height} rx={6} />
      <text className="tree-card-name" x={12} y={19}>
        {node.name}
      </text>
      <text className="tree-card-capacity" x={12} y={35}>
        {node.device_type.toUpperCase()} · {fmtKw(node.capacity_limit_kw)}
      </text>
      {collapsed !== undefined && (
        <g
          className="tree-toggle"
          transform={`translate(${CARD.width - TOGGLE_WIDTH} 0)`}
          role="button"
          tabIndex={0}
          aria-expanded={!collapsed}
          aria-label={`${collapsed ? 'Expand' : 'Collapse'} ${node.name}`}
          onClick={(event) => {
            event.stopPropagation()
            onToggle(node.device_id)
          }}
          onKeyDown={(event) => activate(event, () => onToggle(node.device_id))}
        >
          <rect width={TOGGLE_WIDTH} height={CARD.height} rx={6} />
          <path d={collapsed ? 'M17 16 l6 6 l-6 6' : 'M14 19 l6 6 l6 -6'} />
        </g>
      )}
    </g>
  )
}
