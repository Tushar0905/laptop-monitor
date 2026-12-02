import { useMemo, useState, type ReactNode } from 'react'
import { ArrowDown, ArrowUp } from 'lucide-react'
import { EmptyState } from './States'
import { Info } from './Card'

export interface Column<T> {
  key: string; header: ReactNode; render: (r: T) => ReactNode; sort?: (r: T) => number | string | null | undefined
  align?: 'left' | 'right'; info?: ReactNode; className?: string; sortKey?: string
}
export interface SortState { key: string; dir: 'asc' | 'desc' }

export function DataTable<T>({ rows, columns, rowKey, defaultSort, sort, onSort, onRowClick, empty, maxHeight, dense, rowClass }: {
  rows: T[]; columns: Column<T>[]; rowKey: (r: T) => string | number; defaultSort?: SortState
  sort?: SortState; onSort?: (s: SortState) => void; onRowClick?: (r: T) => void; empty?: ReactNode; maxHeight?: number | string; dense?: boolean; rowClass?: (r: T) => string
}) {
  const [local, setLocal] = useState<SortState | undefined>(defaultSort)
  const cur = onSort ? sort : local
  const sorted = useMemo(() => {
    if (onSort || !cur) return rows
    const col = columns.find((c) => c.key === cur.key)
    if (!col?.sort) return rows
    const f = col.sort
    const dir = cur.dir === 'asc' ? 1 : -1
    return [...rows].sort((a, b) => {
      const x = f(a), y = f(b)
      if (x == null && y == null) return 0
      if (x == null) return 1
      if (y == null) return -1
      return (typeof x === 'number' && typeof y === 'number' ? x - y : String(x).localeCompare(String(y))) * dir
    })
  }, [rows, columns, cur, onSort])
  const click = (c: Column<T>) => {
    if (!c.sort && !c.sortKey) return
    const k = c.sortKey ?? c.key
    const next: SortState = cur?.key === k ? { key: k, dir: cur.dir === 'desc' ? 'asc' : 'desc' } : { key: k, dir: 'desc' }
    onSort ? onSort(next) : setLocal(next)
  }
  if (!rows.length) return <>{empty ?? <EmptyState />}</>
  return (
    <div className="overflow-auto" style={{ maxHeight }}>
      <table className="tbl w-full text-xs border-separate border-spacing-0">
        <thead><tr>
          {columns.map((c) => {
            const k = c.sortKey ?? c.key
            const active = cur?.key === k
            const sortable = !!(c.sort || c.sortKey)
            return (
              <th key={c.key} className={c.align === 'right' ? '!text-right' : ''} aria-sort={active ? (cur!.dir === 'asc' ? 'ascending' : 'descending') : undefined}>
                <span className={`inline-flex items-center gap-1 ${sortable ? 'cursor-pointer select-none hover:text-fg' : ''}`} onClick={() => click(c)}>
                  {c.header}{c.info && <Info text={c.info} />}
                  {active && (cur!.dir === 'asc' ? <ArrowUp size={11} /> : <ArrowDown size={11} />)}
                </span>
              </th>
            )
          })}
        </tr></thead>
        <tbody>
          {sorted.map((r) => (
            <tr key={rowKey(r)} onClick={onRowClick ? () => onRowClick(r) : undefined} className={`${onRowClick ? 'cursor-pointer' : ''} ${rowClass?.(r) ?? ''}`}>
              {columns.map((c) => <td key={c.key} className={`${c.align === 'right' ? 'text-right num' : ''} ${dense ? '!py-1' : ''} ${c.className ?? ''}`}>{c.render(r)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
