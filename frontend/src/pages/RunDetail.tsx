import {
  ArrowLeft,
  CheckCircle2,
  Clock,
  Database,
  FileText,
  Inbox,
  ListChecks,
  Mail,
  MessageSquare,
  RefreshCw,
  Send,
  ShieldAlert,
  ShieldCheck,
  Sparkles,
  StickyNote,
} from 'lucide-react'
import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api } from '../lib/api'
import { describeAuditEvent, eventToneClass } from '../lib/events'
import {
  formatCost,
  formatFullDate,
  formatNumber,
  formatRelative,
  titleCase,
} from '../lib/format'
import { useAsync, useDocumentTitle } from '../lib/hooks'
import type { RunDetail as RunDetailData, TraceEvent } from '../lib/types'
import {
  Badge,
  Card,
  CardHeader,
  CopyButton,
  EmptyState,
  ErrorState,
  InlineNotice,
  OutcomeBadge,
  PageHeader,
  RefreshButton,
  Skeleton,
  StatusBadge,
} from '../components/ui'

export default function RunDetail() {
  const { runId = '' } = useParams<{ runId: string }>()
  const detail = useAsync<RunDetailData>(
    (signal) => api.get(`/api/runs/${encodeURIComponent(runId)}`, { signal }),
    [runId],
  )
  const [showRaw, setShowRaw] = useState(false)
  const data = detail.data
  useDocumentTitle(data?.run.subject ? `Run · ${data.run.subject}` : 'Run Detail')

  if (!data && detail.loading) {
    return (
      <div className="page-stack">
        <PageHeader title="Run Detail" subtitle={runId} />
        <Card>
          <Skeleton lines={6} />
        </Card>
      </div>
    )
  }

  if (!data) {
    return (
      <div className="page-stack">
        <PageHeader
          title="Run Detail"
          subtitle={runId}
          actions={
            <Link to="/runs" className="btn btn-secondary btn-sm">
              <ArrowLeft size={14} /> Back to runs
            </Link>
          }
        />
        <ErrorState title="Run could not be loaded" message={detail.error || 'Run not found.'} onRetry={detail.reload} />
      </div>
    )
  }

  const { run, inbound, review, outbox, notes } = data
  const trace = run.trace || {}
  const traceEvents: TraceEvent[] =
    Array.isArray(trace.events) && trace.events.length > 0 ? trace.events : data.events
  const integritySha = trace.integrity?.sha256 || run.trace_sha256 || ''

  return (
    <div className="page-stack">
      <PageHeader
        title={run.subject || run.file || 'Run Detail'}
        subtitle={
          <span className="inline-meta">
            <span className="cell-mono">{run.run_id}</span>
            {run.started_at && <span>{formatRelative(run.started_at)}</span>}
          </span>
        }
        actions={
          <>
            <Link to="/runs" className="btn btn-secondary btn-sm">
              <ArrowLeft size={14} /> All runs
            </Link>
            <RefreshButton onClick={detail.reload} loading={detail.loading} />
          </>
        }
      />

      {detail.error && (
        <InlineNotice tone="warning" title="Refresh failed">
          {detail.error} Showing the last loaded data.
        </InlineNotice>
      )}

      {/* Summary hero */}
      <Card className={`run-hero run-hero-${run.outcome === 'failed' || run.outcome === 'halted' ? 'red' : run.outcome === 'held' ? 'amber' : 'green'}`}>
        <div className="run-hero-head">
          <div className="run-hero-outcome">
            <OutcomeBadge outcome={run.outcome} />
            <StatusBadge status={run.status} />
            <Badge tone="slate">{run.llm || 'llm'} · {run.model || 'model'}</Badge>
          </div>
          <div className="run-hero-id">
            <span className="cell-mono">{run.run_id}</span>
            <CopyButton value={run.run_id} label="Copy run ID" />
          </div>
        </div>
        <p className="run-hero-reason">{run.reason || 'No reason recorded.'}</p>
        <div className="run-metrics-grid">
          <Metric label="Started" value={formatFullDate(run.started_at)} icon={<Clock size={14} />} />
          <Metric label="Finished" value={formatFullDate(run.finished_at)} icon={<CheckCircle2 size={14} />} />
          <Metric label="Steps" value={String(run.steps)} icon={<ListChecks size={14} />} />
          <Metric
            label="Tokens"
            value={`${formatNumber(run.input_tokens)} in · ${formatNumber(run.output_tokens)} out`}
            icon={<Sparkles size={14} />}
          />
          <Metric label="Cost" value={formatCost(run.cost_usd)} icon={<Database size={14} />} />
          <Metric label="Flags" value={String(run.flags.length)} icon={<ShieldAlert size={14} />} />
        </div>
        {integritySha && (
          <div className="trace-integrity">
            <ShieldCheck size={14} />
            <span>Trace integrity SHA-256</span>
            <code>{integritySha}</code>
            <CopyButton value={integritySha} label="Copy trace hash" />
          </div>
        )}
        {run.error && (
          <InlineNotice tone="danger" title="Run error">
            {run.error}
          </InlineNotice>
        )}
      </Card>

      <div className="run-detail-grid">
        <div className="run-detail-main">
          <Card padded={false}>
            <div className="card-padded card-padded-bottom">
              <CardHeader
                title="Execution timeline"
                subtitle={`${traceEvents.length} recorded event(s) from the hash-chained audit log.`}
                icon={ListChecks}
              />
            </div>
            {traceEvents.length === 0 ? (
              <EmptyState icon={ListChecks} title="No trace events" description="This run did not record any audit events." />
            ) : (
              <ol className="trace-timeline">
                {traceEvents.map((event) => (
                  <li key={`${event.seq}-${event.type}`} className={`trace-item trace-${eventToneClass(event.type)}`}>
                    <span className="trace-dot" />
                    <div className="trace-content">
                      <div className="trace-head">
                        <span className="trace-type">{titleCase(event.type)}</span>
                        <span className="trace-summary">{describeAuditEvent(event)}</span>
                        <span className="trace-time" title={event.ts}>
                          {formatRelative(event.ts)}
                        </span>
                      </div>
                      <details className="trace-details">
                        <summary>Event #{event.seq} · {new Date(event.ts).toLocaleTimeString()} · view JSON</summary>
                        <pre className="code-block">{JSON.stringify(event, null, 2)}</pre>
                      </details>
                    </div>
                  </li>
                ))}
              </ol>
            )}
          </Card>

          <Card padded={false}>
            <div className="card-padded card-padded-bottom">
              <CardHeader
                title="Inbound email"
                subtitle="Sanitized view of the message that triggered this run."
                icon={Mail}
                actions={
                  inbound ? (
                    <Link to={`/inbox/${inbound.id}`} className="link-inline">
                      Open in inbox
                    </Link>
                  ) : undefined
                }
              />
            </div>
            {inbound ? (
              <div className="email-card-body">
                <div className="email-meta-grid">
                  <div>
                    <span className="email-meta-label">From</span>
                    <span className="email-meta-value">
                      {inbound.from_name ? `${inbound.from_name} <${inbound.from_addr}>` : inbound.from_addr || 'unknown'}
                    </span>
                  </div>
                  <div>
                    <span className="email-meta-label">Subject</span>
                    <span className="email-meta-value">{inbound.subject || '(no subject)'}</span>
                  </div>
                  <div>
                    <span className="email-meta-label">Received</span>
                    <span className="email-meta-value">{formatFullDate(inbound.received_at)}</span>
                  </div>
                  <div>
                    <span className="email-meta-label">Message-ID</span>
                    <span className="email-meta-value cell-mono">{inbound.message_id}</span>
                  </div>
                </div>
                {(inbound.hidden_count > 0 || inbound.injection_phrases.length > 0) && (
                  <div className="email-warning-stack">
                    {inbound.hidden_count > 0 && (
                      <InlineNotice tone="warning" title={`${inbound.hidden_count} hidden content item(s) stripped`}>
                        Hidden HTML, invisible characters or encoded content was removed before the model or
                        policy saw the message.
                      </InlineNotice>
                    )}
                    {inbound.injection_phrases.length > 0 && (
                      <InlineNotice tone="danger" title="Injection phrases detected">
                        <div className="chip-row">
                          {inbound.injection_phrases.map((p) => (
                            <Badge key={p} tone="red">{p}</Badge>
                          ))}
                        </div>
                      </InlineNotice>
                    )}
                  </div>
                )}
                <div className="visible-text-label">Visible text only</div>
                <pre className="email-body">{inbound.visible_text || inbound.preview || '(empty)'}</pre>
                {inbound.hidden && inbound.hidden.length > 0 && (
                  <details className="details-panel">
                    <summary>Hidden content removed ({inbound.hidden.length})</summary>
                    <ul className="hidden-list">
                      {inbound.hidden.map((h, idx) => (
                        <li key={idx}>
                          <Badge tone="amber">{titleCase(h.kind)}</Badge> <span>{h.text}</span>
                        </li>
                      ))}
                    </ul>
                  </details>
                )}
                {inbound.raw_email && (
                  <>
                    <button type="button" className="btn btn-ghost btn-sm" onClick={() => setShowRaw((v) => !v)}>
                      <FileText size={14} /> {showRaw ? 'Hide raw email source' : 'Show raw email source'}
                    </button>
                    {showRaw && <pre className="code-block raw-email">{inbound.raw_email}</pre>}
                  </>
                )}
              </div>
            ) : (
              <EmptyState
                icon={Inbox}
                title="Inbound message not stored"
                description={`The run references file "${run.file || 'message.eml'}" and Message-ID "${run.message_id || 'none'}".`}
              />
            )}
          </Card>
        </div>

        <div className="run-detail-side">
          {review && (
            <Card className="review-callout">
              <CardHeader
                title="Human review"
                subtitle="This run created or is linked to a review item."
                icon={ShieldAlert}
              />
              <div className="review-callout-body">
                <StatusBadge status={review.status} />
                <p className="review-callout-reason">{review.reason}</p>
                {review.reviewed_by && (
                  <p className="muted-note">
                    Reviewed by {review.reviewed_by} · {formatRelative(review.reviewed_at)}
                  </p>
                )}
                {review.note && <p className="review-note">“{review.note}”</p>}
                <div className="inline-actions">
                  <Link to={`/reviews?id=${encodeURIComponent(review.id)}`} className="btn btn-secondary btn-sm">
                    <ShieldAlert size={14} /> Open review
                  </Link>
                  {review.resolution_run_id && (
                    <Link to={`/runs/${review.resolution_run_id}`} className="btn btn-ghost btn-sm">
                      Resolution run
                    </Link>
                  )}
                </div>
              </div>
            </Card>
          )}

          <Card padded={false}>
            <div className="card-padded card-padded-bottom">
              <CardHeader
                title="Outbox replies"
                subtitle={`${outbox.length} reply draft(s) generated by this run.`}
                icon={Send}
              />
            </div>
            {outbox.length === 0 ? (
              <EmptyState icon={Send} title="No replies sent" description="This run did not write a reply to the outbox." />
            ) : (
              <div className="outbox-list">
                {outbox.map((msg) => (
                  <div key={msg.id} className="outbox-item">
                    <div className="outbox-head">
                      <span className="outbox-to">
                        <MessageSquare size={14} /> To {msg.to_addr}
                      </span>
                      <span className="muted-note">{formatRelative(msg.created_at)}</span>
                    </div>
                    <div className="outbox-subject">{msg.subject}</div>
                    <pre className="outbox-body">{msg.body || msg.preview}</pre>
                    {msg.raw_eml && (
                      <details className="details-panel">
                        <summary>Raw RFC822 message</summary>
                        <pre className="code-block">{msg.raw_eml}</pre>
                      </details>
                    )}
                  </div>
                ))}
              </div>
            )}
          </Card>

          {notes.length > 0 && (
            <Card padded={false}>
              <div className="card-padded card-padded-bottom">
                <CardHeader title="Agent notes" subtitle="Follow-ups and digests filed for you." icon={StickyNote} />
              </div>
              <div className="notes-list">
                {notes.map((note) => (
                  <div key={note.id} className="note-item">
                    <div className="note-head">
                      <Badge tone={note.kind === 'digest' ? 'violet' : 'blue'}>{titleCase(note.kind)}</Badge>
                      <span className="note-title">{note.title}</span>
                    </div>
                    <pre className="note-body">{note.body}</pre>
                  </div>
                ))}
              </div>
            </Card>
          )}

          <Card>
            <CardHeader title="Flags & integrity" subtitle="Sender checks, sanitizer flags and trace hash." icon={ShieldCheck} />
            {run.flags.length === 0 ? (
              <div className="flags-empty">
                <CheckCircle2 size={16} /> No sender or content flags were raised.
              </div>
            ) : (
              <ul className="flag-list">
                {run.flags.map((flag, idx) => (
                  <li key={idx} className="flag-item">
                    <Badge tone={flag.severity === 'block' ? 'red' : flag.severity === 'warn' ? 'amber' : 'blue'}>
                      {flag.severity || 'info'}
                    </Badge>
                    <div>
                      <div className="flag-kind">{titleCase(flag.kind)}</div>
                      <div className="flag-detail">{flag.detail}</div>
                    </div>
                  </li>
                ))}
              </ul>
            )}
            <div className="side-links">
              {inbound && (
                <Link to={`/inbox/${inbound.id}`} className="side-link">
                  <Inbox size={15} /> Inbound message detail
                </Link>
              )}
              <Link to={`/audit?run=${encodeURIComponent(run.run_id)}`} className="side-link">
                <Database size={15} /> Audit events for this run
              </Link>
              {review && (
                <Link to={`/reviews?id=${encodeURIComponent(review.id)}`} className="side-link">
                  <ShieldAlert size={15} /> Human review item
                </Link>
              )}
            </div>
          </Card>
        </div>
      </div>

      {detail.loading && (
        <div className="refreshing-row">
          <RefreshCw size={14} className="spin" /> Updating…
        </div>
      )}
    </div>
  )
}

function Metric({ label, value, icon }: { label: string; value: string; icon: React.ReactNode }) {
  return (
    <div className="run-metric">
      <span className="run-metric-label">
        {icon}
        {label}
      </span>
      <span className="run-metric-value">{value}</span>
    </div>
  )
}
