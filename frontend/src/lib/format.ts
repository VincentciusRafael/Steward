export function parseDate(value: string | null | undefined): Date | null {
  if (!value) return null
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? null : date
}

export function formatDate(value: string | null | undefined): string {
  const date = parseDate(value)
  if (!date) return '—'
  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

export function formatFullDate(value: string | null | undefined): string {
  const date = parseDate(value)
  if (!date) return '—'
  return date.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
  })
}

export function formatTime(value: string | null | undefined): string {
  const date = parseDate(value)
  if (!date) return '—'
  return date.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' })
}

export function formatRelative(value: string | null | undefined): string {
  const date = parseDate(value)
  if (!date) return '—'
  const diffMs = date.getTime() - Date.now()
  const abs = Math.abs(diffMs)
  if (abs < 45_000) return 'just now'
  const future = diffMs > 0
  const units: Array<[number, string]> = [
    [60_000, 'm'],
    [3_600_000, 'h'],
    [86_400_000, 'd'],
    [604_800_000, 'w'],
  ]
  if (abs < 3_600_000) {
    const mins = Math.max(1, Math.round(abs / 60_000))
    return future ? `in ${mins}m` : `${mins}m ago`
  }
  if (abs < 86_400_000) {
    const hours = Math.max(1, Math.round(abs / 3_600_000))
    return future ? `in ${hours}h` : `${hours}h ago`
  }
  if (abs < 604_800_000) {
    const days = Math.max(1, Math.round(abs / 86_400_000))
    return future ? `in ${days}d` : `${days}d ago`
  }
  void units
  return formatDate(value)
}

export function formatCost(usd: number | null | undefined): string {
  const value = Number(usd || 0)
  if (value === 0) return '$0.00'
  if (value < 0.001) return `$${value.toFixed(6)}`
  return `$${value.toFixed(4)}`
}

export function formatNumber(value: number | null | undefined): string {
  return new Intl.NumberFormat().format(Number(value || 0))
}

export function truncate(text: string, max = 120): string {
  const clean = (text || '').replace(/\s+/g, ' ').trim()
  if (clean.length <= max) return clean
  return `${clean.slice(0, max - 1).trimEnd()}…`
}

export function titleCase(value: string): string {
  return (value || '')
    .replace(/[_-]+/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase())
}

export function initials(name: string, email = ''): string {
  const source = (name || email || '?').trim()
  const parts = source.split(/\s+/).filter(Boolean)
  if (parts.length >= 2) return (parts[0][0] + parts[1][0]).toUpperCase()
  return source.slice(0, 2).toUpperCase()
}

export function toDateTimeLocal(iso: string | null | undefined): string {
  const date = parseDate(iso)
  if (!date) return ''
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}

export function localInputToIso(value: string): string | null {
  if (!value) return null
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return null
  return date.toISOString()
}

export function formatDayHeading(date: Date): string {
  return date.toLocaleDateString(undefined, { weekday: 'long', month: 'long', day: 'numeric' })
}

export function formatMonthHeading(date: Date): string {
  return date.toLocaleDateString(undefined, { month: 'long', year: 'numeric' })
}

export function isoDateKey(date: Date): string {
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

export function statusTone(status: string): 'green' | 'amber' | 'red' | 'blue' | 'violet' | 'slate' | 'cyan' {
  switch (status) {
    case 'running':
    case 'processed':
    case 'completed':
    case 'booked':
    case 'approved':
    case 'CONFIRMED':
    case 'ok':
      return 'green'
    case 'paused':
    case 'pending':
    case 'held':
    case 'TENTATIVE':
      return 'amber'
    case 'killed':
    case 'halted':
    case 'failed':
    case 'dead':
    case 'rejected':
    case 'CANCELLED':
      return 'red'
    case 'queued':
    case 'replied_no_slot':
      return 'blue'
    case 'filed':
    case 'escalated':
      return 'violet'
    default:
      return 'slate'
  }
}
