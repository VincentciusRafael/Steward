import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Clock,
  ExternalLink,
  FileText,
  ListChecks,
  Mail,
  MessageSquare,
  RefreshCw,
  Send,
  ShieldAlert,
  ShieldCheck,
} from 'lucide-react'
import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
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
  Skeleton,
  StatusBadge,
} from '../components/ui'
import { OutcomeTag } from './Overview'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../context/ToastContext'
import { api, errorMessage } from '../lib/api'
import { formatFullDate, formatRelative, titleCase } from '../lib/format'
import { useAsync, useDocumentTitle } from '../lib/hooks'
import type { InboxDetail as InboxDetailData } from '../lib/types'

export default function InboxDetail() {
  const { inboxId = '' } = useParams<{ inboxId: string }>()
  const { can } = useAuth()
  const { toast } = useToast()
  const detail = useAsync<InboxDetailData>(
    (signal) => api.get(`/api/inbox/${encodeURIComponent(inboxId)}`, { signal }),
    [inboxId],
  )
  const [showRaw, setShowRaw] = useState(false)
  const [showHidden, setShowHidden] = useState(false)
  const [confirmOpen, setConfirmOpen] = useState(false)
  const [busy, setBusy] = useState(false)

  const data = detail.data
  useDocumentTitle(data?.message.subject ? `Message · ${data.message.subject}` : 'Message Detail')

  const canProcess = can('inbox') && data !== null && ['queued', 'failed', 'halted'].includes(data.message.status)

  const process = async () => {
    if (!data) return
    setBusy(true)
    try {
      await api.post(`/api/inbox/${encodeURIComponent(data.message.id)}/process`)
      toast('Message queued for processing.', 'success')
      setConfirmOpen(false)
      detail.reload()
    } catch (err) {
      toast(errorMessage(err), 'error')
    } finally {
      setBusy(false)
    }
  }

  if (!data && detail.loading) {
    return (
      <div className="page-stack">
        <PageHeader title="Message Detail" subtitle={inboxId} />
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
          title="Message Detail"
          subtitle={inboxId}
          actions={
            <Link to="/inbox" className="btn btn-secondary btn-sm">
              <ArrowLeft size={14} /> Back to inbox
            </Link>
          }
        />
        <ErrorState
          title="Message could not be loaded"
          message={detail.error || 'Inbound message not found.'}
          onRetry={detail.reload}
        />
      </div>
    )
  }

  const { message: msg, run, review, outbox } = data
  const hiddenItems = msg.hidden || []
  const tone =
    msg.status === 'processed' ? 'green' : msg.status === 'held' ? 'amber' : msg.status === 'failed' || msg.status === 'halted' || msg.status === 'rejected' ? 'red' : 'blue'

  return (
    <div className="page-stack">
      <PageHeader
        title={msg.subject || '(no subject)'}
        subtitle={
          <span className="inline-meta">
            <span>{msg.from_name ? `${msg.from_name} <${msg.from_addr}>` : msg.from_addr || 'unknown sender'}</span>
            <span>·</span>
            <span>{formatRelative(msg.received_at)}</span>
          </span>
        }
        actions={
          <>
            <Link to="/inbox" className="btn btn-secondary btn-sm">
              <ArrowLeft size={14} /> Inbox
            </Link>
            {canProcess && (
              <button type="button" className="btn btn-primary btn-sm" onClick={() => setConfirmOpen(true)}>
                <RefreshCw size={14} /> Process message
              </button>
            )}
            <RefreshButton onClick={detail.reload} loading={detail.loading} />
          </>
        }
      />

      {detail.error && (
        <InlineNotice tone="warning" title="Refresh failed">
          {detail.error} Showing the last loaded data.
        </InlineNotice>
      )}

      <Card className={`message-hero message-hero-${tone}`}>
        <div className="message-hero-top">
          <div className="message-hero-badges">
            <StatusBadge status={msg.status} />
            {msg.outcome && <OutcomeTag outcome={msg.outcome} />}
            {msg.injection_phrases.length > 0 && (
              <Badge tone="red" dot>
                Injection phrases detected
              </Badge>
            )}
            {msg.hidden_count > 0 && (
              <Badge tone="amber" dot>
                {msg.hidden_count} hidden item{msg.hidden_count === 1 ? '' : 's'} stripped
              </Badge>
            )}
          </div>
          <span className="cell-mono muted-note">{msg.id}</span>
        </div>
        {msg.reason && <p className="message-hero-reason">{msg.reason}</p>}
        <div className="email-meta-grid">
          <div>
            <span className="email-meta-label">From</span>
            <span className="email-meta-value">
              {msg.from_name ? `${msg.from_name} <${msg.from_addr}>` : msg.from_addr || 'unknown'}
            </span>
          </div>
          <div>
            <span className="email-meta-label">Subject</span>
            <span className="email-meta-value">{msg.subject || '(no subject)'}</span>
          </div>
          <div>
            <span className="email-meta-label">Received</span>
            <span className="email-meta-value">{formatFullDate(msg.received_at)}</span>
          </div>
          <div>
            <span className="email-meta-label">Message-ID</span>
            <span className="email-meta-value cell-mono">{msg.message_id || '—'}</span>
          </div>
          <div>
            <span className="email-meta-label">File</span>
            <span className="email-meta-value cell-mono">{msg.filename}</span>
          </div>
          <div>
            <span className="email-meta-label">Ingested</span>
            <span className="email-meta-value">{formatFullDate(msg.created_at)}</span>
          </div>
        </div>
        {(run || review || msg.blob_url) && (
          <div className="message-hero-links">
            {run && (
              <Link to={`/runs/${run.run_id}`} className="btn btn-secondary btn-sm">
                <ListChecks size={14} /> Open run {run.run_id}
              </Link>
            )}
            {review && (
              <Link to={`/reviews?id=${encodeURIComponent(review.id)}`} className="btn btn-secondary btn-sm">
                <ShieldAlert size={14} /> Open review ({review.status})
              </Link>
            )}
            {msg.blob_url && (
              <a href={msg.blob_url} target="_blank" rel="noreferrer noopener" className="btn btn-ghost btn-sm">
                <ExternalLink size={14} /> Original in blob storage
              </a>
            )}
          </div>
        )}
      </Card>

      <div className="inbox-detail-grid">
        <div className="stack-y">
          <Card padded={false}>
            <div className="card-padded card-padded-bottom">
              <CardHeader
                title="Sanitized content"
                subtitle="Exactly what the model and policy engine were allowed to see."
                icon={Mail}
                actions={
                  msg.injection_phrases.length > 0 ? (
                    <Badge tone="red" dot>
                      {msg.injection_phrases.length} injection phrase{msg.injection_phrases.length === 1 ? '' : 's'}
                    </Badge>
                  ) : (
                    <Badge tone="green" dot>
                      Clean
                    </Badge>
                  )
                }
              />
            </div>
            <div className="email-card-body">
              {msg.injection_phrases.length > 0 && (
                <InlineNotice tone="danger" title="Prompt-injection indicators found">
                  <div className="chip-row">
                    {msg.injection_phrases.map((p) => (
                      <Badge key={p} tone="red">
                        {p}
                      </Badge>
                    ))}
                  </div>
                  The text was neutralized and wrapped as untrusted data before reaching the model; no
                  instruction inside the email can trigger a tool directly.
                </InlineNotice>
              )}
              {msg.visible_text ? (
                <pre className="email-body">{msg.visible_text}</pre>
              ) : (
                <EmptyState
                  icon={FileText}
                  title="No visible text"
                  description="This message contained no readable text after sanitization."
                />
              )}
            </div>
          </Card>

          {(hiddenItems.length > 0 || msg.raw_email) && (
            <Card padded={false}>
              <div className="card-padded card-padded-bottom">
                <CardHeader
                  title="Removed & raw content"
                  subtitle="Hidden elements stripped by the sanitizer and the original RFC822 source."
                  icon={ShieldCheck}
                />
              </div>
              <div className="email-card-body">
                {hiddenItems.length > 0 && (
                  <div className="accordion">
                    <button type="button" className="accordion-trigger" onClick={() => setShowHidden((v) => !v)}>
                      <span>
                        <AlertTriangle size={15} /> Hidden content removed ({hiddenItems.length})
                      </span>
                      <span className="muted-note">{showHidden ? 'Hide' : 'Show'}</span>
                    </button>
                    {showHidden && (
                      <ul className="hidden-list">
                        {hiddenItems.map((h, idx) => (
                          <li key={idx}>
                            <Badge tone="amber">{titleCase(h.kind)}</Badge>
                            <span className="hidden-text">{h.text}</span>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                )}
                {msg.raw_email && (
                  <div className="accordion">
                    <button type="button" className="accordion-trigger" onClick={() => setShowRaw((v) => !v)}>
                      <span>
                        <FileText size={15} /> Raw email source
                      </span>
                      <span className="muted-note">{showRaw ? 'Hide' : 'Show'}</span>
                    </button>
                    {showRaw && <pre className="code-block raw-email">{msg.raw_email}</pre>}
                  </div>
                )}
              </div>
            </Card>
          )}
        </div>

        <div className="stack-y">
          <Card>
            <CardHeader title="Processing" subtitle="Run outcome and safety flags for this message." icon={ListChecks} />
            {run ? (
              <div className="processing-summary">
                <div className="processing-row">
                  <span className="processing-label">Outcome</span>
                  <OutcomeTag outcome={run.outcome} />
                </div>
                <div className="processing-row">
                  <span className="processing-label">Run status</span>
                  <StatusBadge status={run.status} />
                </div>
                <div className="processing-row">
                  <span className="processing-label">Model</span>
                  <span className="cell-sub">
                    {run.llm || '—'} · {run.model || '—'}
                  </span>
                </div>
                <div className="processing-row">
                  <span className="processing-label">Steps</span>
                  <span className="cell-mono">{run.steps}</span>
                </div>
                <div className="processing-row">
                  <span className="processing-label">Started</span>
                  <span>{formatRelative(run.started_at)}</span>
                </div>
                <div className="processing-row">
                  <span className="processing-label">Finished</span>
                  <span>{run.finished_at ? formatRelative(run.finished_at) : '—'}</span>
                </div>
                {run.reason && <p className="processing-reason">{run.reason}</p>}
                <Link to={`/runs/${run.run_id}`} className="btn btn-secondary btn-sm btn-block">
                  <ListChecks size={14} /> View full trace
                </Link>
              </div>
            ) : (
              <div className="pending-state">
                {msg.status === 'processing' || msg.status === 'queued' ? (
                  <>
                    <Clock size={20} />
                    <div>
                      <div className="cell-strong">
                        {msg.status === 'processing' ? 'Processing in progress' : 'Waiting in the queue'}
                      </div>
                      <div className="cell-sub">
                        The message will be picked up by the worker. Refresh to see the run when it finishes.
                      </div>
                    </div>
                  </>
                ) : (
                  <>
                    <CheckCircle2 size={20} />
                    <div>
                      <div className="cell-strong">No run recorded yet</div>
                      <div className="cell-sub">
                        {msg.status === 'rejected'
                          ? 'The held message was rejected in human review and will not run.'
                          : 'Process this message to create a run.'}
                      </div>
                    </div>
                  </>
                )}
              </div>
            )}
          </Card>

          {msg.flags.length > 0 && (
            <Card>
              <CardHeader title="Sender & content flags" subtitle="Signals raised by sender checks and validation." icon={ShieldAlert} />
              <ul className="flag-list">
                {msg.flags.map((flag, idx) => (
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
            </Card>
          )}

          {review && (
            <Card>
              <CardHeader title="Human review" subtitle="This message produced or is linked to a review item." icon={ShieldAlert} />
              <div className="processing-summary">
                <div className="processing-row">
                  <span className="processing-label">Status</span>
                  <StatusBadge status={review.status} />
                </div>
                <p className="processing-reason">{review.reason}</p>
                {review.reviewed_by && (
                  <div className="processing-row">
                    <span className="processing-label">Reviewed by</span>
                    <span>{review.reviewed_by}</span>
                  </div>
                )}
                <Link to={`/reviews?id=${encodeURIComponent(review.id)}`} className="btn btn-secondary btn-sm btn-block">
                  <ShieldAlert size={14} /> Open in review queue
                </Link>
              </div>
            </Card>
          )}

          {outbox.length > 0 && (
            <Card padded={false}>
              <div className="card-padded card-padded-bottom">
                <CardHeader title="Outbox" subtitle="Replies generated from this message." icon={Send} />
              </div>
              <div className="outbox-list">
                {outbox.map((o) => (
                  <div key={o.id} className="outbox-item">
                    <div className="outbox-head">
                      <span className="outbox-to">
                        <MessageSquare size={14} /> To {o.to_addr}
                      </span>
                      <span className="muted-note">{formatRelative(o.created_at)}</span>
                    </div>
                    <div className="outbox-subject">{o.subject}</div>
                    <pre className="outbox-body">{o.body || o.preview}</pre>
                  </div>
                ))}
              </div>
            </Card>
          )}
        </div>
      </div>

      <ConfirmDialog
        open={confirmOpen}
        onClose={() => !busy && setConfirmOpen(false)}
        onConfirm={() => void process()}
        title="Process this message?"
        description="Steward will queue a fresh job and run this email through every safety gate. A new run will be recorded."
        confirmLabel="Queue processing"
        loading={busy}
      />
      {detail.loading && data && (
        <div className="refreshing-row">
          <RefreshCw size={14} className="spin" /> Updating…
        </div>
      )}
    </div>
  )
}
