import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { ThemeToggle } from './components/Sidebar'
import { THEME_KEY, applyTheme, storedTheme } from './theme'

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
