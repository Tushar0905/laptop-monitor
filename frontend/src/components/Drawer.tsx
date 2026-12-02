import { useEffect, type ReactNode } from 'react'
import { X } from 'lucide-react'

export function Drawer({ open, onClose, title, children, width = 560 }: { open: boolean; onClose: () => void; title: ReactNode; children: ReactNode; width?: number }) {
  useEffect(() => {
    if (!open) return
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', h)
    return () => window.removeEventListener('keydown', h)
  }, [open, onClose])
  if (!open) return null
  return (
    <div className="fixed inset-0 z-50 flex justify-end" role="dialog" aria-modal="true" aria-label="Details">
      <div className="absolute inset-0 bg-black/50" onClick={onClose} />
      <aside className="relative h-full overflow-y-auto bg-panel border-l border-line shadow-2xl slidein" style={{ width: `min(${width}px, 100vw)` }}>
        <header className="sticky top-0 z-10 flex items-center justify-between gap-2 border-b border-line bg-panel px-4 py-3">
          <h2 className="text-sm font-semibold truncate">{title}</h2>
          <button className="btn" onClick={onClose} aria-label="Close"><X size={14} /></button>
        </header>
        <div className="p-4 space-y-3">{children}</div>
      </aside>
    </div>
  )
}
