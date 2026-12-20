import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock,
  FileUp,
  Inbox as InboxIcon,
  Mail,
  Paperclip,
  Plus,
  RefreshCw,
  Search,
  ShieldAlert,
  Upload,
  X,
} from 'lucide-react'
import { FormEvent, useRef, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import {
  Badge,
  Card,
  ConfirmDialog,
  EmptyState,
  ErrorState,
  InlineNotice,
  Modal,
  PageHeader,
  Pagination,
  RefreshButton,
  Skeleton,
  StatusBadge,
  Toggle,
} from '../components/ui'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../context/ToastContext'
import { api, errorMessage, qs } from '../lib/api'
import { formatFullDate, formatRelative, titleCase } from '../lib/format'
import { useAsync, useDebouncedValue, useDocumentTitle } from '../lib/hooks'
import type { InboxList, InboundMessage, IngestResult } from '../lib/types'

const LIMIT = 25

const STATUS_OPTIONS = [
  { value: '', label: 'All statuses' },
  { value: 'queued', label: 'Queued' },
  { value: 'processing', label: 'Processing' },
  { value: 'processed', label: 'Processed' },
  { value: 'held', label: 'Held for review' },
  { value: 'failed', label: 'Failed' },
  { value: 'halted', label: 'Halted' },
  { value: 'rejected', label: 'Rejected' },
]

const OUTCOME_OPTIONS = [
  { value: '', label: 'All outcomes' },
  { value: 'booked', label: 'Booked' },
  { value: 'replied_no_slot', label: 'Replied · no slot' },
  { value: 'filed', label: 'Filed' },
  { value: 'held', label: 'Held' },
  { value: 'halted', label: 'Halted' },
  { value: 'failed', label: 'Failed' },
]

const SAMPLE_EMAIL = `From: Jordan Lee <jordan@example.com>
To: owner@example.com
Subject: Quick intro call next week?

Hi, I'd love to find 30 minutes to talk about a potential partnership. Are you free Tuesday afternoon?

Thanks,
Jordan`

function readFileAsBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      const result = String(reader.result || '')
      const comma = result.indexOf(',')
      resolve(comma >= 0 ? result.slice(comma + 1) : result)
    }
    reader.onerror = () => reject(new Error('Could not read that file.'))
    reader.readAsDataURL(file)
  })
}

