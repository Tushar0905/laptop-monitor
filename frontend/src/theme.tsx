import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'

export type Theme = 'dark' | 'light'
const KEY = 'ccc-theme'

export function initialTheme(): Theme {
  try {
    const s = localStorage.getItem(KEY)
    if (s === 'dark' || s === 'light') return s
  } catch { /* storage blocked */ }
  try { return window.matchMedia?.('(prefers-color-scheme: light)').matches ? 'light' : 'dark' } catch { return 'dark' }
}

const Ctx = createContext<{ theme: Theme; toggle: () => void }>({ theme: 'dark', toggle: () => {} })
export const useTheme = () => useContext(Ctx)

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setTheme] = useState<Theme>(initialTheme)
  useEffect(() => { document.documentElement.dataset.theme = theme }, [theme])
  const toggle = () => setTheme((t) => {
    const n: Theme = t === 'dark' ? 'light' : 'dark'
    try { localStorage.setItem(KEY, n) } catch { /* ignore */ }
    return n
  })
  return <Ctx.Provider value={{ theme, toggle }}>{children}</Ctx.Provider>
}
