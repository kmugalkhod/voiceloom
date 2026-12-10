import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { ThemeToggle } from './components/Sidebar'
import indexHtml from '../index.html?raw'
import { DEFAULT_THEME, THEME_KEY, applyTheme, storedTheme } from './theme'

beforeEach(() => {
  localStorage.clear()
  delete document.documentElement.dataset.theme
})

afterEach(() => {
  localStorage.clear()
  delete document.documentElement.dataset.theme
})

describe('theme', () => {
  it('defaults to dark', () => {
    expect(storedTheme()).toBe('dark')
    applyTheme(storedTheme())
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark')
  })

  it('reads a saved light theme, and ignores anything else', () => {
    localStorage.setItem(THEME_KEY, 'light')
    expect(storedTheme()).toBe('light')
    localStorage.setItem(THEME_KEY, 'purple')
    expect(storedTheme()).toBe('dark')
  })
})

describe('ThemeToggle', () => {
  it('is a named toggle button that switches data-theme on <html> and saves the choice', async () => {
    render(<ThemeToggle />)
    const btn = screen.getByRole('button', { name: 'Light theme' })
    expect(btn).toHaveAttribute('aria-pressed', 'false')

    await userEvent.click(btn)
    expect(btn).toHaveAttribute('aria-pressed', 'true')
    expect(document.documentElement).toHaveAttribute('data-theme', 'light')
    expect(localStorage.getItem(THEME_KEY)).toBe('light')

    await userEvent.click(btn)
    expect(btn).toHaveAttribute('aria-pressed', 'false')
    expect(document.documentElement).toHaveAttribute('data-theme', 'dark')
    expect(localStorage.getItem(THEME_KEY)).toBe('dark')
  })

  it('starts pressed when light was saved', () => {
    localStorage.setItem(THEME_KEY, 'light')
    render(<ThemeToggle />)
    expect(screen.getByRole('button', { name: 'Light theme' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('is reachable by keyboard', async () => {
    render(<ThemeToggle />)
    await userEvent.tab()
    expect(screen.getByRole('button', { name: 'Light theme' })).toHaveFocus()
    await userEvent.keyboard('{Enter}')
    expect(document.documentElement).toHaveAttribute('data-theme', 'light')
  })
})

describe('index.html pre-paint theme script', () => {
  const head = indexHtml.slice(0, indexHtml.indexOf('</head>'))
  const match = head.match(/<script>([\s\S]*?)<\/script>/)
  const run = () => new Function(match![1])()

  it('sits in <head> before any stylesheet, so the theme is set before CSS loads', () => {
    expect(match).not.toBeNull()
    const stylesheet = head.indexOf('rel="stylesheet"')
    expect(stylesheet === -1 || head.indexOf('<script>') < stylesheet).toBe(true)
  })

  it('stays in sync with theme.ts: same key, light when saved, dark default otherwise', () => {
    expect(match![1]).toContain(`'${THEME_KEY}'`)
    for (const saved of [null, 'light', 'dark', 'purple']) {
      localStorage.clear()
      if (saved !== null) localStorage.setItem(THEME_KEY, saved)
      delete document.documentElement.dataset.theme
      run()
      expect(document.documentElement.dataset.theme).toBe(storedTheme())
    }
    localStorage.clear()
    run()
    expect(document.documentElement.dataset.theme).toBe(DEFAULT_THEME)
  })
})
