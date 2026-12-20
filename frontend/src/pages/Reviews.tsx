import {
  AlertTriangle,
  ArrowRight,
  ArrowUpRight,
  CheckCircle2,
  ClipboardCheck,
  Clock,
  Eye,
  EyeOff,
  FileText,
  ListChecks,
  Mail,
  MessageSquare,
  Pencil,
  RefreshCw,
  Search,
  ShieldAlert,
  ShieldCheck,
  ThumbsDown,
  ThumbsUp,
  X,
  XCircle,
} from 'lucide-react'
import { FormEvent, useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import {
  Badge,
  Card,
  CardHeader,
  EmptyState,
  ErrorState,
  InlineNotice,
  Modal,
  PageHeader,
  Pagination,
  PillTabs,
  RefreshButton,
  Skeleton,
  StatusBadge,
} from '../components/ui'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../context/ToastContext'
import { api, errorMessage, qs } from '../lib/api'
import { formatFullDate, formatRelative, localInputToIso, titleCase, toDateTimeLocal } from '../lib/format'
import { useAsync, useDebouncedValue, useDocumentTitle } from '../lib/hooks'
import type {
  AgentStatus,
  ReviewApproveResult,
  ReviewDetail as ReviewDetailData,
  ReviewItem,
  ReviewList,
} from '../lib/types'

const LIMIT = 20

const TABS = [
  { value: 'pending', label: 'Pending' },
  { value: 'approved', label: 'Approved' },
  { value: 'rejected', label: 'Rejected' },
  { value: 'escalated', label: 'Escalated' },
  { value: 'all', label: 'All' },
]

type ReviewActionKind = 'approve' | 'reject' | 'modify' | 'escalate' | 'comment'

const ACTION_LABELS: Record<ReviewActionKind, string> = {
  approve: 'Approve & re-run',
  reject: 'Reject message',
  modify: 'Save draft',
  escalate: 'Escalate',
  comment: 'Add comment',
}

export default function Reviews() {
  useDocumentTitle('Human Review')
  const { can } = useAuth()
  const { toast } = useToast()
  const canReview = can('review')

  const [params, setParams] = useSearchParams()
  const selectedId = params.get('id') || ''
  const tab = params.get('status') || 'pending'
  const statusFilter = tab === 'all' ? '' : tab
  const query = params.get('q') || ''
  const offset = Math.max(0, Number(params.get('offset') || 0) || 0)
  const [searchText, setSearchText] = useState(query)
  const debouncedSearch = useDebouncedValue(searchText, 300)

  const setParam = (patch: Record<string, string | number | null>) => {
    const next = new URLSearchParams(params)
    for (const [key, value] of Object.entries(patch)) {
      if (value === null || value === '' || (key === 'offset' && value === 0)) next.delete(key)
      else next.set(key, String(value))
    }
    setParams(next, { replace: true })
  }

  useEffect(() => {
    if (debouncedSearch !== query) {
      setParam({ q: debouncedSearch || null, offset: null })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debouncedSearch])

  const reviews = useAsync<ReviewList>(
    (signal) =>
      api.get(
        `/api/reviews${qs({
          status: statusFilter || undefined,
          q: query.trim() || undefined,
          limit: LIMIT,
          offset,
        })}`,
        { signal },
      ),
    [statusFilter, query, offset],
  )

  const detail = useAsync<ReviewDetailData | null>(
    (signal) =>
      selectedId
        ? api.get<ReviewDetailData>(`/api/reviews/${encodeURIComponent(selectedId)}`, { signal })
        : Promise.resolve(null),
    [selectedId],
  )

  const agent = useAsync<AgentStatus>((signal) => api.get('/api/agent/status', { signal }), [])

  const [action, setAction] = useState<ReviewActionKind | null>(null)
  const [note, setNote] = useState('')
  const [replyBody, setReplyBody] = useState('')
  const [slotStart, setSlotStart] = useState('')
  const [slotEnd, setSlotEnd] = useState('')
  const [acting, setActing] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [showEmailSource, setShowEmailSource] = useState(false)

  useEffect(() => {
    setShowEmailSource(false)
  }, [selectedId])

  useEffect(() => {
    if (!selectedId && reviews.data && reviews.data.items.length > 0) {
      const first = reviews.data.items[0]
      const next = new URLSearchParams(params)
      next.set('id', first.id)
      setParams(next, { replace: true })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reviews.data, selectedId])

  const data = reviews.data
  const selected: ReviewItem | null = detail.data?.review || null
  const agentStatus = agent.data
  const blockedByAgent =
    agentStatus !== null && (agentStatus.kill_active || agentStatus.state === 'paused' || agentStatus.status === 'paused')
  const pendingCount = data?.pending ?? 0

  const openReview = (id: string) => {
    const next = new URLSearchParams(params)
    next.set('id', id)
    setParams(next, { replace: true })
  }

  const startAction = (kind: ReviewActionKind) => {
    setAction(kind)
    setNote('')
    setReplyBody(selected?.draft?.reply_body || '')
    setSlotStart(toDateTimeLocal(selected?.draft?.slot_start))
    setSlotEnd(toDateTimeLocal(selected?.draft?.slot_end))
    setActionError(null)
  }

  const submitAction = async (e: FormEvent) => {
    e.preventDefault()
    if (!selected || !action) return
    const url = `/api/reviews/${encodeURIComponent(selected.id)}/${action}`
    const body: Record<string, unknown> = { note: note.trim() || undefined }
    if (action === 'modify') {
      const startIso = localInputToIso(slotStart)
      const endIso = localInputToIso(slotEnd)
      if (!replyBody.trim() && !startIso && !endIso) {
        setActionError('Enter a reply body or a slot to modify.')
        return
      }
      if ((startIso && !endIso) || (!startIso && endIso)) {
        setActionError('Provide both the slot start and end.')
        return
      }
      body.reply_body = replyBody.trim() || undefined
      body.slot_start = startIso || undefined
      body.slot_end = endIso || undefined
    }
    if (action === 'comment' && !note.trim()) {
      setActionError('Write a comment first.')
      return
    }
    setActing(true)
    setActionError(null)
    try {
      if (action === 'approve') {
        const res = await api.post<ReviewApproveResult>(url, body)
        if (res.resolved) {
          toast(`Approved — the agent re-ran the message and finished as ${res.result.outcome}.`, 'success')
        } else {
          toast(
            `Approval recorded, but the message is still held: ${res.result.reason || res.result.outcome}`,
            'warning',
          )
        }
      } else if (action === 'reject') {
        await api.post(url, body)
        toast('Review rejected. The message will not be sent or booked.', 'info')
      } else if (action === 'modify') {
        await api.post(url, body)
        toast('Draft saved. Approve the item to apply it.', 'success')
      } else if (action === 'escalate') {
        await api.post(url, body)
        toast('Review escalated to a higher authority.', 'warning')
      } else {
        await api.post(url, { note: note.trim() })
        toast('Comment added.', 'info')
      }
      setAction(null)
      setNote('')
      reviews.reload()
      detail.reload()
      agent.reload()
    } catch (err) {
      setActionError(errorMessage(err))
    } finally {
      setActing(false)
    }
  }

  return (
    <div className="page-stack">
      <PageHeader
        title="Human Review"
        subtitle="Held actions wait here for an operator decision. Approving re-runs the message with your approval attached; safety blocks still apply."
        actions={<RefreshButton onClick={() => { reviews.reload(); detail.reload(); agent.reload() }} loading={reviews.loading} />}
      />

      {!canReview && (
        <InlineNotice tone="info" title="Read-only access">
          Your role can inspect held messages but cannot approve or reject them. Operators and admins can act on the queue.
        </InlineNotice>
      )}

      {canReview && blockedByAgent && (
        <InlineNotice tone="warning" title="Agent is paused or killed">
          New approvals cannot run while the agent is {agentStatus?.kill_active ? 'killed' : 'paused'}. Resume the agent
          from the <Link to="/agent">Agent Monitor</Link> before approving held mail. You can still reject items.
        </InlineNotice>
      )}

      <div className="review-layout">
        <div className="review-list-pane">
          <Card padded={false} className="review-list-card">
            <div className="review-list-head">
              <PillTabs
                options={TABS.map((t) => ({
                  ...t,
                  count: t.value === 'pending' ? pendingCount : undefined,
                }))}
                value={tab}
                onChange={(value) =>
                  setParam({ status: value === 'pending' ? null : value, offset: null, id: null })
                }
              />
              <div className="search-box search-box-sm">
                <Search size={15} />
                <input
                  className="search-input"
                  value={searchText}
                  onChange={(e) => setSearchText(e.target.value)}
                  placeholder="Search held mail…"
                  aria-label="Search reviews"
                />
                {searchText && (
                  <button
                    type="button"
                    className="search-clear"
                    onClick={() => setSearchText('')}
                    aria-label="Clear search"
                  >
                    <X size={13} />
                  </button>
                )}
              </div>
            </div>

            {!data && reviews.loading && (
              <div className="card-padded">
                <Skeleton lines={6} />
              </div>
            )}

            {!data && !reviews.loading && reviews.error && (
              <div className="card-padded">
                <ErrorState message={reviews.error} onRetry={reviews.reload} />
              </div>
            )}

            {data && (
              <>
                {data.items.length === 0 ? (
                  <EmptyState
                    icon={statusFilter === 'pending' ? CheckCircle2 : ClipboardCheck}
                    title={statusFilter === 'pending' && !query ? 'No pending reviews' : 'No review items found'}
                    description={
                      statusFilter === 'pending' && !query
                        ? 'First-contact senders, ambiguous requests and held actions show up here for approval.'
                        : 'Try another tab or clear the search to see more review items.'
                    }
                  />
                ) : (
                  <ul className="review-list">
                    {data.items.map((item) => {
                      const active = item.id === selectedId
                      return (
                        <li key={item.id}>
                          <button
                            type="button"
                            className={`review-list-item ${active ? 'review-list-item-active' : ''}`}
                            onClick={() => openReview(item.id)}
                          >
                            <div className="review-list-item-top">
                              <span className="review-list-subject">
                                {item.email?.subject || item.file || 'Held message'}
                              </span>
                              <StatusBadge status={item.status} dot={false} />
                            </div>
                            <div className="review-list-from">
                              {item.email?.from_name
                                ? `${item.email.from_name} <${item.email.from_addr}>`
                                : item.email?.from_addr || item.message_id}
                            </div>
                            <div className="review-list-reason">{item.reason}</div>
                            <div className="review-list-meta">
                              <span>
                                <Clock size={12} /> {formatRelative(item.created_at)}
                              </span>
                              {item.flags.length > 0 && (
                                <span className="review-flag-count">
                                  <ShieldAlert size={12} /> {item.flags.length} flag{item.flags.length === 1 ? '' : 's'}
                                </span>
                              )}
                            </div>
                          </button>
                        </li>
                      )
                    })}
                  </ul>
                )}
                <Pagination
                  total={data.total}
                  limit={data.limit}
                  offset={data.offset}
                  onChange={(value) => setParam({ offset: value || null })}
                />
              </>
            )}
          </Card>
        </div>

        <div className="review-detail-pane">
          {!selectedId && (
            <Card className="review-placeholder">
              <EmptyState
                icon={ClipboardCheck}
                title="Select a review item"
                description="Choose a held message from the queue to inspect the sanitized email, the reason it was held and take action."
              />
            </Card>
          )}

          {selectedId && !detail.data && detail.loading && (
            <Card>
              <Skeleton lines={8} />
            </Card>
          )}

          {selectedId && !detail.data && !detail.loading && detail.error && (
            <ErrorState
              title="Review item could not be loaded"
              message={detail.error}
              onRetry={detail.reload}
            />
          )}

          {detail.data && selected && (
            <>
              <Card className={`review-hero review-hero-${selected.status}`}>
                <div className="review-hero-head">
                  <div>
                    <div className="review-hero-eyebrow">
                      <StatusBadge status={selected.status} />
                      <span className="cell-mono muted-note">{selected.id}</span>
                    </div>
                    <h2 className="review-hero-title">{selected.email?.subject || selected.file || 'Held message'}</h2>
                    <div className="review-hero-from">
                      {selected.email
                        ? selected.email.from_name
                          ? `${selected.email.from_name} <${selected.email.from_addr}>`
                          : selected.email.from_addr
                        : selected.message_id}
                    </div>
                  </div>
                  {canReview && (
                    <div className="review-hero-actions">
                      {selected.status === 'pending' && (
                        <>
                          <button
                            type="button"
                            className="btn btn-primary"
                            onClick={() => startAction('approve')}
                            disabled={blockedByAgent || acting}
                            title={blockedByAgent ? 'Resume the agent before approving' : 'Approve and re-run'}
                          >
                            <ThumbsUp size={15} /> Approve
                          </button>
                          <button
                            type="button"
                            className="btn btn-secondary"
                            onClick={() => startAction('modify')}
                            disabled={acting}
                          >
                            <Pencil size={15} /> Modify
                          </button>
                          <button
                            type="button"
                            className="btn btn-secondary"
                            onClick={() => startAction('escalate')}
                            disabled={acting}
                          >
                            <ArrowUpRight size={15} /> Escalate
                          </button>
                          <button
                            type="button"
                            className="btn btn-danger-soft"
                            onClick={() => startAction('reject')}
                            disabled={acting}
                          >
                            <ThumbsDown size={15} /> Reject
                          </button>
                        </>
                      )}
                      <button
                        type="button"
                        className="btn btn-ghost"
                        onClick={() => startAction('comment')}
                        disabled={acting}
                      >
                        <MessageSquare size={15} /> Comment
                      </button>
                    </div>
                  )}
                </div>

                <div className="review-reason-box">
                  <ShieldAlert size={16} />
                  <div>
                    <div className="review-reason-label">Why this was held</div>
                    <div className="review-reason-text">{selected.reason || 'Held for human approval.'}</div>
                  </div>
                </div>

                <div className="review-meta-grid">
                  <div>
                    <span className="email-meta-label">Held at</span>
                    <span className="email-meta-value">{formatFullDate(selected.created_at)}</span>
                  </div>
                  <div>
                    <span className="email-meta-label">Email date</span>
                    <span className="email-meta-value">{formatFullDate(selected.email?.date)}</span>
                  </div>
                  <div>
                    <span className="email-meta-label">File</span>
                    <span className="email-meta-value cell-mono">{selected.file}</span>
                  </div>
                  <div>
                    <span className="email-meta-label">Reviewed by</span>
                    <span className="email-meta-value">
                      {selected.reviewed_by
                        ? `${selected.reviewed_by} · ${formatRelative(selected.reviewed_at)}`
                        : 'Not reviewed yet'}
                    </span>
                  </div>
                </div>

                {(selected.reviewed_by || selected.note) && selected.status !== 'pending' && (
                  <div className="review-decision">
                    <div className="review-decision-head">
                      {selected.status === 'approved' ? (
                        <CheckCircle2 size={16} />
                      ) : selected.status === 'rejected' ? (
                        <XCircle size={16} />
                      ) : (
                        <RefreshCw size={16} />
                      )}
                      <span>
                        {selected.status === 'approved' && 'Approved'}
                        {selected.status === 'rejected' && 'Rejected'}
                        {selected.status === 'pending' && 'Reviewed — still held'}
                        {selected.reviewed_by ? ` by ${selected.reviewed_by}` : ''}
                        {selected.reviewed_at ? ` · ${formatRelative(selected.reviewed_at)}` : ''}
                      </span>
                    </div>
                    {selected.note && <p className="review-note">“{selected.note}”</p>}
                    {selected.resolution_run_id && (
                      <div className="review-decision-links">
                        <Link to={`/runs/${selected.resolution_run_id}`} className="btn btn-secondary btn-sm">
                          <ListChecks size={14} /> Resolution run
                        </Link>
                        {selected.resolution_outcome && (
                          <Badge tone={selected.resolution_outcome === 'held' ? 'amber' : 'green'}>
                            {titleCase(selected.resolution_outcome)}
                          </Badge>
                        )}
                      </div>
                    )}
                  </div>
                )}

                {selected.draft && (
                  <InlineNotice tone="info" title="Operator draft (applied on approval)">
                    {selected.draft.reply_body && <p className="review-note">{selected.draft.reply_body}</p>}
                    {selected.draft.slot_start && (
                      <p className="muted-note">
                        Slot: {formatFullDate(selected.draft.slot_start)} → {formatFullDate(selected.draft.slot_end)}
                      </p>
                    )}
                  </InlineNotice>
                )}

                {selected.status === 'pending' && selected.reviewed_by && (
                  <InlineNotice tone="warning" title="Approval recorded, but still held">
                    {selected.reviewed_by} approved this item, yet the re-run stayed held
                    {selected.resolution_run_id ? (
                      <>
                        {' '}
                        with outcome <strong>{titleCase(selected.resolution_outcome || 'held')}</strong>.{' '}
                        <Link to={`/runs/${selected.resolution_run_id}`}>View the run</Link> for the remaining block.
                      </>
                    ) : (
                      '.'
                    )}
                  </InlineNotice>
                )}
              </Card>

              {detail.data.run && (
                <Card className="review-run-strip">
                  <div className="review-run-strip-info">
                    <span className="review-run-strip-label">Original run</span>
                    <span className="cell-mono">{detail.data.run.run_id}</span>
                    <StatusBadge status={detail.data.run.outcome} />
                    <span className="muted-note">
                      {detail.data.run.steps} steps · {formatRelative(detail.data.run.started_at)}
                    </span>
                  </div>
                  <Link to={`/runs/${detail.data.run.run_id}`} className="link-inline">
                    Open trace <ArrowRight size={14} />
                  </Link>
                </Card>
              )}

              <Card padded={false}>
                <div className="card-padded card-padded-bottom">
                  <CardHeader
                    title="Held email content"
                    subtitle="Sanitized view stored with the review. Hidden content was stripped before the model saw it."
                    icon={Mail}
                    actions={
                      selected.email?.visible_text && selected.email.visible_text.length > 1400 ? (
                        <button
                          type="button"
                          className="btn btn-ghost btn-sm"
                          onClick={() => setShowEmailSource((v) => !v)}
                        >
                          {showEmailSource ? <EyeOff size={14} /> : <Eye size={14} />}
                          {showEmailSource ? 'Collapse' : 'Show full'}
                        </button>
                      ) : undefined
                    }
                  />
                </div>

                <div className="email-card-body">
                  {selected.email ? (
                    <>
                      {selected.email.visible_text ? (
                        <pre
                          className={`email-body ${!showEmailSource && selected.email.visible_text.length > 1400 ? 'email-body-clamped' : ''}`}
                        >
                          {selected.email.visible_text}
                        </pre>
                      ) : (
                        <p className="muted-note">No visible text was stored for this message.</p>
                      )}
                      {selected.email.truncated && (
                        <p className="muted-note">List preview was truncated; the full stored text is shown above.</p>
                      )}
                      {selected.email.injection_phrases.length > 0 && (
                        <div className="review-inline-chips">
                          <span className="muted-note">Injection phrases:</span>
                          {selected.email.injection_phrases.map((p) => (
                            <Badge key={p} tone="red">
                              {p}
                            </Badge>
                          ))}
                        </div>
                      )}
                      {selected.email.hidden.length > 0 && (
                        <details className="details-panel">
                          <summary>Hidden content removed ({selected.email.hidden.length})</summary>
                          <ul className="hidden-list">
                            {selected.email.hidden.map((h, idx) => (
                              <li key={idx}>
                                <Badge tone="amber">{titleCase(h.kind)}</Badge>
                                <span className="hidden-text">{h.text}</span>
                              </li>
                            ))}
                          </ul>
                        </details>
                      )}
                    </>
                  ) : (
                    <EmptyState
                      icon={FileText}
                      title="Email body unavailable"
                      description="The stored raw email could not be parsed for this review item."
                    />
                  )}
                </div>
              </Card>

              {selected.flags.length > 0 && (
                <Card>
                  <CardHeader title="Flags attached to this hold" subtitle="Sender checks, validation and policy signals." icon={ShieldCheck} />
                  <ul className="flag-list">
                    {selected.flags.map((flag, idx) => (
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
                  <p className="card-footnote">
                    Blocking flags (failed sender verification, credential requests, unparseable content) still hold
                    the action after approval. Only the first-contact / approval gate is lifted by an operator decision.
                  </p>
                </Card>
              )}

              {detail.data.actions.length > 0 && (
                <Card>
                  <CardHeader title="Review activity" subtitle="Every decision recorded on this item." icon={ListChecks} />
                  <ul className="flag-list">
                    {detail.data.actions.map((entry) => (
                      <li key={entry.id} className="flag-item">
                        <Badge tone={entry.action === 'approve' ? 'green' : entry.action === 'reject' ? 'red' : entry.action === 'escalate' ? 'amber' : 'blue'}>
                          {titleCase(entry.action)}
                        </Badge>
                        <div>
                          <div className="flag-kind">
                            {entry.actor} · {formatRelative(entry.created_at)}
                          </div>
                          {entry.note && <div className="flag-detail">{entry.note}</div>}
                        </div>
                      </li>
                    ))}
                  </ul>
                </Card>
              )}
            </>
          )}
        </div>
      </div>

      <Modal
        open={action !== null}
        onClose={() => !acting && setAction(null)}
        title={
          action === 'approve'
            ? 'Approve held action'
            : action === 'reject'
              ? 'Reject held action'
              : action === 'modify'
                ? 'Modify the proposed action'
                : action === 'escalate'
                  ? 'Escalate this review'
                  : 'Add a comment'
        }
        subtitle={
          action === 'approve'
            ? 'The agent re-runs this message with your approval attached. Safety gates still apply.'
            : action === 'reject'
              ? 'The item is closed without running the agent. You can leave a note explaining why.'
              : action === 'modify'
                ? 'Your edits are stored as a draft and applied when you approve. The slot is still checked against the calendar and the clock.'
                : action === 'escalate'
                  ? 'The item leaves the pending queue and stays held until a higher authority acts.'
                  : 'The comment is recorded on the item; the decision does not change.'
        }
        size="md"
        footer={
          <>
            <button type="button" className="btn btn-secondary" disabled={acting} onClick={() => setAction(null)}>
              Cancel
            </button>
            <button
              type="submit"
              form="review-action-form"
              className={`btn ${
                action === 'approve' || action === 'modify'
                  ? 'btn-primary'
                  : action === 'reject'
                    ? 'btn-danger'
                    : 'btn-secondary'
              }`}
              disabled={acting}
            >
              {acting ? (
                <RefreshCw size={14} className="spin" />
              ) : action === 'approve' ? (
                <ThumbsUp size={14} />
              ) : action === 'reject' ? (
                <ThumbsDown size={14} />
              ) : action === 'modify' ? (
                <Pencil size={14} />
              ) : action === 'escalate' ? (
                <ArrowUpRight size={14} />
              ) : (
                <MessageSquare size={14} />
              )}
              {acting ? 'Working…' : action ? ACTION_LABELS[action] : ''}
            </button>
          </>
        }
      >
        <form id="review-action-form" className="form-stack" onSubmit={(e) => void submitAction(e)}>
          {selected && (
            <div className="modal-context">
              <div className="cell-strong">{selected.email?.subject || selected.file || 'Held message'}</div>
              <div className="cell-sub">{selected.email?.from_addr || selected.message_id}</div>
            </div>
          )}
          {action === 'approve' && blockedByAgent && (
            <InlineNotice tone="warning" title="Agent paused or killed">
              Resume the agent first — approval will be refused while it is paused or killed.
            </InlineNotice>
          )}
          {action === 'approve' && (
            <InlineNotice tone="info">
              Approval lifts the first-contact gate only. If the re-run is still blocked (for example a failed sender
              check or a credential request), the item stays pending with your decision recorded.
            </InlineNotice>
          )}
          {action === 'modify' && (
            <>
              <label className="field">
                <span className="field-label">Reply body (optional)</span>
                <textarea
                  className="textarea"
                  rows={5}
                  value={replyBody}
                  onChange={(e) => setReplyBody(e.target.value)}
                  placeholder="Leave empty to keep the agent's templated reply."
                  maxLength={8000}
                  disabled={acting}
                />
              </label>
              <label className="field">
                <span className="field-label">Slot start (optional)</span>
                <input
                  type="datetime-local"
                  className="input"
                  value={slotStart}
                  onChange={(e) => setSlotStart(e.target.value)}
                  disabled={acting}
                />
              </label>
              <label className="field">
                <span className="field-label">Slot end (optional)</span>
                <input
                  type="datetime-local"
                  className="input"
                  value={slotEnd}
                  onChange={(e) => setSlotEnd(e.target.value)}
                  disabled={acting}
                />
              </label>
            </>
          )}
          <label className="field">
            <span className="field-label">
              {action === 'comment'
                ? 'Comment'
                : action === 'escalate'
                  ? 'Reason for escalation (optional)'
                  : 'Decision note (optional)'}
            </span>
            <textarea
              className="textarea"
              rows={4}
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder={
                action === 'approve'
                  ? 'e.g. Known contact — happy to take this meeting.'
                  : action === 'reject'
                    ? 'e.g. Spam / suspicious request.'
                    : action === 'comment'
                      ? 'e.g. Checked with the team; they know this sender.'
                      : action === 'escalate'
                        ? 'e.g. Needs an admin decision.'
                        : 'e.g. Move this to Thursday morning instead.'
              }
              maxLength={2000}
              disabled={acting}
            />
            <span className="field-hint">Stored on the review item and in the audit trail.</span>
          </label>
          {actionError && (
            <div className="form-error" role="alert">
              <AlertTriangle size={15} /> {actionError}
            </div>
          )}
        </form>
      </Modal>
    </div>
  )
}