export default function Inbox() {
  useDocumentTitle('Email Inbox')
  const { can } = useAuth()
  const { toast } = useToast()
  const navigate = useNavigate()
  const canWrite = can('inbox')

  const [status, setStatus] = useState('')
  const [outcome, setOutcome] = useState('')
  const [query, setQuery] = useState('')
  const [offset, setOffset] = useState(0)
  const debouncedQuery = useDebouncedValue(query, 300)

  const inbox = useAsync<InboxList>(
    (signal) =>
      api.get(
        `/api/inbox${qs({
          status: status || undefined,
          outcome: outcome || undefined,
          q: debouncedQuery.trim() || undefined,
          limit: LIMIT,
          offset,
        })}`,
        { signal },
      ),
    [status, outcome, debouncedQuery, offset],
  )

  const [ingestOpen, setIngestOpen] = useState(false)
  const [ingestMode, setIngestMode] = useState<'paste' | 'upload'>('paste')
  const [ingestContent, setIngestContent] = useState('')
  const [ingestBase64, setIngestBase64] = useState('')
  const [ingestFilename, setIngestFilename] = useState('message.eml')
  const [ingestNow, setIngestNow] = useState(true)
  const [ingesting, setIngesting] = useState(false)
  const [ingestError, setIngestError] = useState<string | null>(null)
  const fileRef = useRef<HTMLInputElement>(null)

  const [busyId, setBusyId] = useState<string | null>(null)
  const [processTarget, setProcessTarget] = useState<InboundMessage | null>(null)

  const data = inbox.data
  const counts = data?.counts || {}
  const hasFilters = Boolean(status || outcome || query.trim())

  const clearFilters = () => {
    setStatus('')
    setOutcome('')
    setQuery('')
    setOffset(0)
  }

  const resetIngest = () => {
    setIngestContent('')
    setIngestBase64('')
    setIngestFilename('message.eml')
    setIngestNow(true)
    setIngestError(null)
    setIngestMode('paste')
  }

  const onFileChosen = async (file: File | undefined) => {
    if (!file) return
    setIngestError(null)
    try {
      if (file.size > 2_000_000) {
        setIngestError('That file is larger than the 2 MB ingestion limit.')
        return
      }
      const b64 = await readFileAsBase64(file)
      setIngestBase64(b64)
      setIngestFilename(file.name || 'message.eml')
    } catch (err) {
      setIngestError(errorMessage(err))
    }
  }

  const submitIngest = async (e: FormEvent) => {
    e.preventDefault()
    setIngestError(null)
    if (ingestMode === 'paste' && !ingestContent.trim()) {
      setIngestError('Paste the raw email source first.')
      return
    }
    if (ingestMode === 'upload' && !ingestBase64) {
      setIngestError('Choose an .eml file to upload.')
      return
    }
    setIngesting(true)
    try {
      const payload =
        ingestMode === 'paste'
          ? { content: ingestContent, filename: ingestFilename || 'message.eml', process_now: ingestNow }
          : { content_base64: ingestBase64, filename: ingestFilename || 'message.eml', process_now: ingestNow }
      const result = await api.post<IngestResult>('/api/inbox/ingest', payload)
      if (result.duplicate) {
        toast('That message is already in the inbox (same Message-ID).', 'info')
      } else if (result.result) {
        toast(`Message ingested and processed: ${result.result.outcome}.`, 'success')
      } else {
        toast('Message ingested and queued for processing.', 'success')
      }
      setIngestOpen(false)
      resetIngest()
      setOffset(0)
      inbox.reload()
    } catch (err) {
      setIngestError(errorMessage(err))
    } finally {
      setIngesting(false)
    }
  }

  const processMessage = async (message: InboundMessage) => {
    setBusyId(message.id)
    try {
      const out = await api.post<{ job: { id: string; status: string } }>(
        `/api/inbox/${encodeURIComponent(message.id)}/process`,
      )
      toast(`Re-queued for processing (job ${out.job.status}).`, 'success')
      setProcessTarget(null)
      inbox.reload()
    } catch (err) {
      toast(errorMessage(err), 'error')
    } finally {
      setBusyId(null)
    }
  }

  return (
    <div className="page-stack">
      <PageHeader
        title="Email Inbox"
        subtitle="Inbound mail after sanitization: inspect what the agent saw, ingest new messages and retry failures."
        actions={
          <>
            <RefreshButton onClick={inbox.reload} loading={inbox.loading} />
            {canWrite && (
              <button
                type="button"
                className="btn btn-primary"
                onClick={() => {
                  resetIngest()
                  setIngestOpen(true)
                }}
              >
                <Plus size={15} /> Ingest email
              </button>
            )}
          </>
        }
      />

      {!canWrite && (
        <InlineNotice tone="info" title="Read-only access">
          Your role can inspect the inbox but cannot ingest or reprocess messages. Ask an operator or admin for access.
        </InlineNotice>
      )}

      <div className="mini-stat-row">
        <MiniStat label="Total" value={data ? data.total : 0} tone="slate" />
        <MiniStat label="Queued" value={counts.queued || 0} tone="blue" icon={<Clock size={14} />} />
        <MiniStat label="Processed" value={counts.processed || 0} tone="green" icon={<CheckCircle2 size={14} />} />
        <MiniStat label="Held" value={counts.held || 0} tone="amber" icon={<ShieldAlert size={14} />} />
        <MiniStat label="Failed / halted" value={(counts.failed || 0) + (counts.halted || 0)} tone="red" icon={<AlertTriangle size={14} />} />
      </div>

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
              placeholder="Search subject, sender, message ID or body…"
              aria-label="Search inbox"
            />
            {query && (
              <button
                type="button"
                className="search-clear"
                onClick={() => {
                  setQuery('')
                  setOffset(0)
                }}
                aria-label="Clear search"
              >
                <X size={14} />
              </button>
            )}
          </div>
          <select
            className="select"
            value={status}
            onChange={(e) => {
              setStatus(e.target.value)
              setOffset(0)
            }}
            aria-label="Filter by status"
          >
            {STATUS_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
          <select
            className="select"
            value={outcome}
            onChange={(e) => {
              setOutcome(e.target.value)
              setOffset(0)
            }}
            aria-label="Filter by outcome"
          >
            {OUTCOME_OPTIONS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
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

      {!data && inbox.loading && (
        <Card>
          <Skeleton lines={8} />
        </Card>
      )}

      {!data && !inbox.loading && inbox.error && <ErrorState message={inbox.error} onRetry={inbox.reload} />}

      {data && (
        <Card padded={false}>
          {inbox.error && <div className="inline-banner">Refresh failed: {inbox.error}</div>}
          {data.items.length === 0 ? (
            <EmptyState
              icon={Mail}
              title={hasFilters ? 'No messages match these filters' : 'Inbox is empty'}
              description={
                hasFilters
                  ? 'Try a different search term or clear the filters to see every message.'
                  : canWrite
                    ? 'Ingest a raw email or upload an .eml file to see the agent process it.'
                    : 'No email has been ingested into this workspace yet.'
              }
              action={
                hasFilters ? (
                  <button type="button" className="btn btn-secondary btn-sm" onClick={clearFilters}>
                    Clear filters
                  </button>
                ) : canWrite ? (
                  <button
                    type="button"
                    className="btn btn-primary btn-sm"
                    onClick={() => {
                      resetIngest()
                      setIngestOpen(true)
                    }}
                  >
                    <Plus size={14} /> Ingest your first email
                  </button>
                ) : undefined
              }
            />
          ) : (
            <>
              <div className="table-wrap">
                <table className="table table-clickable table-inbox">
                  <thead>
                    <tr>
                      <th>Message</th>
                      <th>Status</th>
                      <th>Outcome</th>
                      <th>Received</th>
                      <th>Flags</th>
                      <th className="cell-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.items.map((msg) => {
                      const retryable = ['queued', 'failed', 'halted'].includes(msg.status) && canWrite
                      return (
                        <tr key={msg.id} onClick={() => navigate(`/inbox/${msg.id}`)}>
                          <td>
                            <div className="cell-strong">{msg.subject || '(no subject)'}</div>
                            <div className="cell-sub">
                              {msg.from_name ? `${msg.from_name} <${msg.from_addr}>` : msg.from_addr || 'unknown sender'}
                            </div>
                            <div className="cell-preview">{msg.preview}</div>
                          </td>
                          <td>
                            <div className="stack-y-xs">
                              <StatusBadge status={msg.status} />
                              {msg.status === 'held' && (
                                <Link
                                  to="/reviews"
                                  className="link-inline link-xs"
                                  onClick={(e) => e.stopPropagation()}
                                >
                                  Review queue
                                </Link>
                              )}
                            </div>
                          </td>
                          <td>
                            {msg.outcome ? (
                              <Badge
                                tone={
                                  msg.outcome === 'booked'
                                    ? 'green'
                                    : msg.outcome === 'filed'
                                      ? 'violet'
                                      : msg.outcome === 'held'
                                        ? 'amber'
                                        : msg.outcome === 'failed' || msg.outcome === 'halted'
                                          ? 'red'
                                          : 'blue'
                                }
                              >
                                {titleCase(msg.outcome)}
                              </Badge>
                            ) : (
                              <span className="muted-note">—</span>
                            )}
                            {msg.reason && <div className="cell-sub cell-clamp-2">{msg.reason}</div>}
                          </td>
                          <td>
                            <div title={formatFullDate(msg.received_at)}>{formatRelative(msg.received_at)}</div>
                            <div className="cell-sub cell-mono">{msg.filename}</div>
                          </td>
                          <td>
                            <div className="chip-row">
                              {msg.hidden_count > 0 && (
                                <Badge tone="amber">
                                  <Paperclip size={11} /> {msg.hidden_count} hidden
                                </Badge>
                              )}
                              {msg.injection_phrases.length > 0 && (
                                <Badge tone="red">
                                  <ShieldAlert size={11} /> injection
                                </Badge>
                              )}
                              {msg.flags.length > 0 && (
                                <Badge tone={msg.flags.some((f) => f.severity === 'block') ? 'red' : 'amber'}>
                                  {msg.flags.length} flag{msg.flags.length === 1 ? '' : 's'}
                                </Badge>
                              )}
                              {msg.hidden_count === 0 && msg.injection_phrases.length === 0 && msg.flags.length === 0 && (
                                <span className="muted-note">Clean</span>
                              )}
                            </div>
                          </td>
                          <td className="cell-right">
                            <div className="row-actions">
                              {retryable && (
                                <button
                                  type="button"
                                  className="btn btn-secondary btn-xs"
                                  disabled={busyId === msg.id}
                                  onClick={(e) => {
                                    e.stopPropagation()
                                    setProcessTarget(msg)
                                  }}
                                >
                                  {busyId === msg.id ? (
                                    <RefreshCw size={12} className="spin" />
                                  ) : (
                                    <RefreshCw size={12} />
                                  )}
                                  Process
                                </button>
                              )}
                              {msg.run_id && (
                                <Link
                                  to={`/runs/${msg.run_id}`}
                                  className="btn btn-ghost btn-xs"
                                  onClick={(e) => e.stopPropagation()}
                                >
                                  Run
                                </Link>
                              )}
                              <Link
                                to={`/inbox/${msg.id}`}
                                className="row-arrow"
                                onClick={(e) => e.stopPropagation()}
                                aria-label={`Open message ${msg.subject || msg.id}`}
                              >
                                <ArrowRight size={16} />
                              </Link>
                            </div>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
              <Pagination total={data.total} limit={data.limit} offset={data.offset} onChange={setOffset} />
            </>
          )}
        </Card>
      )}

      {inbox.loading && data && (
        <div className="refreshing-row">
          <RefreshCw size={14} className="spin" /> Updating…
        </div>
      )}

      {/* Ingest modal */}
      <Modal
        open={ingestOpen}
        onClose={() => {
          if (!ingesting) setIngestOpen(false)
        }}
        title="Ingest email"
        subtitle="Store an RFC822 message in the inbox and hand it to the agent."
        size="lg"
        footer={
          <>
            <button
              type="button"
              className="btn btn-secondary"
              disabled={ingesting}
              onClick={() => setIngestOpen(false)}
            >
              Cancel
            </button>
            <button type="submit" form="ingest-form" className="btn btn-primary" disabled={ingesting}>
              {ingesting ? <RefreshCw size={14} className="spin" /> : <Upload size={14} />}
              {ingesting ? 'Ingesting…' : ingestNow ? 'Ingest & process' : 'Ingest & queue'}
            </button>
          </>
        }
      >
        <form id="ingest-form" className="form-stack" onSubmit={(e) => void submitIngest(e)} noValidate>
          <div className="segmented-control" role="tablist" aria-label="Ingestion source">
            <button
              type="button"
              role="tab"
              aria-selected={ingestMode === 'paste'}
              className={`segmented-btn ${ingestMode === 'paste' ? 'segmented-btn-active' : ''}`}
              onClick={() => {
                setIngestMode('paste')
                setIngestError(null)
              }}
            >
              <Mail size={14} /> Paste raw email
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={ingestMode === 'upload'}
              className={`segmented-btn ${ingestMode === 'upload' ? 'segmented-btn-active' : ''}`}
              onClick={() => {
                setIngestMode('upload')
                setIngestError(null)
              }}
            >
              <FileUp size={14} /> Upload .eml file
            </button>
          </div>

          {ingestMode === 'paste' ? (
            <label className="field">
              <span className="field-label">
                Raw email source
                <button
                  type="button"
                  className="link-inline link-xs field-inline-action"
                  onClick={() => {
                    setIngestContent(SAMPLE_EMAIL)
                    setIngestFilename('intro-email.eml')
                  }}
                >
                  Use sample
                </button>
              </span>
              <textarea
                className="textarea code-textarea"
                rows={9}
                value={ingestContent}
                onChange={(e) => setIngestContent(e.target.value)}
                placeholder={'From: Name <name@example.com>\nSubject: Meeting request\n\nHello…'}
                spellCheck={false}
              />
              <span className="field-hint">
                Headers such as From, Subject and Message-ID are parsed automatically. Hidden HTML and
                prompt-injection phrases are stripped before the agent or policy engine sees the message.
              </span>
            </label>
          ) : (
            <div className="field">
              <span className="field-label">Email file</span>
              <div
                className={`upload-drop ${ingestBase64 ? 'upload-drop-ready' : ''}`}
                onClick={() => fileRef.current?.click()}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') fileRef.current?.click()
                }}
                role="button"
                tabIndex={0}
              >
                <input
                  ref={fileRef}
                  type="file"
                  accept=".eml,message/rfc822,text/plain"
                  className="sr-only"
                  onChange={(e) => void onFileChosen(e.target.files?.[0])}
                />
                <FileUp size={22} />
                {ingestBase64 ? (
                  <div>
                    <div className="cell-strong">{ingestFilename}</div>
                    <div className="cell-sub">File loaded. Click to choose a different file.</div>
                  </div>
                ) : (
                  <div>
                    <div className="cell-strong">Choose an .eml file</div>
                    <div className="cell-sub">Raw RFC822 email, up to 2 MB.</div>
                  </div>
                )}
              </div>
            </div>
          )}

          <label className="field">
            <span className="field-label">Filename</span>
            <input
              className="input"
              value={ingestFilename}
              onChange={(e) => setIngestFilename(e.target.value)}
              maxLength={200}
              placeholder="message.eml"
            />
          </label>

          <div className="switch-row">
            <div>
              <div className="switch-title">Process immediately</div>
              <div className="switch-desc">
                Run the agent as part of ingestion. When off, the message stays queued for the job worker.
              </div>
            </div>
            <Toggle checked={ingestNow} onChange={setIngestNow} label="Process immediately" />
          </div>

          {ingestError && (
            <div className="form-error" role="alert">
              {ingestError}
            </div>
          )}
        </form>
      </Modal>

      <ConfirmDialog
        open={processTarget !== null}
        onClose={() => !busyId && setProcessTarget(null)}
        onConfirm={() => {
          if (processTarget) void processMessage(processTarget)
        }}
        title="Process this message?"
        description={
          <>
            Steward will enqueue a new job for{' '}
            <strong>{processTarget?.subject || processTarget?.filename || 'this message'}</strong> and run it
            through every safety gate. This creates a new recorded run.
          </>
        }
        confirmLabel={processTarget?.status === 'queued' ? 'Queue processing' : 'Reprocess message'}
        loading={busyId !== null}
      />
    </div>
  )
}

function MiniStat({
  label,
  value,
  tone,
  icon,
}: {
  label: string
  value: number
  tone: 'slate' | 'blue' | 'green' | 'amber' | 'red'
  icon?: React.ReactNode
}) {
  return (
    <div className={`mini-stat mini-stat-${tone}`}>
      <span className="mini-stat-icon">{icon || <InboxIcon size={14} />}</span>
      <div>
        <div className="mini-stat-value">{value}</div>
        <div className="mini-stat-label">{label}</div>
      </div>
    </div>
  )
}
