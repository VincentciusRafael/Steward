import { titleCase } from './format'

interface EventLike {
  type: string
  data?: Record<string, unknown>
  run_id?: string
}

function d(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' ? (value as Record<string, unknown>) : {}
}

export function describeAuditEvent(event: EventLike): string {
  const data = d(event.data)
  switch (event.type) {
    case 'run_start':
      return `Started run on ${String(data.file || 'message')}`
    case 'run_end': {
      const reason = String(data.reason || '')
      return `Run ${String(data.outcome || 'finished')}${reason ? `: ${reason}` : ''}`
    }
    case 'control': {
      const action = String(data.action || 'control').replace(/_/g, ' ')
      return data.by ? `${titleCase(action)} by ${String(data.by)}` : titleCase(action)
    }
    case 'auth':
      return `${titleCase(String(data.action || 'auth'))} ${String(data.email || '')}`.trim()
    case 'hold':
      return `Held for review: ${String(data.reason || '')}`
    case 'sender_check': {
      const flags = Array.isArray(data.flags) ? data.flags : []
      if (!flags.length) return 'Sender check passed'
      const kinds = flags
        .map((f) => (f && typeof f === 'object' ? String((f as Record<string, unknown>).kind || '') : ''))
        .filter(Boolean)
      return kinds.length ? `Sender flags: ${kinds.join(', ')}` : 'Sender check flags'
    }
    case 'proposal': {
      const proposal = d(data.proposal)
      return `Proposal: ${String(proposal.intent || 'unknown')}`
    }
    case 'human_approval':
      return `Human approval by ${String(data.by || 'operator')}`
    case 'kill':
      return `Kill switch: ${String(data.reason || '')}`
    case 'step':
      return `Step: ${String(data.name || '')}`
    case 'llm_call':
      return data.ok
        ? `LLM call ok (${String(data.input_tokens ?? 0)} in / ${String(data.output_tokens ?? 0)} out tokens)`
        : `LLM call failed: ${String(data.error || '')}`
    case 'validation':
      if (Array.isArray(data.slots)) return `Validated ${data.slots.length} slot(s)`
      return 'Validated proposal'
    case 'sanitized':
      return `Email sanitized (${String(data.visible_chars ?? 0)} visible characters)`
    case 'error':
      return `Error: ${String(data.msg || '')}`
    default:
      return titleCase(event.type || 'event')
  }
}

export function eventToneClass(type: string): string {
  if (type === 'run_end' || type === 'human_approval' || type === 'control') return 'green'
  if (type === 'hold' || type === 'kill' || type === 'error' || type === 'failed') return 'red'
  if (type === 'auth') return 'violet'
  if (type === 'llm_call' || type === 'proposal' || type === 'validation') return 'cyan'
  if (type === 'step' || type === 'sanitized' || type === 'sender_check') return 'blue'
  return 'slate'
}
