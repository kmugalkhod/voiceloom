// Light / dark theme (DESIGN.md "Colour": dark by default, light via [data-theme="light"] on <html>).
// The choice is kept in localStorage so it survives reloads. An inline script in index.html's <head> applies it
// before the CSS loads (keep it in sync with THEME_KEY / DEFAULT_THEME here); main.tsx applies it again as a fallback.

import { useCallback, useState } from 'react'

export type Theme = 'dark' | 'light'

export const THEME_KEY = 'voiceloom-theme'
export const DEFAULT_THEME: Theme = 'dark'

export function storedTheme(): Theme {
  try {
    return localStorage.getItem(THEME_KEY) === 'light' ? 'light' : DEFAULT_THEME
  } catch {
    return DEFAULT_THEME // storage blocked (private mode, policies)
  }
}

export function applyTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme
}

export function saveTheme(theme: Theme): void {
  applyTheme(theme)
  try {
    localStorage.setItem(THEME_KEY, theme)
  } catch {
    // The theme still applies for this visit.
  }
}

export function useTheme(): [Theme, (theme: Theme) => void] {
  const [theme, setTheme] = useState<Theme>(storedTheme)
  const set = useCallback((next: Theme) => {
    saveTheme(next)
    setTheme(next)
  }, [])
  return [theme, set]
}
