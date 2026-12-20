import {
  AlertTriangle,
  CalendarDays,
  CalendarPlus,
  ChevronLeft,
  ChevronRight,
  Clock,
  Pencil,
  Plus,
  RefreshCw,
  Repeat,
  Trash2,
} from 'lucide-react'
import { FormEvent, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import {
  Badge,
  Card,
  CardHeader,
  ConfirmDialog,
  EmptyState,
  ErrorState,
  InlineNotice,
  Modal,
  PageHeader,
  RefreshButton,
  Skeleton,
  StatusBadge,
} from '../components/ui'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../context/ToastContext'
import { api, errorMessage, qs } from '../lib/api'
import {
  formatDayHeading,
  formatMonthHeading,
  formatTime,
  isoDateKey,
  localInputToIso,
  parseDate,
  toDateTimeLocal,
} from '../lib/format'
import { useAsync, useDocumentTitle } from '../lib/hooks'
import type { CalendarEvent, CalendarList } from '../lib/types'

const WEEKDAYS = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']

const STATUS_OPTIONS: Array<{ value: string; label: string }> = [
  { value: 'TENTATIVE', label: 'Tentative' },
  { value: 'CONFIRMED', label: 'Confirmed' },
  { value: 'CANCELLED', label: 'Cancelled' },
]

const RRULE_PRESETS: Array<{ label: string; value: string }> = [
  { label: 'Does not repeat', value: '' },
  { label: 'Daily', value: 'FREQ=DAILY' },
  { label: 'Weekly', value: 'FREQ=WEEKLY' },
  { label: 'Weekdays', value: 'FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR' },
  { label: 'Monthly', value: 'FREQ=MONTHLY' },
]

interface EventFormState {
  summary: string
  start: string
  end: string
  status: string
  rrule: string
}

function startOfMonthGrid(cursor: Date): Date {
  const first = new Date(cursor.getFullYear(), cursor.getMonth(), 1)
  return new Date(first.getFullYear(), first.getMonth(), first.getDate() - first.getDay())
}

function defaultFormForDay(day: Date): EventFormState {
  const start = new Date(day.getFullYear(), day.getMonth(), day.getDate(), 10, 0, 0, 0)
  const end = new Date(day.getFullYear(), day.getMonth(), day.getDate(), 10, 30, 0, 0)
  return {
    summary: '',
    start: toDateTimeLocal(start.toISOString()),
    end: toDateTimeLocal(end.toISOString()),
    status: 'TENTATIVE',
    rrule: '',
  }
}

function formFromEvent(event: CalendarEvent): EventFormState {
  return {
    summary: event.summary,
    start: toDateTimeLocal(event.start),
    end: toDateTimeLocal(event.end),
    status: event.status,
    rrule: event.rrule || '',
  }
}

function eventTone(event: CalendarEvent): 'green' | 'amber' | 'red' | 'blue' | 'violet' {
  if (event.status === 'CANCELLED') return 'red'
  if (event.source === 'agent') return 'green'
  if (event.source === 'dashboard') return 'blue'
  return 'violet'
}

export default function Calendar() {
  useDocumentTitle('Calendar')
  const { can } = useAuth()
  const { toast } = useToast()
  const canEdit = can('calendar')

  const [cursor, setCursor] = useState<Date>(() => {
    const now = new Date()
    return new Date(now.getFullYear(), now.getMonth(), 1)
  })
  const [selectedKey, setSelectedKey] = useState<string>(() => isoDateKey(new Date()))

  const gridStart = useMemo(() => startOfMonthGrid(cursor), [cursor])
  const gridEnd = useMemo(
    () => new Date(gridStart.getFullYear(), gridStart.getMonth(), gridStart.getDate() + 42),
    [gridStart],
  )

  const calendar = useAsync<CalendarList>(
    (signal) =>
      api.get(
        `/api/calendar${qs({
          start: gridStart.toISOString(),
          end: gridEnd.toISOString(),
        })}`,
        { signal },
      ),
    [gridStart.getTime(), gridEnd.getTime()],
  )

  const [modalOpen, setModalOpen] = useState(false)
  const [editing, setEditing] = useState<CalendarEvent | null>(null)
  const [form, setForm] = useState<EventFormState>(() => defaultFormForDay(new Date()))
  const [formError, setFormError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<CalendarEvent | null>(null)
  const [deleting, setDeleting] = useState(false)

  const items = calendar.data?.items || []

  const byDay = useMemo(() => {
    const map = new Map<string, CalendarEvent[]>()
    for (const item of items) {
      const start = parseDate(item.start)
      if (!start) continue
      const key = isoDateKey(start)
      const list = map.get(key)
      if (list) list.push(item)
      else map.set(key, [item])
    }
    return map
  }, [items])

  const days = useMemo(() => {
    const out: Date[] = []
    for (let i = 0; i < 42; i += 1) {
      out.push(new Date(gridStart.getFullYear(), gridStart.getMonth(), gridStart.getDate() + i))
    }
    return out
  }, [gridStart])

  const todayKey = isoDateKey(new Date())
  const selectedDate = useMemo(() => {
    const [y, m, d] = selectedKey.split('-').map((n) => Number(n))
    if (!y || !m || !d) return new Date()
    return new Date(y, m - 1, d)
  }, [selectedKey])
  const selectedEvents = byDay.get(selectedKey) || []

  const moveMonth = (delta: number) => {
    setCursor((prev) => new Date(prev.getFullYear(), prev.getMonth() + delta, 1))
  }

  const goToday = () => {
    const now = new Date()
    setCursor(new Date(now.getFullYear(), now.getMonth(), 1))
    setSelectedKey(isoDateKey(now))
  }

  const openCreate = (day?: Date) => {
    setEditing(null)
    setForm(defaultFormForDay(day || selectedDate))
    setFormError(null)
    setModalOpen(true)
  }

  const openEdit = (event: CalendarEvent) => {
    setEditing(event)
    setForm(formFromEvent(event))
    setFormError(null)
    setModalOpen(true)
  }

  const closeModal = () => {
    if (saving) return
    setModalOpen(false)
    setFormError(null)
  }

  const submit = async (e: FormEvent) => {
    e.preventDefault()
    setFormError(null)
    const summary = form.summary.trim()
    if (!summary) {
      setFormError('Add a title for this event.')
      return
    }
    const startIso = localInputToIso(form.start)
    const endIso = localInputToIso(form.end)
    if (!startIso || !endIso) {
      setFormError('Choose both a start and an end time.')
      return
    }
    if (new Date(endIso).getTime() <= new Date(startIso).getTime()) {
      setFormError('The end time must be after the start time.')
      return
    }
    setSaving(true)
    try {
      const payload = {
        summary,
        start: startIso,
        end: endIso,
        status: form.status,
        rrule: form.rrule.trim() ? form.rrule.trim() : null,
      }
      if (editing) {
        await api.patch<CalendarEvent>(`/api/calendar/${encodeURIComponent(editing.id)}`, payload)
        toast('Event updated.', 'success')
      } else {
        await api.post<CalendarEvent>('/api/calendar', payload)
        toast('Event created on the calendar.', 'success')
      }
      setModalOpen(false)
      calendar.reload()
    } catch (err) {
      setFormError(errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  const confirmDelete = async () => {
    if (!deleteTarget) return
    setDeleting(true)
    try {
      await api.del(`/api/calendar/${encodeURIComponent(deleteTarget.id)}`)
      toast('Event deleted.', 'success')
      setDeleteTarget(null)
      setModalOpen(false)
      calendar.reload()
    } catch (err) {
      toast(errorMessage(err), 'error')
    } finally {
      setDeleting(false)
    }
  }

  const data = calendar.data
  const rrulePresetValue = RRULE_PRESETS.some((p) => p.value === form.rrule.trim().toUpperCase())
    ? form.rrule.trim().toUpperCase()
    : '__custom__'

  return (
    <div className="page-stack">
      <PageHeader
        title="Calendar"
        subtitle="Your shared calendar: events booked by the agent appear next to the ones you create."
        actions={
          <>
            <RefreshButton onClick={calendar.reload} loading={calendar.loading} />
            {canEdit && (
              <button type="button" className="btn btn-primary" onClick={() => openCreate()}>
                <CalendarPlus size={15} /> New event
              </button>
            )}
          </>
        }
      />

      {!canEdit && (
        <InlineNotice tone="info" title="Read-only access">
          Your role can view the calendar. Operators and admins can create, edit and delete events.
        </InlineNotice>
      )}

      <div className="calendar-layout">
        <Card padded={false} className="calendar-main-card">
          <div className="calendar-toolbar">
            <div className="calendar-toolbar-left">
              <h2 className="calendar-month">{formatMonthHeading(cursor)}</h2>
              {calendar.loading && <RefreshCw size={14} className="spin muted-note" />}
            </div>
            <div className="calendar-toolbar-right">
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => moveMonth(-1)} aria-label="Previous month">
                <ChevronLeft size={15} />
              </button>
              <button type="button" className="btn btn-secondary btn-sm" onClick={goToday}>
                Today
              </button>
              <button type="button" className="btn btn-secondary btn-sm" onClick={() => moveMonth(1)} aria-label="Next month">
                <ChevronRight size={15} />
              </button>
            </div>
          </div>

          {!data && calendar.loading && (
            <div className="card-padded">
              <Skeleton lines={10} />
            </div>
          )}

          {!data && !calendar.loading && calendar.error && (
            <div className="card-padded">
              <ErrorState message={calendar.error} onRetry={calendar.reload} />
            </div>
          )}

          {data && (
            <>
              {calendar.error && <div className="inline-banner">Refresh failed: {calendar.error}</div>}
              <div className="calendar-weekdays" aria-hidden="true">
                {WEEKDAYS.map((d) => (
                  <div key={d} className="calendar-weekday">
                    {d}
                  </div>
                ))}
              </div>
              <div className="calendar-grid" role="grid" aria-label={formatMonthHeading(cursor)}>
                {days.map((day) => {
                  const key = isoDateKey(day)
                  const dayEvents = byDay.get(key) || []
                  const inMonth = day.getMonth() === cursor.getMonth()
                  const isToday = key === todayKey
                  const isSelected = key === selectedKey
                  const visible = dayEvents.slice(0, 3)
                  return (
                    <div
                      key={key}
                      role="gridcell"
                      tabIndex={0}
                      aria-selected={isSelected}
                      aria-label={`${formatDayHeading(day)}, ${dayEvents.length} event${dayEvents.length === 1 ? '' : 's'}`}
                      className={`calendar-cell ${inMonth ? '' : 'calendar-cell-outside'} ${isToday ? 'calendar-cell-today' : ''} ${isSelected ? 'calendar-cell-selected' : ''}`}
                      onClick={() => setSelectedKey(key)}
                      onDoubleClick={() => {
                        setSelectedKey(key)
                        if (canEdit) {
                          setEditing(null)
                          setForm(defaultFormForDay(day))
                          setFormError(null)
                          setModalOpen(true)
                        }
                      }}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter' || e.key === ' ') {
                          e.preventDefault()
                          setSelectedKey(key)
                        }
                      }}
                    >
                      <div className="calendar-cell-head">
                        <span className="calendar-daynum">{day.getDate()}</span>
                        {dayEvents.length > 0 && <span className="calendar-count">{dayEvents.length}</span>}
                      </div>
                      <div className="calendar-cell-events">
                        {visible.map((ev) => (
                          <button
                            key={`${ev.id}-${ev.start}`}
                            type="button"
                            className={`calendar-chip calendar-chip-${eventTone(ev)} ${ev.status === 'CANCELLED' ? 'calendar-chip-cancelled' : ''}`}
                            onClick={(e) => {
                              e.stopPropagation()
                              setSelectedKey(key)
                              openEdit(ev)
                            }}
                            title={`${formatTime(ev.start)} ${ev.summary}`}
                          >
                            {ev.recurring && <Repeat size={10} />}
                            <span className="calendar-chip-time">{formatTime(ev.start)}</span>
                            <span className="calendar-chip-title">{ev.summary}</span>
                          </button>
                        ))}
                        {dayEvents.length > 3 && (
                          <span className="calendar-more">+{dayEvents.length - 3} more</span>
                        )}
                      </div>
                    </div>
                  )
                })}
              </div>
            </>
          )}
        </Card>

        <aside className="calendar-side">
          <Card className="day-panel" padded={false}>
            <div className="day-panel-head">
              <div>
                <div className="day-panel-eyebrow">Selected day</div>
                <h3 className="day-panel-title">{formatDayHeading(selectedDate)}</h3>
              </div>
              {canEdit && (
                <button
                  type="button"
                  className="btn btn-primary btn-sm"
                  onClick={() => openCreate(selectedDate)}
                >
                  <Plus size={14} /> Add
                </button>
              )}
            </div>
            {selectedEvents.length === 0 ? (
              <EmptyState
                icon={CalendarDays}
                title="Nothing scheduled"
                description={
                  canEdit
                    ? 'Double-click any day on the calendar or use Add to create an event.'
                    : 'No events fall on this day.'
                }
              />
            ) : (
              <ul className="day-event-list">
                {selectedEvents.map((ev) => (
                  <li key={`${ev.id}-${ev.start}`}>
                    <button
                      type="button"
                      className="day-event"
                      onClick={() => openEdit(ev)}
                    >
                      <span className={`day-event-bar day-event-bar-${eventTone(ev)}`} />
                      <span className="day-event-body">
                        <span className="day-event-top">
                          <span className="day-event-title">{ev.summary}</span>
                          <StatusBadge status={ev.status} dot={false} />
                        </span>
                        <span className="day-event-time">
                          <Clock size={12} /> {formatTime(ev.start)} – {formatTime(ev.end)}
                          {ev.recurring && (
                            <>
                              {' '}· <Repeat size={11} /> {ev.rrule ? 'Recurring' : 'Repeats'}
                            </>
                          )}
                        </span>
                        <span className="day-event-meta">
                          {ev.source === 'agent' ? (
                            <Badge tone="green">Booked by Steward</Badge>
                          ) : ev.source === 'dashboard' ? (
                            <Badge tone="blue">Created here</Badge>
                          ) : (
                            <Badge tone="violet">{ev.source}</Badge>
                          )}
                          {ev.run_id && (
                            <Link to={`/runs/${ev.run_id}`} className="link-inline link-xs" onClick={(e) => e.stopPropagation()}>
                              View run
                            </Link>
                          )}
                        </span>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Card>

          <Card>
            <CardHeader title="Legend" subtitle="How events are colored on the calendar." icon={CalendarDays} />
            <div className="legend-list">
              <div className="legend-row">
                <span className="legend-swatch legend-swatch-green" /> Booked by the agent
              </div>
              <div className="legend-row">
                <span className="legend-swatch legend-swatch-blue" /> Created in the dashboard
              </div>
              <div className="legend-row">
                <span className="legend-swatch legend-swatch-violet" /> Imported / other source
              </div>
              <div className="legend-row">
                <span className="legend-swatch legend-swatch-red" /> Cancelled
              </div>
              <div className="legend-row">
                <Repeat size={13} /> Recurring series — edits apply to the whole series
              </div>
            </div>
            <p className="card-footnote">
              Agent-created bookings only land here after validation, policy checks and the kill switch allow the
              tool call.
            </p>
          </Card>
        </aside>
      </div>

      <Modal
        open={modalOpen}
        onClose={closeModal}
        title={editing ? (canEdit ? 'Edit event' : 'Event details') : 'New calendar event'}
        subtitle={
          editing?.occurrence
            ? 'This is one occurrence of a recurring series. Changes apply to the entire series.'
            : editing && canEdit
              ? 'Update the event details or remove it from the calendar.'
              : 'Events you add live alongside bookings made by the agent.'
        }
        size="lg"
        footer={
          canEdit ? (
            <>
              {editing && (
                <button
                  type="button"
                  className="btn btn-danger-soft modal-footer-left"
                  disabled={saving}
                  onClick={() => setDeleteTarget(editing)}
                >
                  <Trash2 size={14} /> Delete
                </button>
              )}
              <button type="button" className="btn btn-secondary" disabled={saving} onClick={closeModal}>
                Cancel
              </button>
              <button type="submit" form="calendar-form" className="btn btn-primary" disabled={saving}>
                {saving ? <RefreshCw size={14} className="spin" /> : editing ? <Pencil size={14} /> : <Plus size={14} />}
                {saving ? 'Saving…' : editing ? 'Save changes' : 'Create event'}
              </button>
            </>
          ) : (
            <button type="button" className="btn btn-secondary" onClick={closeModal}>
              Close
            </button>
          )
        }
      >
        {canEdit ? (
          <form id="calendar-form" className="form-stack" onSubmit={(e) => void submit(e)} noValidate>
            <label className="field">
              <span className="field-label">Title</span>
              <input
                className="input"
                value={form.summary}
                onChange={(e) => setForm((f) => ({ ...f, summary: e.target.value }))}
                placeholder="e.g. Intro call with Jordan"
                maxLength={300}
                autoFocus
                disabled={saving}
              />
            </label>
            <div className="form-grid-2">
              <label className="field">
                <span className="field-label">Starts</span>
                <input
                  type="datetime-local"
                  className="input"
                  value={form.start}
                  onChange={(e) => setForm((f) => ({ ...f, start: e.target.value }))}
                  disabled={saving}
                />
              </label>
              <label className="field">
                <span className="field-label">Ends</span>
                <input
                  type="datetime-local"
                  className="input"
                  value={form.end}
                  onChange={(e) => setForm((f) => ({ ...f, end: e.target.value }))}
                  disabled={saving}
                />
              </label>
            </div>
            <div className="form-grid-2">
              <label className="field">
                <span className="field-label">Status</span>
                <select
                  className="select"
                  value={form.status}
                  onChange={(e) => setForm((f) => ({ ...f, status: e.target.value }))}
                  disabled={saving}
                >
                  {STATUS_OPTIONS.map((s) => (
                    <option key={s.value} value={s.value}>
                      {s.label}
                    </option>
                  ))}
                </select>
                <span className="field-hint">Times use your browser's local timezone.</span>
              </label>
              <label className="field">
                <span className="field-label">Repeat</span>
                <select
                  className="select"
                  value={rrulePresetValue}
                  onChange={(e) => {
                    const value = e.target.value
                    if (value !== '__custom__') setForm((f) => ({ ...f, rrule: value }))
                  }}
                  disabled={saving}
                >
                  {RRULE_PRESETS.map((p) => (
                    <option key={p.value} value={p.value}>
                      {p.label}
                    </option>
                  ))}
                  {rrulePresetValue === '__custom__' && <option value="__custom__">Custom rule…</option>}
                </select>
                <span className="field-hint">Validated server-side before it is saved.</span>
              </label>
            </div>
            <label className="field">
              <span className="field-label">Recurrence rule (RFC 5545 RRULE)</span>
              <input
                className="input cell-mono"
                value={form.rrule}
                onChange={(e) => setForm((f) => ({ ...f, rrule: e.target.value }))}
                placeholder="e.g. FREQ=WEEKLY;BYDAY=TU,TH"
                maxLength={300}
                disabled={saving}
              />
              <span className="field-hint">Leave empty for a one-off event. Unsupported rules are rejected with a clear error.</span>
            </label>
            {formError && (
              <div className="form-error" role="alert">
                <AlertTriangle size={15} /> {formError}
              </div>
            )}
          </form>
        ) : (
          editing && (
            <div className="form-stack">
              <div className="modal-context">
                <div className="cell-strong">{editing.summary}</div>
                <div className="cell-sub">
                  {formatDayHeading(parseDate(editing.start) || new Date())} · {formatTime(editing.start)} – {formatTime(editing.end)}
                </div>
              </div>
              <div className="detail-grid">
                <div className="detail-item">
                  <div className="detail-item-label">Status</div>
                  <div className="detail-item-extra">
                    <StatusBadge status={editing.status} />
                  </div>
                </div>
                <div className="detail-item">
                  <div className="detail-item-label">Source</div>
                  <div className="detail-item-extra">
                    <Badge tone={eventTone(editing)}>{editing.source}</Badge>
                  </div>
                </div>
                <div className="detail-item">
                  <div className="detail-item-label">Recurrence</div>
                  <div className="detail-item-extra cell-mono">{editing.rrule || 'Does not repeat'}</div>
                </div>
              </div>
              <p className="muted-note">
                You have read-only access. An operator or admin can edit this event.
              </p>
            </div>
          )
        )}
      </Modal>

      <ConfirmDialog
        open={deleteTarget !== null}
        onClose={() => !deleting && setDeleteTarget(null)}
        onConfirm={() => void confirmDelete()}
        title="Delete this event?"
        description={
          <>
            <strong>{deleteTarget?.summary}</strong> will be removed from the calendar
            {deleteTarget?.recurring ? ', including every occurrence in its recurring series' : ''}. This cannot be undone.
          </>
        }
        confirmLabel="Delete event"
        danger
        loading={deleting}
      />
    </div>
  )
}
