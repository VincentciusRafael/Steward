import {
  Activity,
  Ban,
  CheckCircle2,
  Clock,
  Cpu,
  Layers,
  ListChecks,
  Play,
  RefreshCw,
  RotateCcw,
  Server,
  ShieldCheck,
  Square,
  Zap,
} from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../context/ToastContext'
import { api, errorMessage } from '../lib/api'
import { formatFullDate, formatRelative, statusTone, titleCase } from '../lib/format'
import { useAsync, useDocumentTitle, useInterval } from '../lib/hooks'
import type {
  AgentStatus,
  JobList,
  Paged,
  QueueJob,
  RunItem,
  SettingsPayload,
} from '../lib/types'
import {
  Badge,
  Card,
  CardHeader,
  ConfirmDialog,
  EmptyState,
  ErrorState,
  InlineNotice,
  OutcomeBadge,
  PageHeader,
  RefreshButton,
  Skeleton,
  StatusBadge,
} from '../components/ui'

interface MonitorData {
  status: AgentStatus
  settings: SettingsPayload
  jobs: JobList
  runs: Paged<RunItem>
}

export default function AgentMonitor() {
  useDocumentTitle('Agent Monitor')
  const { can } = useAuth()
  const { toast } = useToast()
  const resource = useAsync<MonitorData>(async (signal) => {
    const [status, settings, jobs, runs] = await Promise.all([
      api.get<AgentStatus>('/api/agent/status', { signal }),
      api.get<SettingsPayload>('/api/settings', { signal }),
      api.get<JobList>('/api/jobs?limit=15', { signal }),
      api.get<Paged<RunItem>>('/api/runs?limit=6', { signal }),
    ])
    return { status, settings, jobs, runs }
  }, [])

  const [busy, setBusy] = useState<string | null>(null)
  const [killOpen, setKillOpen] = useState(false)
  const [killReason, setKillReason] = useState('')

  useInterval(() => {
    if (document.visibilityState === 'visible' && busy === null) resource.reload()
  }, 15000)

  const data = resource.data
  const canControl = can('control')

  const action = async (name: 'start' | 'stop' | 'resume' | 'kill') => {
    setBusy(name)
    try {
      if (name === 'kill') {
        await api.post<AgentStatus>('/api/agent/kill', { reason: killReason || undefined })
        toast('Kill switch triggered. Sensitive tool calls are blocked.', 'warning')
        setKillOpen(false)
        setKillReason('')
      } else {
        await api.post<AgentStatus>(`/api/agent/${name}`)
        const labels: Record<string, string> = {
          start: 'Agent started.',
          stop: 'Agent paused.',
          resume: 'Kill switch cleared — agent resumed.',
        }
        toast(labels[name], 'success')
      }
      resource.reload()
    } catch (err) {
      toast(errorMessage(err), 'error')
    } finally {
      setBusy(null)
    }
  }

  const tickQueue = async () => {
    setBusy('tick')
    try {
      const out = await api.post<{ result: { mode?: string; count?: number; published?: number } }>('/api/jobs/tick')
      const r = out.result
      toast(
        r.mode === 'vercel'
          ? `Published ${r.published ?? 0} pending job(s) to Vercel.`
          : `Processed ${r.count ?? 0} due job(s).`,
        'success',
      )
      resource.reload()
    } catch (err) {
      toast(errorMessage(err), 'error')
    } finally {
      setBusy(null)
    }
  }

  const retryJob = async (job: QueueJob) => {
    setBusy(`job-${job.id}`)
    try {
      const out = await api.post<{ job: QueueJob }>(`/api/jobs/${job.id}/retry`)
      toast(`Job ${out.job.id.slice(0, 8)} is ${out.job.status}.`, 'success')
      resource.reload()
    } catch (err) {
      toast(errorMessage(err), 'error')
    } finally {
      setBusy(null)
    }
  }

  if (!data && resource.loading) {
    return (
      <div className="page-stack">
        <PageHeader title="Agent Monitor" subtitle="Loading agent status, guardrails and queue…" />
        <Card>
          <Skeleton lines={5} />
        </Card>
        <div className="two-col">
          <Card>
            <Skeleton lines={4} />
          </Card>
          <Card>
            <Skeleton lines={4} />
          </Card>
        </div>
      </div>
    )
  }

  if (!data) {
    return (
      <div className="page-stack">
        <PageHeader title="Agent Monitor" subtitle="Control and observe the running agent." />
        <ErrorState message={resource.error || 'Unable to load agent status.'} onRetry={resource.reload} />
      </div>
    )
  }

  const { status, settings, jobs, runs } = data
  const tone = statusTone(status.status)
  const kill = status.kill_active
  const values = settings.settings
  const envInfo = settings.environment

  return (
    <div className="page-stack">
      <PageHeader
        title="Agent Monitor"
        subtitle="Control the agent, verify its safety gates and watch the durable job queue."
        actions={<RefreshButton onClick={resource.reload} loading={resource.loading} />}
      />

      {resource.error && (
        <InlineNotice tone="warning" title="Refresh failed">
          {resource.error} Showing the last loaded data.
        </InlineNotice>
      )}

      <Card className={`monitor-status-card monitor-status-${tone}`}>
        <div className="monitor-status-head">
          <div className={`agent-orb orb-${tone}`}>
            <Activity size={26} />
          </div>
          <div className="monitor-status-copy">
            <div className="agent-hero-eyebrow">
              <span className={`status-dot status-${tone}`} />
              Current state
            </div>
            <h2 className="agent-hero-title">
              {status.status === 'running' && 'Agent is running'}
              {status.status === 'paused' && 'Agent is paused'}
              {status.status === 'killed' && 'Agent is killed'}
              {!['running', 'paused', 'killed'].includes(status.status) && titleCase(status.status)}
            </h2>
            <p className="agent-hero-desc">
              {status.status === 'running' && 'The queue dispatches work through every safety gate before any tool runs.'}
              {status.status === 'paused' && 'Jobs are deferred without consuming retry attempts until you start the agent again.'}
              {status.status === 'killed' && (
                <>
                  Kill switch reason: <strong>{status.kill_reason || 'kill switch'}</strong>
                  {status.kill_updated_by ? ` · by ${status.kill_updated_by}` : ''}
                  {status.kill_updated_at ? ` · ${formatFullDate(status.kill_updated_at)}` : ''}
                </>
              )}
            </p>
          </div>
          <div className="monitor-controls">
            {status.status === 'running' && (
              <button
                type="button"
                className="btn btn-secondary"
                disabled={!canControl || busy !== null}
                onClick={() => void action('stop')}
              >
                {busy === 'stop' ? <RefreshCw size={15} className="spin" /> : <Square size={14} />}
                Pause
              </button>
            )}
            {status.status === 'paused' && (
              <button
                type="button"
                className="btn btn-primary"
                disabled={!canControl || busy !== null}
                onClick={() => void action('start')}
              >
                {busy === 'start' ? <RefreshCw size={15} className="spin" /> : <Play size={14} />}
                Start
              </button>
            )}
            {kill && (
              <button
                type="button"
                className="btn btn-primary"
                disabled={!canControl || busy !== null}
                onClick={() => void action('resume')}
              >
                {busy === 'resume' ? <RefreshCw size={15} className="spin" /> : <Play size={14} />}
                Resume
              </button>
            )}
            {!kill && (
              <button
                type="button"
                className="btn btn-danger-soft"
                disabled={!canControl || busy !== null}
                onClick={() => setKillOpen(true)}
              >
                <Ban size={14} /> Kill switch
              </button>
            )}
          </div>
        </div>

        {!canControl && (
          <div className="monitor-readonly-note">
            <ShieldCheck size={14} /> You are signed in with read-only access to agent controls. Operators and admins can start, pause, resume or kill the agent.
          </div>
        )}

        {!status.llm.available && (
          <InlineNotice tone="warning" title="LLM provider unavailable">
            Provider <strong>{status.llm.provider}</strong> is selected but not configured on the server. New runs will fail safe and be held for review.
          </InlineNotice>
        )}

        <div className="detail-grid monitor-detail-grid">
          <DetailItem icon={<Cpu size={15} />} label="LLM provider" value={`${status.llm.provider} · ${status.llm.model}`}>
            <Badge tone={status.llm.available ? 'green' : 'red'} dot>
              {status.llm.available ? 'Available' : 'Unavailable'}
            </Badge>
          </DetailItem>
          <DetailItem icon={<Server size={15} />} label="Runtime queue">
            <Badge tone={envInfo.queue_mode === 'vercel' ? 'violet' : 'blue'}>
              {envInfo.queue_mode === 'vercel' ? 'Vercel Queues' : 'Local database queue'}
            </Badge>
            {envInfo.workflows_enabled && <Badge tone="cyan">Workflows</Badge>}
            {envInfo.blob_enabled && <Badge tone="cyan">Blob storage</Badge>}
          </DetailItem>
          <DetailItem icon={<ShieldCheck size={15} />} label="Kill switch">
            <Badge tone={status.kill_active ? 'red' : 'green'} dot>
              {status.kill_active ? 'Active' : 'Clear'}
            </Badge>
            {status.kill_updated_by && <span className="muted-note">by {status.kill_updated_by}</span>}
          </DetailItem>
          <DetailItem icon={<Clock size={15} />} label="Environment">
            <Badge tone={status.environment === 'production' ? 'violet' : 'slate'}>{status.environment}</Badge>
            <span className="muted-note">{envInfo.database} · session {Math.round(envInfo.session_ttl_sec / 3600)}h</span>
          </DetailItem>
        </div>
      </Card>

      <div className="two-col two-col-wide-right">
        <Card>
          <CardHeader
            title="Safety gates"
            subtitle="Live guardrails applied to every run and tool call."
            icon={ShieldCheck}
          />
          <div className="gate-list">
            <GateRow label="Kill switch checked before every tool" ok={!kill} value={kill ? 'Active' : 'Clear'} />
            <GateRow
              label="First-contact replies"
              ok
              value={values.allow_first_contact ? 'Allowed' : 'Require human approval'}
            />
            <GateRow label="Max agent steps per run" ok value={`${values.max_steps}`} />
            <GateRow label="Run timeout" ok value={`${values.run_timeout_sec}s`} />
            <GateRow label="Replies per hour limit" ok value={`${values.max_replies_per_hour}`} />
            <GateRow label="Bookings per day limit" ok value={`${values.max_bookings_per_day}`} />
            <GateRow label="Default timezone" ok value={values.default_timezone} />
          </div>
          <div className="guardrail-chips">
            <Badge tone="green" dot>Sanitizer</Badge>
            <Badge tone="green" dot>Sender checks</Badge>
            <Badge tone="green" dot>Slot validation</Badge>
            <Badge tone="green" dot>Policy engine</Badge>
            <Badge tone="green" dot>Audit chain</Badge>
            <Badge tone="green" dot>Kill switch</Badge>
          </div>
          <p className="card-footnote">
            Core safety modules run unchanged in front of every action: prompt-injection and hidden-content sanitizing,
            sender verification, slot/ICS validation, rate and step policy, and the database-backed kill switch.
          </p>
        </Card>

        <Card padded={false}>
          <div className="card-padded card-padded-bottom">
            <CardHeader
              title="Job queue"
              subtitle="Idempotent jobs with leases, retries and dead-lettering."
              icon={Layers}
              actions={
                <div className="inline-actions">
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    disabled={!canControl || busy !== null}
                    onClick={() => void tickQueue()}
                    title={canControl ? 'Process due jobs / publish pending jobs' : 'Operator role required'}
                  >
                    {busy === 'tick' ? <RefreshCw size={14} className="spin" /> : <Zap size={14} />}
                    Run queue now
                  </button>
                </div>
              }
            />
          </div>
          <div className="queue-stats-grid">
            <QueueStat label="Pending" value={jobs.stats.pending} tone="blue" />
            <QueueStat label="Due now" value={jobs.stats.due} tone="cyan" />
            <QueueStat label="Running" value={jobs.stats.running} tone="violet" />
            <QueueStat label="Completed" value={jobs.stats.completed} tone="green" />
            <QueueStat label="Dead" value={jobs.stats.dead} tone={jobs.stats.dead > 0 ? 'red' : 'slate'} />
          </div>
          {jobs.items.length === 0 ? (
            <EmptyState
              icon={CheckCircle2}
              title="Queue is empty"
              description="Ingest an email or retry an inbox message to enqueue a job."
            />
          ) : (
            <div className="table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>Job</th>
                    <th>Status</th>
                    <th>Attempts</th>
                    <th>Timing</th>
                    <th>Result / error</th>
                    <th />
                  </tr>
                </thead>
                <tbody>
                  {jobs.items.map((job) => {
                    const retryable = job.status === 'dead' || job.status === 'pending'
                    const resultObj = job.result as Record<string, unknown> | null
                    const summary = job.last_error
                      ? job.last_error
                      : resultObj && (resultObj.outcome || resultObj.run_id)
                        ? `${String(resultObj.outcome || '')}${resultObj.run_id ? ` · ${String(resultObj.run_id)}` : ''}`
                        : job.status === 'pending'
                          ? `Due ${formatRelative(job.run_after)}`
                          : '—'
                    return (
                      <tr key={job.id}>
                        <td>
                          <div className="cell-strong">{titleCase(job.type)}</div>
                          <div className="cell-mono">{job.id.slice(0, 12)}</div>
                        </td>
                        <td>
                          <StatusBadge status={job.status} />
                        </td>
                        <td className="cell-mono">
                          {job.attempts}/{job.max_attempts}
                        </td>
                        <td>
                          <div>{formatRelative(job.created_at)}</div>
                          <div className="cell-sub">updated {formatRelative(job.updated_at)}</div>
                        </td>
                        <td className="cell-wrap">
                          <span className={job.last_error ? 'text-danger' : 'cell-sub'}>{summary}</span>
                        </td>
                        <td>
                          {retryable && canControl && (
                            <button
                              type="button"
                              className="btn btn-secondary btn-xs"
                              disabled={busy !== null}
                              onClick={() => void retryJob(job)}
                            >
                              {busy === `job-${job.id}` ? <RefreshCw size={12} className="spin" /> : <RotateCcw size={12} />}
                              Retry
                            </button>
                          )}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      </div>

      <Card padded={false}>
        <div className="card-padded card-padded-bottom">
          <CardHeader
            title="Latest runs"
            subtitle="The most recent executions recorded by the runner."
            icon={ListChecks}
            actions={
              <Link to="/runs" className="link-inline">
                All runs
              </Link>
            }
          />
        </div>
        {runs.items.length === 0 ? (
          <EmptyState icon={Activity} title="No runs yet" description="Runs will appear as messages are processed." />
        ) : (
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th>Run</th>
                  <th>Outcome</th>
                  <th>LLM</th>
                  <th>Steps</th>
                  <th>Started</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {runs.items.map((run) => (
                  <tr key={run.run_id}>
                    <td>
                      <div className="cell-strong">{run.subject || run.file}</div>
                      <div className="cell-sub">{run.from_addr || 'unknown sender'}</div>
                    </td>
                    <td>
                      <OutcomeBadge outcome={run.outcome} />
                    </td>
                    <td className="cell-sub">
                      {run.llm} · {run.model}
                    </td>
                    <td className="cell-mono">{run.steps}</td>
                    <td>{formatRelative(run.started_at)}</td>
                    <td className="cell-right">
                      <Link to={`/runs/${run.run_id}`} className="btn btn-ghost btn-xs">
                        Open
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <ConfirmDialog
        open={killOpen}
        onClose={() => setKillOpen(false)}
        onConfirm={() => void action('kill')}
        title="Trigger the kill switch?"
        description="Every sensitive tool call is blocked before it runs, on every instance. In-flight runs stop and jobs wait until you resume."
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
            placeholder="e.g. Suspicious activity"
            maxLength={200}
          />
        </label>
      </ConfirmDialog>
    </div>
  )
}

function DetailItem({
  icon,
  label,
  value,
  children,
}: {
  icon: React.ReactNode
  label: string
  value?: string
  children?: React.ReactNode
}) {
  return (
    <div className="detail-item">
      <div className="detail-item-label">
        {icon}
        <span>{label}</span>
      </div>
      {value && <div className="detail-item-value">{value}</div>}
      {children && <div className="detail-item-extra">{children}</div>}
    </div>
  )
}

function GateRow({ label, ok, value }: { label: string; ok: boolean; value: string }) {
  return (
    <div className="gate-row">
      <span className="gate-label">{label}</span>
      <span className={`gate-value ${ok ? 'gate-ok' : 'gate-bad'}`}>
        {ok ? <ShieldCheck size={14} /> : <Ban size={14} />}
        {value}
      </span>
    </div>
  )
}

function QueueStat({ label, value, tone }: { label: string; value: number; tone: string }) {
  return (
    <div className={`queue-stat queue-stat-${tone}`}>
      <span className="queue-stat-value">{value}</span>
      <span className="queue-stat-label">{label}</span>
    </div>
  )
}
