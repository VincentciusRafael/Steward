import { describe, expect, it } from 'vitest'
import {
  formatBytes,
  formatCost,
  initials,
  isoDateKey,
  parseDate,
  statusTone,
  titleCase,
  toDateTimeLocal,
  localInputToIso,
  truncate,
} from './format'

describe('parseDate', () => {
  it('returns null for empty or invalid values', () => {
    expect(parseDate(null)).toBeNull()
    expect(parseDate('')).toBeNull()
    expect(parseDate('not-a-date')).toBeNull()
  })

  it('parses a valid ISO timestamp', () => {
    expect(parseDate('2026-11-27T12:00:00Z')?.toISOString()).toBe('2026-11-27T12:00:00.000Z')
  })
})

describe('formatCost', () => {
  it('formats zero, sub-cent and normal amounts', () => {
    expect(formatCost(0)).toBe('$0.00')
    expect(formatCost(null)).toBe('$0.00')
    expect(formatCost(0.0005)).toBe('$0.000500')
    expect(formatCost(1.23456)).toBe('$1.2346')
  })
})

describe('text helpers', () => {
  it('collapses whitespace and truncates with an ellipsis', () => {
    expect(truncate('  a   b\n c  ', 20)).toBe('a b c')
    expect(truncate('abcdefghij', 5)).toBe('abcd…')
  })

  it('title-cases snake and kebab identifiers', () => {
    expect(titleCase('calendar_create')).toBe('Calendar Create')
    expect(titleCase('process-email')).toBe('Process Email')
  })

  it('derives initials from a name or an email', () => {
    expect(initials('Mila Vantongeren')).toBe('MV')
    expect(initials('', 'mila@example.com')).toBe('MI')
    expect(initials('')).toBe('?')
  })
})

describe('date input helpers', () => {
  it('round-trips a local datetime input', () => {
    const iso = localInputToIso('2026-11-27T09:30')
    expect(iso).toBeTruthy()
    expect(toDateTimeLocal(iso)).toBe('2026-11-27T09:30')
  })

  it('rejects an empty or invalid local input', () => {
    expect(localInputToIso('')).toBeNull()
    expect(localInputToIso('nope')).toBeNull()
  })

  it('builds a stable day key', () => {
    expect(isoDateKey(new Date(2026, 0, 5))).toBe('2026-01-05')
  })
})

describe('formatBytes', () => {
  it('scales units', () => {
    expect(formatBytes(512)).toBe('512 B')
    expect(formatBytes(2048)).toBe('2.0 KB')
    expect(formatBytes(2 * 1024 * 1024)).toBe('2.00 MB')
  })
})

describe('statusTone', () => {
  it('maps known statuses and falls back to slate', () => {
    expect(statusTone('booked')).toBe('green')
    expect(statusTone('held')).toBe('amber')
    expect(statusTone('failed')).toBe('red')
    expect(statusTone('queued')).toBe('blue')
    expect(statusTone('escalated')).toBe('violet')
    expect(statusTone('something-else')).toBe('slate')
  })
})
