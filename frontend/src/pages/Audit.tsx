import {
  ChevronDown,
  ChevronRight,
  Database,
  Filter,
  Link2,
  RefreshCw,
  ScrollText,
  Search,
  ShieldAlert,
  ShieldCheck,
  X,
} from 'lucide-react'
import { Fragment, useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import {
  Badge,
  Card,
  CopyButton,
  EmptyState,
  ErrorState,
  InlineNotice,
  PageHeader,
  Pagination,
  RefreshButton,
  Skeleton,
} from '../components/ui'
import { useToast } from '../context/ToastContext'
import { api, errorMessage, qs } from '../lib/api'
import { describeAuditEvent, eventToneClass } from '../lib/events'
import { formatFullDate, formatRelative, titleCase, truncate } from '../lib/format'
import { useAsync, useDebouncedValue, useDocumentTitle } from '../lib/hooks'
import type { AuditEvent, AuditList, AuditVerify } from '../lib/types'

const LIMIT = 50

const EVENT_TYPES = [
  '',
  'auth',
  'control',
  'run_start',
  'run_end',
  'sender_check',
  'sanitized',
  'step',
  'llm_call',
  'proposal',
  'validation',
  'hold',
  'human_approval',
  'kill',
  'error',
]

export default function Audit() {
  useDocumentTitle('Audit Logs')
  const { toast } = useToast()
  const [params, setParams] = useSearchParams()

  const runId = params.get('run') || ''
  const type = params.get('type') || ''
  const q = params.get('q') || ''
  const offset = Math.max(0, Number(params.get('offset') || 0) || 0)

  const [searchText, setSearchText] = useState(q)
  const [expanded, setExpanded] = useState<number | null>(null)
  const [verifying, setVerifying] = useState(false)
  const debouncedSearch = useDebouncedValue(searchText, 350)

  const updateParams = (patch: Record<string, string | number | null>) => {
    const next = new URLSearchParams(params)
    for (const [key, value] of Object.entries(patch)) {
      if (value === null || value === '' || (key === 'offset' && Number(value) === 0)) next.delete(key)
      else next.set(key, String(value))
    }
    setParams(next, { replace: true })
  }

  const lastSearch = debouncedSearch.trim()
  useEffect(() => {
    if (lastSearch === q) return
    const next = new URLSearchParams(params)
    if (lastSearch) next.set('q', lastSearch)
    else next.delete('q')
    next.delete('offset')
    setParams(next, { replace: true })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lastSearch])

  const audit = useAsync<AuditList>(
    (signal) =>
      api.get(
        `/api/audit${qs({
          type: type || undefined,
          run_id: runId || undefined,
          q: q.trim() || undefined,
          limit: LIMIT,
          offset,
        })}`,
        { signal },
      ),
    [type, runId, q, offset],
  )

  const verify = useAsync<AuditVerify>((signal) => api.get('/api/audit/verify', { signal }), [])

  const hasFilters = Boolean(runId || type || q.trim())
  const clearFilters = () => {
    setSearchText('')
    setParams(new URLSearchParams(), { replace: true })
  }

  const runVerify = async () => {
    setVerifying(true)
    try {
      const result = await api.get<AuditVerify>('/api/audit/verify')
      verify.setData(result)
      if (result.ok) {
        toast(`Audit chain intact — ${result.events} events verified.`, 'success')
      } else {
        toast(`Audit chain broken at sequence ${result.first_bad_seq ?? 'unknown'}.`, 'error')
      }
      audit.reload()
    } catch (err) {
      toast(errorMessage(err), 'error')
    } finally {
      setVerifying(false)
    }
  }

  const data = audit.data
  const verification = verify.data
  const verificationLoading = verify.loading && !verification

  return (
    <div className="page-stack">
      <PageHeader
        title="Audit Logs"
        subtitle="Every run step, control action, review decision and authentication event in one hash-chained ledger."
        actions={
          <>
            <RefreshButton
              onClick={() => {
                audit.reload()
                verify.reload()
              }}
              loading={audit.loading}
            />
            <button type="button" className="btn btn-primary" onClick={() => void runVerify()} disabled={verifying}>
              {verifying ? <RefreshCw size={15} className="spin" /> : <ShieldCheck size={15} />}
              {verifying ? 'Verifying…' : 'Verify chain'}
            </button>
          </>
        }
      />

      {verificationLoading && (
        <Card>
          <Skeleton lines={2} />
        </Card>
      )}

      {verify.error && !verification && (
        <ErrorState title="Could not verify the audit chain" message={verify.error} onRetry={verify.reload} />
      )}

      {verification && (
        <Card className={`integrity-card integrity-${verification.ok ? 'ok' : 'bad'}`}>
          <div className="integrity-main">
            <div className={`integrity-icon integrity-icon-${verification.ok ? 'ok' : 'bad'}`}>
              {verification.ok ? <ShieldCheck size={28} /> : <ShieldAlert size={28} />}
            </div>
            <div>
              <div className="integrity-eyebrow">
                <span className={`status-dot status-${verification.ok ? 'green' : 'red'}`} />
                Chain integrity
              </div>
              <h2 className="integrity-title">
                {verification.ok ? 'Audit hash chain is intact' : 'Audit hash chain is broken'}
              </h2>
              <p className="integrity-desc">
                {verification.ok ? (
                  <>
                    All <strong>{verification.events}</strong> events recomputed and matched their stored SHA-256 hash and
                    previous-event link.
                  </>
                ) : (
                  <>
                    Verification failed at sequence <strong>{verification.first_bad_seq ?? 'unknown'}</strong>. Events at or
                    after this point cannot be trusted until investigated.
                  </>
                )}
              </p>
            </div>
          </div>
          <div className="integrity-stats">
            <div className="integrity-stat">
              <span className="integrity-stat-label">Events</span>
              <span className="integrity-stat-value">{verification.events}</span>
            </div>
            <div className="integrity-stat">
              <span className="integrity-stat-label">Status</span>
              <span className={`integrity-stat-value ${verification.ok ? 'text-success' : 'text-danger'}`}>
                {verification.ok ? 'Verified' : 'Failed'}
              </span>
            </div>
            <div className="integrity-stat">
              <span className="integrity-stat-label">First bad seq</span>
              <span className="integrity-stat-value">{verification.first_bad_seq ?? '—'}</span>
            </div>
            <div className="integrity-stat">
              <span className="integrity-stat-label">Verified at</span>
              <span className="integrity-stat-value integrity-stat-time">{formatRelative(verification.verified_at)}</span>
            </div>
          </div>
          {!verification.ok && (
            <InlineNotice tone="danger" title="Investigate before continuing">
              Trigger the kill switch from the Agent Monitor and check for direct database edits. The broken event is
              highlighted below at sequence {verification.first_bad_seq ?? 'unknown'}.
            </InlineNotice>
          )}
          <div className="integrity-foot">
            <Link2 size={13} />
            Each event stores <code>prev</code> (the previous event's hash) and <code>hash = SHA-256(canonical event)</code>.
            Secrets and API keys are redacted before hashing.
          </div>
        </Card>
      )}

      <Card className="filter-card">
        <div className="filter-bar">
          <div className="search-box">
            <Search size={16} />
            <input
              className="search-input"
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              placeholder="Search event data, run ID, type…"
              aria-label="Search audit events"
            />
            {searchText && (
              <button
                type="button"
                className="search-clear"
                onClick={() => {
                  setSearchText('')
                  updateParams({ q: null, offset: null })
                }}
                aria-label="Clear search"
              >
                <X size={14} />
              </button>
            )}
          </div>
          <select
            className="select"
            value={type}
            onChange={(e) => updateParams({ type: e.target.value, offset: null })}
            aria-label="Filter by event type"
          >
            <option value="">All event types</option>
            {EVENT_TYPES.filter(Boolean).map((t) => (
              <option key={t} value={t}>
                {titleCase(t)}
              </option>
            ))}
          </select>
          {runId && (
            <span className="filter-token">
              <Filter size={12} /> Run <span className="cell-mono">{truncate(runId, 22)}</span>
              <button
                type="button"
                onClick={() => updateParams({ run: null, offset: null })}
                aria-label="Clear run filter"
              >
                <X size={12} />
              </button>
            </span>
          )}
          {hasFilters && (
            <button type="button" className="btn btn-ghost btn-sm" onClick={clearFilters}>
              Clear filters
            </button>
          )}
        </div>
      </Card>

      {!data && audit.loading && (
        <Card>
          <Skeleton lines={10} />
        </Card>
      )}

      {!data && !audit.loading && audit.error && <ErrorState message={audit.error} onRetry={audit.reload} />}

      {data && (
        <Card padded={false}>
          {audit.error && <div className="inline-banner">Refresh failed: {audit.error}</div>}
          {data.items.length === 0 ? (
            <EmptyState
              icon={ScrollText}
              title={hasFilters ? 'No events match these filters' : 'No audit events yet'}
              description={
                hasFilters
                  ? 'Try a different event type or clear the filters to browse the full ledger.'
                  : 'Events are appended as the agent runs and operators act.'
              }
              action={
                hasFilters ? (
                  <button type="button" className="btn btn-secondary btn-sm" onClick={clearFilters}>
                    Clear filters
                  </button>
                ) : undefined
              }
            />
          ) : (
            <>
              <div className="table-wrap">
                <table className="table table-audit">
                  <thead>
                    <tr>
                      <th className="col-expand" />
                      <th className="col-seq">Seq</th>
                      <th>Time</th>
                      <th>Type</th>
                      <th>Event</th>
                      <th>Run</th>
                      <th>Hash</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.items.map((event) => (
                      <AuditRow
                        key={event.seq}
                        event={event}
                        expanded={expanded === event.seq}
                        broken={verification !== null && !verification.ok && event.seq === verification.first_bad_seq}
                        onToggle={() => setExpanded((prev) => (prev === event.seq ? null : event.seq))}
                        onFilterRun={(rid) => updateParams({ run: rid, offset: null })}
                      />
                    ))}
                  </tbody>
                </table>
              </div>
              <Pagination total={data.total} limit={data.limit} offset={data.offset} onChange={(o) => updateParams({ offset: o })} />
            </>
          )}
        </Card>
      )}

      {audit.loading && data && (
        <div className="refreshing-row">
          <RefreshCw size={14} className="spin" /> Updating…
        </div>
      )}
    </div>
  )
}

function AuditRow({
  event,
  expanded,
  broken,
  onToggle,
  onFilterRun,
}: {
  event: AuditEvent
  expanded: boolean
  broken: boolean
  onToggle: () => void
  onFilterRun: (runId: string) => void
}) {
  return (
    <Fragment>
      <tr className={`audit-row ${expanded ? 'audit-row-expanded' : ''} ${broken ? 'audit-row-broken' : ''}`} onClick={onToggle}>
        <td className="col-expand">
          {expanded ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
        </td>
        <td className="col-seq cell-mono">{event.seq}</td>
        <td title={formatFullDate(event.ts)}>
          <div>{formatRelative(event.ts)}</div>
          <div className="cell-sub">{new Date(event.ts).toLocaleTimeString()}</div>
        </td>
        <td>
          <span className={`event-type event-type-${eventToneClass(event.type)}`}>{event.type}</span>
        </td>
        <td>
          <div className="audit-summary">{describeAuditEvent(event)}</div>
          {broken && (
            <Badge tone="red" dot>
              First broken event
            </Badge>
          )}
        </td>
        <td>
          {event.run_id && event.run_id !== 'system' && event.run_id !== 'global' ? (
            <button
              type="button"
              className="link-inline link-xs cell-mono"
              onClick={(e) => {
                e.stopPropagation()
                onFilterRun(event.run_id)
              }}
              title="Filter audit log by this run"
            >
              {event.run_id}
            </button>
          ) : (
            <span className="muted-note">{event.run_id || '—'}</span>
          )}
        </td>
        <td>
          <span className="hash-cell cell-mono" title={event.hash}>
            {event.hash.slice(0, 10)}… <CopyButton value={event.hash} label="Copy event hash" />
          </span>
        </td>
      </tr>
      {expanded && (
        <tr className="audit-detail-row">
          <td colSpan={7}>
            <div className="audit-detail">
              <div className="audit-detail-head">
                <div className="inline-meta">
                  <Database size={14} />
                  <strong>Event #{event.seq}</strong>
                  <span className="muted-note">{formatFullDate(event.ts)}</span>
                </div>
                <div className="inline-actions">
                  {event.run_id && (
                    <Link to={`/runs/${event.run_id}`} className="btn btn-secondary btn-xs">
                      Open run
                    </Link>
                  )}
                  <CopyButton value={JSON.stringify(event, null, 2)} label="Copy event JSON" />
                </div>
              </div>
              <div className="audit-hash-row">
                <span className="audit-hash-label">prev</span>
                <code>{event.prev}</code>
              </div>
              <div className="audit-hash-row">
                <span className="audit-hash-label">hash</span>
                <code>{event.hash}</code>
              </div>
              <pre className="code-block">{JSON.stringify(event.data, null, 2)}</pre>
            </div>
          </td>
        </tr>
      )}
    </Fragment>
  )
}
