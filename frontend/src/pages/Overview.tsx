import {
  Activity,
  ArrowRight,
  Ban,
  CalendarCheck2,
  CalendarDays,
  CheckCircle2,
  ClipboardCheck,
  Inbox,
  Layers,
  Play,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  Square,
  Zap,
} from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../context/ToastContext'
import { api, errorMessage } from '../lib/api'
import { formatCost, formatRelative, formatTime, parseDate, statusTone, titleCase } from '../lib/format'
import { useAsync, useDocumentTitle, useInterval } from '../lib/hooks'
import type { AgentStatus, Overview as OverviewData, OverviewStats } from '../lib/types'
import {
  Badge,
  Card,
  CardHeader,
  ConfirmDialog,
  EmptyState,
  ErrorState,
  InlineNotice,
  PageHeader,
  RefreshButton,
  SegmentedBar,
  Skeleton,
  StatusBadge,
} from '../components/ui'

export default function Overview() {
  useDocumentTitle('Overview')
  const { can } = useAuth()
  const { toast } = useToast()
  const overview = useAsync<OverviewData>(
    (signal) => api.get('/api/dashboard/overview', { signal }),
    [],
  )
  const [busy, setBusy] = useState<string | null>(null)
  const [killOpen, setKillOpen] = useState(false)
  const [killReason, setKillReason] = useState('')

  useInterval(() => {
    if (document.visibilityState === 'visible') overview.reload()
  }, 20000)

  const data = overview.data

  const runAction = async (action: 'start' | 'stop' | 'resume' | 'kill', reason?: string) => {
    setBusy(action)
    try {
      if (action === 'kill') {
        await api.post<AgentStatus>('/api/agent/kill', { reason: reason || undefined })
        toast('Kill switch triggered. All sensitive tool calls are halted.', 'warning')
        setKillOpen(false)
        setKillReason('')
      } else {
        await api.post<AgentStatus>(`/api/agent/${action}`)
        const messages: Record<string, string> = {
          start: 'Agent started.',
          stop: 'Agent paused. Queued jobs will wait.',
          resume: 'Kill switch cleared. Agent resumed.',
        }
        toast(messages[action], 'success')
      }
      overview.reload()
    } catch (err) {
      toast(errorMessage(err), 'error')
    } finally {
      setBusy(null)
    }
  }

  const runQueue = async () => {
    setBusy('queue')
    try {
      const result = await api.post<{ result: { count?: number; published?: number; mode?: string } }>('/api/jobs/tick')
      const r = result.result
      const message = r.mode === 'vercel'
        ? `Queue sweep published ${r.published ?? 0} job(s).`
        : `Queue sweep processed ${r.count ?? 0} job(s).`
      toast(message, 'success')
      overview.reload()
    } catch (err) {
      toast(errorMessage(err), 'error')
    } finally {
      setBusy(null)
    }
  }

  if (!data && overview.loading) {
    return (
      <div className="page-stack">
        <PageHeader title="Overview" subtitle="Loading your agent workspace…" />
        <div className="stat-grid">
          {Array.from({ length: 5 }).map((_, i) => (
            <Card key={i}>
              <Skeleton lines={2} />
            </Card>
          ))}
        </div>
        <Card>
          <Skeleton lines={5} />
        </Card>
      </div>
    )
  }

  if (!data) {
    return (
      <div className="page-stack">
        <PageHeader title="Overview" subtitle="Live picture of your Steward agent." />
        <ErrorState message={overview.error || 'Unable to load overview.'} onRetry={overview.reload} />
      </div>
    )
  }

  const agent = data.agent
  const stats = data.stats
  const status = agent.status
  const tone = statusTone(status)
  const canControl = can('control')

  return (
    <div className="page-stack">
      <PageHeader
        title="Overview"
        subtitle="Live view of your agent, its recent work and anything waiting for a human."
        actions={<RefreshButton onClick={overview.reload} loading={overview.loading} />}
      />

      {overview.error && (
        <InlineNotice tone="warning" title="Refresh failed">
          {overview.error} Showing the last loaded data.
        </InlineNotice>
      )}

      {/* Agent hero */}
      <Card className={`agent-hero agent-hero-${tone}`}>
        <div className="agent-hero-main">
          <div className={`agent-orb orb-${tone}`}>
            <Activity size={26} />
          </div>
          <div className="agent-hero-text">
            <div className="agent-hero-eyebrow">
              <span className={`status-dot status-${tone}`} />
              Agent status
            </div>
            <h2 className="agent-hero-title">
              {status === 'running' && 'Running and watching the inbox'}
              {status === 'paused' && 'Paused — queued jobs are waiting'}
              {status === 'killed' && 'Kill switch active'}
              {!['running', 'paused', 'killed'].includes(status) && titleCase(status)}
            </h2>
            <p className="agent-hero-desc">
              {status === 'running' && 'New messages are processed through sanitizer, sender checks, LLM extraction, validation and policy gates.'}
              {status === 'paused' && 'The agent will not start new work until you start it again. Nothing is lost — jobs remain in the queue.'}
              {status === 'killed' && (
                <>Reason: <strong>{agent.kill_reason || 'kill switch'}</strong>
                  {agent.kill_updated_by ? <> · triggered by {agent.kill_updated_by}</> : null}
                  {agent.kill_updated_at ? <> · {formatRelative(agent.kill_updated_at)}</> : null}
                </>
              )}
            </p>
            <div className="agent-hero-meta">
              <span className="meta-pill">
                <Sparkles size={13} /> {agent.llm.provider} · {agent.llm.model}
              </span>
              <Badge tone={agent.llm.available ? 'green' : 'red'} dot>
                {agent.llm.available ? 'LLM ready' : 'LLM unavailable'}
              </Badge>
              <Badge tone="slate">{data.database}</Badge>
              <Badge tone="slate">{data.features.queue_mode === 'vercel' ? 'Vercel queue' : 'Local queue'}</Badge>
              {agent.kill_active && (
                <Badge tone="red" dot>
                  Kill switch active
                </Badge>
              )}
            </div>
          </div>
        </div>
        <div className="agent-hero-actions">
          {!canControl && <span className="muted-note">Operator role required to control the agent.</span>}
          {status === 'running' && (
            <button
              type="button"
              className="btn btn-secondary"
              disabled={!canControl || busy !== null}
              onClick={() => void runAction('stop')}
            >
              {busy === 'stop' ? <RefreshCw size={15} className="spin" /> : <Square size={14} />}
              Pause agent
            </button>
          )}
          {status === 'paused' && (
            <button
              type="button"
              className="btn btn-primary"
              disabled={!canControl || busy !== null}
              onClick={() => void runAction('start')}
            >
              {busy === 'start' ? <RefreshCw size={15} className="spin" /> : <Play size={14} />}
              Start agent
            </button>
          )}
          {agent.kill_active && (
            <button
              type="button"
              className="btn btn-primary"
              disabled={!canControl || busy !== null}
              onClick={() => void runAction('resume')}
            >
              {busy === 'resume' ? <RefreshCw size={15} className="spin" /> : <Play size={14} />}
              Resume agent
            </button>
          )}
          {!agent.kill_active && (
            <button
              type="button"
              className="btn btn-danger-soft"
              disabled={!canControl || busy !== null}
              onClick={() => setKillOpen(true)}
            >
              <Ban size={14} /> Kill switch
            </button>
          )}
          <Link to="/agent" className="btn btn-ghost">
            Open monitor <ArrowRight size={14} />
          </Link>
        </div>
      </Card>

      {!agent.llm.available && (
        <InlineNotice tone="warning" title="LLM provider is not configured">
          Runs will fail safe and be held for review until a provider key is configured on the server.
          The dashboard never reads or displays API keys.
        </InlineNotice>
      )}

      {!data.audit.ok && (
        <InlineNotice tone="danger" title="Audit chain verification failed">
          The audit hash chain broke at sequence {data.audit.first_bad_seq ?? 'unknown'}. Investigate before
          trusting new activity. <Link to="/audit">Open audit logs</Link>
        </InlineNotice>
      )}

      <div className="stat-grid">
        <StatCard
          icon={<Activity size={18} />}
          label="Runs recorded"
          value={stats.runs_total}
          hint={`${stats.runs_today} today · ${stats.runs_24h} in last 24h`}
          tone="blue"
        />
        <StatCard
          icon={<ClipboardCheck size={18} />}
          label="Pending reviews"
          value={stats.pending_reviews}
          hint={stats.pending_reviews > 0 ? 'Waiting for human approval' : 'Nothing waiting'}
          tone={stats.pending_reviews > 0 ? 'amber' : 'green'}
          highlight={stats.pending_reviews > 0}
        />
        <StatCard
          icon={<CalendarCheck2 size={18} />}
          label="Meetings booked"
          value={stats.outcomes.booked || 0}
          hint={`${stats.calendar_upcoming} upcoming event(s) on calendar`}
          tone="green"
        />
        <StatCard
          icon={<ShieldAlert size={18} />}
          label="Held messages"
          value={(stats.outcomes.held || 0)}
          hint={`${stats.inbound_total} inbound in total`}
          tone={(stats.outcomes.held || 0) > 0 ? 'amber' : 'slate'}
        />
        <StatCard
          icon={data.audit.ok ? <ShieldCheck size={18} /> : <ShieldAlert size={18} />}
          label="Audit events"
          value={stats.audit_events}
          hint={data.audit.ok ? 'Hash chain intact' : 'Chain verification failed'}
          tone={data.audit.ok ? 'green' : 'red'}
        />
      </div>

      <div className="overview-grid">
        <div className="overview-column">
          <Card padded={false}>
            <div className="card-padded card-padded-bottom">
              <CardHeader
                title="Recent runs"
                subtitle="Every run is recorded with its full trace and token cost."
                icon={Activity}
                actions={
                  <Link to="/runs" className="link-inline">
                    All runs <ArrowRight size={14} />
                  </Link>
                }
              />
            </div>
            {data.recent_runs.length === 0 ? (
              <EmptyState
                icon={Inbox}
                title="No runs yet"
                description="Ingest an email from the inbox and Steward will create a real, traceable run here."
                action={
                  <Link to="/inbox" className="btn btn-secondary btn-sm">
                    Go to inbox
                  </Link>
                }
              />
            ) : (
              <div className="list-rows">
                {data.recent_runs.map((run) => (
                  <Link key={run.run_id} to={`/runs/${run.run_id}`} className="list-row list-row-link">
                    <div className="list-row-main">
                      <div className="list-row-title">{run.subject || run.file || 'Untitled message'}</div>
                      <div className="list-row-sub">
                        {run.from_addr || 'unknown sender'} · {formatRelative(run.started_at)} · {run.steps} steps ·{' '}
                        {formatCost(run.cost_usd)}
                      </div>
                    </div>
                    <OutcomeTag outcome={run.outcome} />
                  </Link>
                ))}
              </div>
            )}
          </Card>

          <Card padded={false}>
            <div className="card-padded card-padded-bottom">
              <CardHeader
                title="Activity timeline"
                subtitle="Latest chained audit events across the workspace."
                icon={Layers}
                actions={
                  <Link to="/audit" className="link-inline">
                    Audit log <ArrowRight size={14} />
                  </Link>
                }
              />
            </div>
            {data.activity.length === 0 ? (
              <EmptyState icon={Layers} title="No activity yet" />
            ) : (
              <ol className="timeline">
                {data.activity.map((item) => (
                  <li key={item.seq} className={`timeline-item timeline-${timelineTone(item.type)}`}>
                    <span className="timeline-dot" />
                    <div className="timeline-content">
                      <div className="timeline-summary">{item.summary}</div>
                      <div className="timeline-meta">
                        <span>#{item.seq}</span>
                        <span>{item.type}</span>
                        <span title={item.ts}>{formatRelative(item.ts)}</span>
                        <Link to={`/audit?run=${encodeURIComponent(item.run_id)}`} className="timeline-link">
                          {item.run_id}
                        </Link>
                      </div>
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </Card>
        </div>

        <div className="overview-column">
          <Card padded={false}>
            <div className="card-padded card-padded-bottom">
              <CardHeader
                title="Pending human review"
                subtitle="Held actions wait here until an operator approves or rejects them."
                icon={ClipboardCheck}
                actions={
                  <Link to="/reviews" className="link-inline">
                    Review queue <ArrowRight size={14} />
                  </Link>
                }
              />
            </div>
            {data.pending_reviews.length === 0 ? (
              <EmptyState
                icon={CheckCircle2}
                title="All clear"
                description="No held messages need human approval right now."
              />
            ) : (
              <div className="list-rows">
                {data.pending_reviews.map((review) => (
                  <Link key={review.id} to="/reviews" className="list-row list-row-link">
                    <div className="list-row-main">
                      <div className="list-row-title">{review.email?.subject || review.file || 'Held message'}</div>
                      <div className="list-row-sub">
                        {review.email?.from_addr || 'unknown sender'} · {formatRelative(review.created_at)}
                      </div>
                      <div className="list-row-reason">{review.reason}</div>
                    </div>
                    <Badge tone="amber" dot>
                      Pending
                    </Badge>
                  </Link>
                ))}
              </div>
            )}
          </Card>

          <Card padded={false}>
            <div className="card-padded card-padded-bottom">
              <CardHeader
                title="Upcoming calendar"
                subtitle="Events from the shared calendar store."
                icon={CalendarDays}
                actions={
                  <Link to="/calendar" className="link-inline">
                    Calendar <ArrowRight size={14} />
                  </Link>
                }
              />
            </div>
            {data.upcoming_events.length === 0 ? (
              <EmptyState icon={CalendarDays} title="No upcoming events" />
            ) : (
              <div className="upcoming-list">
                {data.upcoming_events.map((event) => {
                  const start = parseDate(event.start)
                  return (
                    <div key={`${event.id}-${event.start}`} className="upcoming-item">
                      <div className="date-chip">
                        <span className="date-chip-month">
                          {start ? start.toLocaleDateString(undefined, { month: 'short' }) : '—'}
                        </span>
                        <span className="date-chip-day">{start ? start.getDate() : '—'}</span>
                      </div>
                      <div className="upcoming-body">
                        <div className="upcoming-title">{event.summary}</div>
                        <div className="upcoming-meta">
                          {formatTime(event.start)} – {formatTime(event.end)} ·{' '}
                          {event.source === 'agent' ? 'Booked by Steward' : event.source === 'dashboard' ? 'Created by you' : titleCase(event.source)}
                        </div>
                      </div>
                      <StatusBadge status={event.status} />
                    </div>
                  )
                })}
              </div>
            )}
          </Card>

          <Card>
            <CardHeader title="Run outcomes" subtitle="Distribution across all recorded runs." icon={Zap} />
            <OutcomeChart stats={stats} />
          </Card>

          <Card>
            <CardHeader
              title="Job queue"
              subtitle={data.features.queue_mode === 'vercel' ? 'Vercel Queues + durable row state' : 'Database-backed local queue'}
              icon={Layers}
              actions={
                <Link to="/agent" className="link-inline">
                  Monitor <ArrowRight size={14} />
                </Link>
              }
            />
            <div className="queue-mini-grid">
              <QueueMini label="Pending" value={data.queue.pending} tone="blue" />
              <QueueMini label="Running" value={data.queue.running} tone="violet" />
              <QueueMini label="Completed" value={data.queue.completed} tone="green" />
              <QueueMini label="Dead" value={data.queue.dead} tone={data.queue.dead > 0 ? 'red' : 'slate'} />
            </div>
            <div className="queue-mini-footer">
              <span className="muted-note">{data.queue.due} due now · {data.queue.total} total jobs</span>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={!canControl || busy !== null}
                onClick={() => void runQueue()}
                title={canControl ? 'Process due local jobs or publish pending Vercel jobs' : 'Operator role required'}
              >
                {busy === 'queue' ? <RefreshCw size={14} className="spin" /> : <Zap size={14} />}
                Run queue now
              </button>
            </div>
          </Card>
        </div>
      </div>

      <ConfirmDialog
        open={killOpen}
        onClose={() => setKillOpen(false)}
        onConfirm={() => void runAction('kill', killReason)}
        title="Trigger the kill switch?"
        description={
          <>
            This immediately blocks every sensitive tool call on every serverless instance. New and in-flight
            work stops before the next action; queued jobs wait until you resume the agent.
          </>
        }
        confirmLabel="Trigger kill switch"
        danger
        loading={busy === 'kill'}
      >
        <label className="field">
          <span className="field-label">Reason (optional)</span>
          <input
            className="input"
            value={killReason}
            onChange={(e) => setKillReason(e.target.value)}
            placeholder="e.g. Suspicious sender activity"
            maxLength={200}
          />
        </label>
      </ConfirmDialog>
    </div>
  )
}

function StatCard({
  icon,
  label,
  value,
  hint,
  tone,
  highlight = false,
}: {
  icon: React.ReactNode
  label: string
  value: number
  hint: string
  tone: 'blue' | 'green' | 'amber' | 'red' | 'slate'
  highlight?: boolean
}) {
  return (
    <div className={`stat-card stat-card-${tone} ${highlight ? 'stat-card-highlight' : ''}`}>
      <div className="stat-card-top">
        <span className="stat-icon">{icon}</span>
        <span className="stat-label">{label}</span>
      </div>
      <div className="stat-value">{value}</div>
      <div className="stat-hint">{hint}</div>
    </div>
  )
}

function QueueMini({ label, value, tone }: { label: string; value: number; tone: string }) {
  return (
    <div className={`queue-mini queue-mini-${tone}`}>
      <span className="queue-mini-value">{value}</span>
      <span className="queue-mini-label">{label}</span>
    </div>
  )
}

export function OutcomeTag({ outcome }: { outcome: string }) {
  if (!outcome) return <Badge tone="slate">No outcome</Badge>
  return <StatusBadge status={outcome} dot={false} />
}

function timelineTone(type: string): string {
  if (type === 'run_end') return 'green'
  if (type === 'hold' || type === 'control') return 'amber'
  if (type === 'kill' || type === 'error') return 'red'
  if (type === 'auth') return 'violet'
  return 'blue'
}

function OutcomeChart({ stats }: { stats: OverviewStats }) {
  const order: Array<{ key: string; label: string; tone: 'green' | 'blue' | 'violet' | 'amber' | 'red' | 'slate' }> = [
    { key: 'booked', label: 'Booked', tone: 'green' },
    { key: 'replied_no_slot', label: 'Replied · no slot', tone: 'blue' },
    { key: 'filed', label: 'Filed', tone: 'violet' },
    { key: 'held', label: 'Held for review', tone: 'amber' },
    { key: 'halted', label: 'Halted', tone: 'red' },
    { key: 'failed', label: 'Failed', tone: 'red' },
    { key: 'duplicate', label: 'Duplicate', tone: 'slate' },
  ]
  const known = new Set(order.map((o) => o.key))
  const extra = Object.entries(stats.outcomes).filter(([key]) => !known.has(key))
  const all = [
    ...order.map((o) => ({ ...o, value: stats.outcomes[o.key] || 0 })),
    ...extra.map(([key, value]) => ({ key, label: titleCase(key), tone: 'slate' as const, value })),
  ]
  const total = all.reduce((sum, item) => sum + item.value, 0)
  if (total === 0) {
    return (
      <div className="outcome-empty">
        <CheckCircle2 size={18} />
        <span>No completed runs yet. Outcome distribution will appear here.</span>
      </div>
    )
  }
  return (
    <div className="outcome-chart">
      <SegmentedBar segments={all.map((a) => ({ label: a.label, value: a.value, tone: a.tone }))} />
      <div className="outcome-legend">
        {all
          .filter((a) => a.value > 0)
          .map((a) => (
            <div key={a.key} className="outcome-legend-row">
              <span className={`legend-dot legend-${a.tone}`} />
              <span className="outcome-legend-label">{a.label}</span>
              <span className="outcome-legend-bar">
                <span
                  className={`legend-fill legend-${a.tone}`}
                  style={{ width: `${Math.round((a.value / total) * 100)}%` }}
                />
              </span>
              <span className="outcome-legend-value">{a.value}</span>
            </div>
          ))}
      </div>
    </div>
  )
}

// End of Overview page.
