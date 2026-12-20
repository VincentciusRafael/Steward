import { describe, expect, it } from 'vitest'
import { applyTheme, getInitialTheme } from './theme'

describe('theme', () => {
  it('reads a stored preference first', () => {
    window.localStorage.setItem('steward-theme', 'light')
    expect(getInitialTheme()).toBe('light')
    window.localStorage.setItem('steward-theme', 'dark')
    expect(getInitialTheme()).toBe('dark')
  })

  it('falls back to the system preference, then dark', () => {
    window.matchMedia = ((query: string) => ({
      matches: query.includes('light'),
      media: query,
      onchange: null,
      addListener: () => {},
      removeListener: () => {},
      addEventListener: () => {},
      removeEventListener: () => {},
      dispatchEvent: () => false,
    })) as unknown as typeof window.matchMedia
    expect(getInitialTheme()).toBe('light')
    window.matchMedia = (() => { throw new Error('unavailable') }) as unknown as typeof window.matchMedia
    expect(getInitialTheme()).toBe('dark')
  })

  it('applies the theme to the document and persists it', () => {
    applyTheme('light')
    expect(document.documentElement.dataset.theme).toBe('light')
    expect(window.localStorage.getItem('steward-theme')).toBe('light')
    applyTheme('dark')
    expect(document.documentElement.dataset.theme).toBe('dark')
  })
})
