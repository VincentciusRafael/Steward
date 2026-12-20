import { ArrowRight, Inbox, ListChecks, RefreshCw, Search, X } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api } from '../lib/api'
import { formatCost, formatRelative } from '../lib/format'
import { useAsync, useDebouncedValue, useDocumentTitle } from '../lib/hooks'
import type { Paged, RunItem } from '../lib/types'
import {
  Card,
  EmptyState,
  ErrorState,
  OutcomeBadge,
  PageHeader,
  Pagination,
  RefreshButton,
  Skeleton,
  StatusBadge,
} from '../components/ui'
import { qs } from '../lib/api'

const OUTCOMES = ['booked', 'replied_no_slot', 'filed', 'held', 'halted', 'failed', 'duplicate']
const STATUSES = ['completed', 'halted', 'failed', 'running']
const LIMIT = 25

export default function Runs() {
  useDocumentTitle('Runs History')
  const navigate = useNavigate()
  const [outcome, setOutcome] = useState('')
  const [status, setStatus] = useState('')
  const [query, setQuery] = useState('')
  const [offset, setOffset] = useState(0)
  const debouncedQuery = useDebouncedValue(query, 300)

  const runs = useAsync<Paged<RunItem>>(
    (signal) =>
      api.get(
        `/api/runs${qs({
          outcome: outcome || undefined,
          status: status || undefined,
          q: debouncedQuery.trim() || undefined,
          limit: LIMIT,
          offset,
        })}`,
        { signal },
      ),
    [outcome, status, debouncedQuery, offset],
  )

  const data = runs.data
  const hasFilters = Boolean(outcome || status || query.trim())
  const clearFilters = () => {
    setOutcome('')
    setStatus('')
    setQuery('')
    setOffset(0)
  }

  return (
    <div className="page-stack">
      <PageHeader
        title="Runs History"
        subtitle="Every execution of the agent with its outcome, model, steps and cost."
        actions={<RefreshButton onClick={runs.reload} loading={runs.loading} />}
      />

      <Card className="filter-card">
        <div className="filter-bar">
          <div className="search-box">
            <Search size={16} />
            <input
              className="search-input"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value)
                setOffset(0)
              }}
              placeholder="Search subject, sender, run ID, message ID…"
              aria-label="Search runs"
            />
            {query && (
              <button type="button" className="search-clear" onClick={() => { setQuery(''); setOffset(0) }} aria-label="Clear search">
                <X size={14} />
              </button>
            )}
          </div>
          <select
            className="select"
            value={outcome}
            onChange={(e) => {
              setOutcome(e.target.value)
              setOffset(0)
            }}
            aria-label="Filter by outcome"
          >
            <option value="">All outcomes</option>
            {OUTCOMES.map((o) => (
              <option key={o} value={o}>
                {o.replace(/_/g, ' ')}
              </option>
            ))}
          </select>
          <select
            className="select"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value)
              setOffset(0)
            }}
            aria-label="Filter by status"
          >
            <option value="">All statuses</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
          {hasFilters && (
            <button type="button" className="btn btn-ghost btn-sm" onClick={clearFilters}>
              Clear filters
            </button>
          )}
        </div>
      </Card>

      {!data && runs.loading && (
        <Card>
          <Skeleton lines={8} />
        </Card>
      )}

      {!data && !runs.loading && runs.error && (
        <ErrorState message={runs.error} onRetry={runs.reload} />
      )}

      {data && (
        <Card padded={false}>
          {runs.error && <div className="inline-banner">Refresh failed: {runs.error}</div>}
          {data.items.length === 0 ? (
            <EmptyState
              icon={ListChecks}
              title={hasFilters ? 'No runs match these filters' : 'No runs yet'}
              description={
                hasFilters
                  ? 'Try a different search term or clear the filters to see all runs.'
                  : 'Process an email from the inbox and its full trace will show up here.'
              }
              action={
                hasFilters ? (
                  <button type="button" className="btn btn-secondary btn-sm" onClick={clearFilters}>
                    Clear filters
                  </button>
                ) : (
                  <Link to="/inbox" className="btn btn-secondary btn-sm">
                    <Inbox size={14} /> Open inbox
                  </Link>
                )
              }
            />
          ) : (
            <>
              <div className="table-wrap">
                <table className="table table-clickable">
                  <thead>
                    <tr>
                      <th>Message</th>
                      <th>Outcome</th>
                      <th>Status</th>
                      <th>Model</th>
                      <th>Steps</th>
                      <th>Cost</th>
                      <th>Started</th>
                      <th />
                    </tr>
                  </thead>
                  <tbody>
                    {data.items.map((run) => (
                      <tr key={run.run_id} onClick={() => navigate(`/runs/${run.run_id}`)}>
                        <td>
                          <div className="cell-strong">{run.subject || run.file || 'Untitled message'}</div>
                          <div className="cell-sub">
                            {run.from_addr || 'unknown sender'} · <span className="cell-mono">{run.run_id}</span>
                          </div>
                        </td>
                        <td>
                          <OutcomeBadge outcome={run.outcome} />
                        </td>
                        <td>
                          <StatusBadge status={run.status} dot={false} />
                        </td>
                        <td>
                          <div>{run.llm || '—'}</div>
                          <div className="cell-sub">{run.model || '—'}</div>
                        </td>
                        <td className="cell-mono">{run.steps}</td>
                        <td className="cell-mono">{formatCost(run.cost_usd)}</td>
                        <td title={run.started_at || ''}>{formatRelative(run.started_at)}</td>
                        <td className="cell-right">
                          <Link
                            to={`/runs/${run.run_id}`}
                            className="row-arrow"
                            onClick={(e) => e.stopPropagation()}
                            aria-label={`Open run ${run.run_id}`}
                          >
                            <ArrowRight size={16} />
                          </Link>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <Pagination total={data.total} limit={data.limit} offset={data.offset} onChange={setOffset} />
            </>
          )}
        </Card>
      )}

      {runs.loading && data && (
        <div className="refreshing-row">
          <RefreshCw size={14} className="spin" /> Updating…
        </div>
      )}
    </div>
  )
}
