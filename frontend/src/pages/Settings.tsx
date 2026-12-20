import {
  AlertTriangle,
  CalendarDays,
  Database,
  Info,
  KeyRound,
  Layers,
  Lock,
  Mail,
  Pencil,
  PlugZap,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Server,
  Settings as SettingsIcon,
  ShieldCheck,
  Trash2,
  Unplug,
  UserPlus,
  Users as UsersIcon,
} from 'lucide-react'
import { FormEvent, useEffect, useMemo, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  Badge,
  Card,
  CardHeader,
  ConfirmDialog,
  EmptyState,
  ErrorState,
  Field,
  InlineNotice,
  Modal,
  PageHeader,
  PillTabs,
  RefreshButton,
  Skeleton,
  Toggle,
} from '../components/ui'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../context/ToastContext'
import { api, errorMessage } from '../lib/api'
import { formatFullDate, formatRelative, titleCase } from '../lib/format'
import { useAsync, useDocumentTitle } from '../lib/hooks'
import type {
  IntegrationProvider,
  IntegrationsPayload,
  Role,
  SettingsPayload,
  SettingsValues,
  User,
} from '../lib/types'

const NUMBER_KEYS = new Set([
  'max_steps',
  'run_timeout_sec',
  'max_replies_per_hour',
  'max_bookings_per_day',
  'poll_sec',
  'price_in_per_mtok',
  'price_out_per_mtok',
])

const INTEGER_KEYS = new Set(['max_steps', 'max_replies_per_hour', 'max_bookings_per_day'])

const TIMEZONES = [
  'UTC',
  'Europe/London',
  'Europe/Paris',
  'Europe/Berlin',
  'Europe/Amsterdam',
  'Europe/Madrid',
  'Europe/Rome',
  'Europe/Stockholm',
  'Europe/Warsaw',
  'Europe/Istanbul',
  'Europe/Moscow',
  'Asia/Dubai',
  'Asia/Karachi',
  'Asia/Kolkata',
  'Asia/Dhaka',
  'Asia/Bangkok',
  'Asia/Jakarta',
  'Asia/Singapore',
  'Asia/Hong_Kong',
  'Asia/Shanghai',
  'Asia/Tokyo',
  'Asia/Seoul',
  'Australia/Sydney',
  'Pacific/Auckland',
  'America/Sao_Paulo',
  'America/New_York',
  'America/Chicago',
  'America/Denver',
  'America/Los_Angeles',
]

type Draft = Record<string, string | boolean>
type Tab = 'general' | 'integrations' | 'environment' | 'users'

const SETTING_FIELDS: Array<{
  key: keyof SettingsValues
  label: string
  hint: string
  type: 'text' | 'number' | 'select' | 'timezone'
  options?: Array<{ value: string; label: string }>
  min?: number
  max?: number
  step?: number
}> = [
  { key: 'owner_name', label: 'Owner name', hint: 'Used in replies and calendar events the agent creates.', type: 'text' },
  { key: 'owner_address', label: 'Owner email address', hint: 'Replies are sent on behalf of this address; the agent only accepts mail addressed to it.', type: 'text' },
  { key: 'default_timezone', label: 'Default timezone', hint: 'IANA timezone used to interpret requested meeting times.', type: 'timezone' },
  {
    key: 'llm_provider',
    label: 'LLM provider',
    hint: 'Mock produces deterministic proposals without network calls. Anthropic uses the server-side ANTHROPIC_API_KEY.',
    type: 'select',
    options: [
      { value: 'mock', label: 'Mock (deterministic, no network)' },
      { value: 'anthropic', label: 'Anthropic Claude' },
    ],
  },
  { key: 'llm_model', label: 'LLM model', hint: 'Model identifier sent to the provider, e.g. claude-haiku-5-5.', type: 'text' },
  { key: 'max_steps', label: 'Max agent steps per run', hint: 'Hard cap on tool/LLM loop iterations (1–50).', type: 'number', min: 1, max: 50, step: 1 },
  { key: 'run_timeout_sec', label: 'Run timeout (seconds)', hint: 'A run that exceeds this budget is stopped and held (1–300).', type: 'number', min: 1, max: 300, step: 1 },
  { key: 'max_replies_per_hour', label: 'Max replies per hour', hint: 'Rate limit on outgoing replies (0–1000).', type: 'number', min: 0, max: 1000, step: 1 },
  { key: 'max_bookings_per_day', label: 'Max bookings per day', hint: 'Rate limit on calendar bookings the agent may make (0–1000).', type: 'number', min: 0, max: 1000, step: 1 },
  { key: 'poll_sec', label: 'Legacy poll interval (seconds)', hint: 'Only used by the legacy always-on CLI loop; serverless deployments use the queue.', type: 'number', min: 0.1, max: 3600, step: 0.1 },
  { key: 'price_in_per_mtok', label: 'Input token price (USD / 1M)', hint: 'Used to estimate run cost for the traces.', type: 'number', min: 0, max: 10000, step: 0.01 },
  { key: 'price_out_per_mtok', label: 'Output token price (USD / 1M)', hint: 'Used to estimate run cost for the traces.', type: 'number', min: 0, max: 10000, step: 0.01 },
]

function toDraft(values: SettingsValues): Draft {
  const draft: Draft = {}
  for (const [key, value] of Object.entries(values)) {
    draft[key] = typeof value === 'boolean' ? value : String(value)
  }
  return draft
}

const EMPTY_USERS: { items: User[]; total: number } = { items: [], total: 0 }

export default function Settings() {
  useDocumentTitle('Settings')
  const { can, user: currentUser, logout } = useAuth()
  const { toast } = useToast()
  const navigate = useNavigate()
  const canEdit = can('settings')
  const canUsers = can('users')
  const canIntegrations = can('integrations')

  const [tab, setTab] = useState<Tab>('general')

  const settings = useAsync<SettingsPayload>((signal) => api.get('/api/settings', { signal }), [])
  const users = useAsync<{ items: User[]; total: number }>(
    (signal) => (canUsers ? api.get('/api/users', { signal }) : Promise.resolve(EMPTY_USERS)),
    [canUsers],
  )
  const integrations = useAsync<IntegrationsPayload>(
    (signal) => api.get('/api/integrations', { signal }),
    [],
  )

  const data = settings.data
  const [draft, setDraft] = useState<Draft | null>(null)
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState<string | null>(null)

  useEffect(() => {
    if (settings.data) setDraft(toDraft(settings.data.settings))
  }, [settings.data])

  const changes = useMemo(() => {
    if (!data || !draft) return {} as Record<string, string | number | boolean>
    const out: Record<string, string | number | boolean> = {}
    for (const [key, current] of Object.entries(data.settings)) {
      const raw = draft[key]
      if (typeof current === 'boolean') {
        if (Boolean(raw) !== current) out[key] = Boolean(raw)
      } else if (NUMBER_KEYS.has(key)) {
        const text = String(raw ?? '').trim()
        const num = Number(text)
        if (text === '' || Number.isNaN(num)) continue
        if (num !== current) out[key] = INTEGER_KEYS.has(key) ? Math.trunc(num) : num
      } else {
        const text = String(raw ?? '').trim()
        if (text !== current) out[key] = text
      }
    }
    return out
  }, [data, draft])

  const dirtyCount = Object.keys(changes).length

  const updateDraft = (key: string, value: string | boolean) => {
    setDraft((prev) => (prev ? { ...prev, [key]: value } : prev))
  }

  const discard = () => {
    if (data) {
      setDraft(toDraft(data.settings))
      setSaveError(null)
    }
  }

  const useDefaults = () => {
    if (!data) return
    setDraft(toDraft(data.defaults))
    setSaveError(null)
  }

  const save = async (e: FormEvent) => {
    e.preventDefault()
    setSaveError(null)
    if (dirtyCount === 0) {
      toast('No changes to save.', 'info')
      return
    }
    // Client-side guard for numeric fields left empty or invalid.
    for (const key of Object.keys(changes)) {
      if (NUMBER_KEYS.has(key)) {
        const text = String(draft?.[key] ?? '').trim()
        if (text === '' || Number.isNaN(Number(text))) {
          setSaveError(`${key.replace(/_/g, ' ')} must be a number.`)
          return
        }
      }
    }
    setSaving(true)
    try {
      const payload = await api.put<SettingsPayload>('/api/settings', { settings: changes })
      settings.setData(payload)
      setDraft(toDraft(payload.settings))
      toast(`Saved ${Object.keys(changes).length} setting change${Object.keys(changes).length === 1 ? '' : 's'}.`, 'success')
    } catch (err) {
      setSaveError(errorMessage(err))
    } finally {
      setSaving(false)
    }
  }

  // ------------------------------------------------------------------ users
  const [userModalOpen, setUserModalOpen] = useState(false)
  const [editingUser, setEditingUser] = useState<User | null>(null)
  const [userForm, setUserForm] = useState({
    email: '',
    name: '',
    password: '',
    role: 'operator' as Role,
    active: true,
  })
  const [userError, setUserError] = useState<string | null>(null)
  const [userSaving, setUserSaving] = useState(false)
  const [deleteUser, setDeleteUser] = useState<User | null>(null)
  const [userDeleting, setUserDeleting] = useState(false)

  const openCreateUser = () => {
    setEditingUser(null)
    setUserForm({ email: '', name: '', password: '', role: 'operator', active: true })
    setUserError(null)
    setUserModalOpen(true)
  }

  const openEditUser = (u: User) => {
    setEditingUser(u)
    setUserForm({ email: u.email, name: u.name, password: '', role: u.role, active: u.active })
    setUserError(null)
    setUserModalOpen(true)
  }

  const submitUser = async (e: FormEvent) => {
    e.preventDefault()
    setUserError(null)
    if (!editingUser) {
      if (!userForm.email.trim()) {
        setUserError('Email address is required.')
        return
      }
      if (userForm.password.length < 8) {
        setUserError('Password must be at least 8 characters.')
        return
      }
    } else if (userForm.password && userForm.password.length < 8) {
      setUserError('New password must be at least 8 characters.')
      return
    }
    setUserSaving(true)
    try {
      if (!editingUser) {
        await api.post<User>('/api/users', {
          email: userForm.email.trim(),
          password: userForm.password,
          name: userForm.name.trim() || undefined,
          role: userForm.role,
        })
        toast(`User ${userForm.email.trim()} created.`, 'success')
      } else {
        const payload: Record<string, unknown> = {
          role: userForm.role,
          active: userForm.active,
        }
        const trimmedName = userForm.name.trim()
        if (trimmedName !== editingUser.name) payload.name = trimmedName
        if (userForm.password) payload.password = userForm.password
        const result = await api.patch<{ user: User; sessions_revoked: boolean }>(
          `/api/users/${encodeURIComponent(editingUser.id)}`,
          payload,
        )
        setUserModalOpen(false)
        if (result.sessions_revoked) {
          toast('Password changed. Please sign in again.', 'info')
          users.reload()
          await logout()
          navigate('/login', { replace: true })
          return
        }
        toast('User updated.', 'success')
      }
      setUserModalOpen(false)
      users.reload()
    } catch (err) {
      setUserError(errorMessage(err))
    } finally {
      setUserSaving(false)
    }
  }

  const confirmDeleteUser = async () => {
    if (!deleteUser) return
    setUserDeleting(true)
    try {
      await api.del(`/api/users/${encodeURIComponent(deleteUser.id)}`)
      toast(`User ${deleteUser.email} deleted.`, 'success')
      setDeleteUser(null)
      users.reload()
    } catch (err) {
      toast(errorMessage(err), 'error')
    } finally {
      setUserDeleting(false)
    }
  }

  // ------------------------------------------------------------ integrations
  const [integrationBusy, setIntegrationBusy] = useState<string | null>(null)
  const [disconnectTarget, setDisconnectTarget] = useState<IntegrationProvider | null>(null)

  useEffect(() => {
    const params = new URLSearchParams(window.location.search)
    const result = params.get('integration')
    if (!result) return
    const provider = params.get('provider') || 'provider'
    if (result === 'connected') {
      toast(`${provider} connected.`, 'success')
      setTab('integrations')
      integrations.reload()
    } else if (result === 'error') {
      const reason = params.get('reason')
      toast(`Could not connect ${provider}${reason ? ` (${reason.replace(/_/g, ' ')})` : ''}.`, 'error')
      setTab('integrations')
    }
    navigate('/settings', { replace: true })
    // Runs once for the OAuth redirect; reload/navigate are stable enough here.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const connectProvider = async (provider: IntegrationProvider) => {
    setIntegrationBusy(provider.provider)
    try {
      const res = await api.post<{ authorization_url: string }>(
        `/api/integrations/${encodeURIComponent(provider.provider)}/connect?next=/settings`,
      )
      window.location.assign(res.authorization_url)
    } catch (err) {
      toast(errorMessage(err), 'error')
      setIntegrationBusy(null)
    }
  }

  const confirmDisconnect = async () => {
    if (!disconnectTarget) return
    const provider = disconnectTarget.provider
    setIntegrationBusy(provider)
    try {
      const res = await api.post<{ disconnected: number }>(
        `/api/integrations/${encodeURIComponent(provider)}/disconnect`,
      )
      toast(`Disconnected ${provider} (${res.disconnected} account${res.disconnected === 1 ? '' : 's'}).`, 'success')
      setDisconnectTarget(null)
      integrations.reload()
    } catch (err) {
      toast(errorMessage(err), 'error')
    } finally {
      setIntegrationBusy(null)
    }
  }

  const syncMailbox = async () => {
    setIntegrationBusy('sync')
    try {
      const res = await api.post<{ fetched: number; ingested: number; duplicates: number; failed?: number }>(
        '/api/integrations/mail/sync',
      )
      const failed = res.failed ? `, ${res.failed} unreadable` : ''
      toast(`Mailbox synced: ${res.ingested} new, ${res.duplicates} duplicate, ${res.fetched} fetched${failed}.`, 'success')
    } catch (err) {
      toast(errorMessage(err), 'error')
    } finally {
      setIntegrationBusy(null)
    }
  }

  const tabs = [
    { value: 'general', label: 'Workspace settings' },
    { value: 'integrations', label: 'Integrations' },
    { value: 'environment', label: 'Environment' },
    ...(canUsers ? [{ value: 'users', label: 'Users', count: users.data?.total }] : []),
  ]

  if (!data && settings.loading) {
    return (
      <div className="page-stack">
        <PageHeader title="Settings" subtitle="Loading workspace settings…" />
        <Card>
          <Skeleton lines={6} />
        </Card>
      </div>
    )
  }

  if (!data) {
    return (
      <div className="page-stack">
        <PageHeader title="Settings" subtitle="Configure your agent workspace." />
        <ErrorState message={settings.error || 'Unable to load settings.'} onRetry={settings.reload} />
      </div>
    )
  }

  const values = data.settings
  const env = data.environment
  const overridesCount = Object.keys(data.overrides).length
  const team = users.data?.items || []

  return (
    <div className="page-stack">
      <PageHeader
        title="Settings"
        subtitle="Tune the agent's limits, identity and model provider, inspect the runtime environment, and manage dashboard access."
        actions={<RefreshButton onClick={() => { settings.reload(); if (canUsers) users.reload() }} loading={settings.loading} />}
      />

      {settings.error && (
        <InlineNotice tone="warning" title="Refresh failed">
          {settings.error} Showing the last loaded settings.
        </InlineNotice>
      )}

      <PillTabs options={tabs} value={tab} onChange={(v) => setTab(v as Tab)} />

      {tab === 'general' && (
        <>
          {!canEdit && (
            <InlineNotice tone="info" title="Read-only settings">
              Your role can view settings but only admins can change them. Fields are disabled.
            </InlineNotice>
          )}
          {canEdit && overridesCount > 0 && (
            <InlineNotice tone="info" title={`${overridesCount} setting${overridesCount === 1 ? '' : 's'} overridden from environment defaults`}>
              Values saved here are stored in the database and override the deployment's environment defaults.
            </InlineNotice>
          )}

          <form className="settings-form" onSubmit={(e) => void save(e)} noValidate>
            <Card>
              <CardHeader
                title="Workspace & identity"
                subtitle="Who the agent acts for and how meeting times are interpreted."
                icon={SettingsIcon}
              />
              <div className="form-grid-3">
                <Field label="Owner name" hint={SETTING_FIELDS[0].hint}>
                  <input
                    className="input"
                    value={String(draft?.owner_name ?? '')}
                    onChange={(e) => updateDraft('owner_name', e.target.value)}
                    maxLength={120}
                    disabled={!canEdit || saving}
                  />
                </Field>
                <Field label="Owner email address" hint={SETTING_FIELDS[1].hint}>
                  <input
                    className="input"
                    type="email"
                    value={String(draft?.owner_address ?? '')}
                    onChange={(e) => updateDraft('owner_address', e.target.value)}
                    disabled={!canEdit || saving}
                  />
                </Field>
                <Field label="Default timezone" hint={SETTING_FIELDS[2].hint}>
                  <input
                    className="input"
                    list="steward-timezones"
                    value={String(draft?.default_timezone ?? '')}
                    onChange={(e) => updateDraft('default_timezone', e.target.value)}
                    disabled={!canEdit || saving}
                  />
                  <datalist id="steward-timezones">
                    {Array.from(new Set([...TIMEZONES, String(values.default_timezone || 'UTC')])).map((tz) => (
                      <option key={tz} value={tz} />
                    ))}
                  </datalist>
                </Field>
              </div>
            </Card>

            <Card>
              <CardHeader
                title="Model & cost"
                subtitle="The model provider is selected here; API keys are configured only via server environment variables."
                icon={KeyRound}
              />
              <div className="form-grid-2">
                <Field label="LLM provider" hint={SETTING_FIELDS[3].hint}>
                  <select
                    className="select"
                    value={String(draft?.llm_provider ?? 'mock')}
                    onChange={(e) => updateDraft('llm_provider', e.target.value)}
                    disabled={!canEdit || saving}
                  >
                    {SETTING_FIELDS[3].options?.map((o) => (
                      <option key={o.value} value={o.value}>
                        {o.label}
                      </option>
                    ))}
                  </select>
                  {String(draft?.llm_provider ?? '') === 'anthropic' && !env.llm_configured && (
                    <span className="field-warning">
                      <AlertTriangle size={12} /> ANTHROPIC_API_KEY is not set on the server — runs will fail safe and be held.
                    </span>
                  )}
                </Field>
                <Field label="LLM model" hint={SETTING_FIELDS[4].hint}>
                  <input
                    className="input cell-mono"
                    value={String(draft?.llm_model ?? '')}
                    onChange={(e) => updateDraft('llm_model', e.target.value)}
                    disabled={!canEdit || saving}
                  />
                </Field>
                <Field label="Input token price (USD / 1M tokens)" hint={SETTING_FIELDS[10].hint}>
                  <input
                    className="input"
                    type="number"
                    step="0.01"
                    min="0"
                    max="10000"
                    value={String(draft?.price_in_per_mtok ?? '')}
                    onChange={(e) => updateDraft('price_in_per_mtok', e.target.value)}
                    disabled={!canEdit || saving}
                  />
                </Field>
                <Field label="Output token price (USD / 1M tokens)" hint={SETTING_FIELDS[11].hint}>
                  <input
                    className="input"
                    type="number"
                    step="0.01"
                    min="0"
                    max="10000"
                    value={String(draft?.price_out_per_mtok ?? '')}
                    onChange={(e) => updateDraft('price_out_per_mtok', e.target.value)}
                    disabled={!canEdit || saving}
                  />
                </Field>
              </div>
            </Card>

            <Card>
              <CardHeader
                title="Guardrails & limits"
                subtitle="Hard limits enforced by the runner, policy engine and tools on every run."
                icon={ShieldCheck}
              />
              <div className="switch-row switch-row-card">
                <div>
                  <div className="switch-title">First-contact replies</div>
                  <div className="switch-desc">
                    When off (recommended), replies to senders who have never emailed this workspace are held for
                    human approval. When on, first-contact replies proceed without a hold unless another gate blocks
                    them.
                  </div>
                </div>
                <div className="switch-row-control">
                  <Badge tone={Boolean(draft?.allow_first_contact) ? 'amber' : 'green'}>
                    {Boolean(draft?.allow_first_contact) ? 'Allowed' : 'Held for review'}
                  </Badge>
                  <Toggle
                    checked={Boolean(draft?.allow_first_contact)}
                    onChange={(v) => updateDraft('allow_first_contact', v)}
                    disabled={!canEdit || saving}
                    label="Allow first-contact replies"
                  />
                </div>
              </div>
              <div className="form-grid-2">
                {SETTING_FIELDS.filter((f) => ['max_steps', 'run_timeout_sec', 'max_replies_per_hour', 'max_bookings_per_day'].includes(String(f.key))).map((f) => (
                  <Field key={String(f.key)} label={f.label} hint={f.hint}>
                    <input
                      className="input"
                      type="number"
                      min={f.min}
                      max={f.max}
                      step={f.step}
                      value={String(draft?.[String(f.key)] ?? '')}
                      onChange={(e) => updateDraft(String(f.key), e.target.value)}
                      disabled={!canEdit || saving}
                    />
                    <span className="field-default">Default: {String(data.defaults[f.key])}</span>
                  </Field>
                ))}
              </div>
              <div className="form-grid-2">
                <Field label="Legacy poll interval (seconds)" hint={SETTING_FIELDS[9].hint}>
                  <input
                    className="input"
                    type="number"
                    min="0.1"
                    max="3600"
                    step="0.1"
                    value={String(draft?.poll_sec ?? '')}
                    onChange={(e) => updateDraft('poll_sec', e.target.value)}
                    disabled={!canEdit || saving}
                  />
                </Field>
                <div className="field">
                  <span className="field-label">Active safety stack</span>
                  <div className="chip-row chip-row-padded">
                    <Badge tone="green" dot>Sanitizer</Badge>
                    <Badge tone="green" dot>Sender check</Badge>
                    <Badge tone="green" dot>Slot validator</Badge>
                    <Badge tone="green" dot>Policy engine</Badge>
                    <Badge tone="green" dot>Kill switch</Badge>
                    <Badge tone="green" dot>Audit chain</Badge>
                  </div>
                  <span className="field-hint">These modules cannot be disabled from the dashboard.</span>
                </div>
              </div>

              {saveError && (
                <div className="form-error" role="alert">
                  <AlertTriangle size={15} /> {saveError}
                </div>
              )}

              {canEdit && (
                <div className="settings-save-bar">
                  <span className="muted-note">
                    {dirtyCount === 0
                      ? 'No unsaved changes.'
                      : `${dirtyCount} unsaved change${dirtyCount === 1 ? '' : 's'}: ${Object.keys(changes).join(', ')}`}
                  </span>
                  <div className="inline-actions">
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={useDefaults}
                      disabled={saving}
                      title="Fill the form with environment defaults, then save to apply them"
                    >
                      <RotateCcw size={14} /> Fill with defaults
                    </button>
                    <button type="button" className="btn btn-secondary btn-sm" onClick={discard} disabled={saving || dirtyCount === 0}>
                      Discard
                    </button>
                    <button type="submit" className="btn btn-primary" disabled={saving || dirtyCount === 0}>
                      {saving ? <RefreshCw size={15} className="spin" /> : <Save size={15} />}
                      {saving ? 'Saving…' : 'Save changes'}
                    </button>
                  </div>
                </div>
              )}
            </Card>
          </form>
        </>
      )}

      {tab === 'integrations' && (
        <>
          <InlineNotice tone="info" title="OAuth tokens are encrypted at rest">
            Connecting a provider stores its access and refresh tokens encrypted (AES-GCM) in the
            database. No token is ever sent to the browser. Mail pulled from a provider still goes
            through sanitization, sender verification, the policy engine and human review.
          </InlineNotice>
          {integrations.error && (
            <InlineNotice tone="warning" title="Could not refresh integrations">
              {integrations.error}
            </InlineNotice>
          )}
          {integrations.data?.error && (
            <InlineNotice tone="warning" title="Provider configuration problem">
              {integrations.data.error}
            </InlineNotice>
          )}
          {!integrations.data && integrations.loading && (
            <Card>
              <Skeleton lines={5} />
            </Card>
          )}
          {integrations.data && (
            <>
              <div className="env-grid">
                {integrations.data.providers.map((provider) => (
                  <Card key={provider.provider} className="env-card">
                    <div className="env-card-head">
                      <span className="card-icon"><PlugZap size={17} /></span>
                      <h2 className="card-title">{provider.label}</h2>
                    </div>
                    <dl className="env-rows">
                      <div className="env-row">
                        <dt>OAuth client</dt>
                        <dd>
                          <Badge tone={provider.configured ? 'green' : 'amber'}>
                            {provider.configured ? 'Configured' : 'Not configured'}
                          </Badge>
                        </dd>
                      </div>
                      <div className="env-row">
                        <dt>Connection</dt>
                        <dd>
                          <Badge tone={provider.connected ? 'green' : 'slate'} dot>
                            {provider.connected ? 'Connected' : 'Not connected'}
                          </Badge>
                        </dd>
                      </div>
                      {provider.accounts.map((account) => (
                        <div key={account.id} className="env-row">
                          <dt>{account.account_email || 'mailbox'}</dt>
                          <dd>
                            <Badge tone={account.status === 'connected' ? 'green' : 'red'}>
                              {titleCase(account.status)}
                            </Badge>
                          </dd>
                        </div>
                      ))}
                    </dl>
                    {provider.accounts.some((a) => a.last_error) && (
                      <p className="card-footnote">
                        {provider.accounts.find((a) => a.last_error)?.last_error}
                      </p>
                    )}
                    <div className="inline-actions">
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        disabled={!canIntegrations || !provider.configured || integrationBusy !== null}
                        onClick={() => void connectProvider(provider)}
                        title={!provider.configured ? 'Set the OAuth client id/secret on the server first' : undefined}
                      >
                        {integrationBusy === provider.provider
                          ? <RefreshCw size={14} className="spin" />
                          : <PlugZap size={14} />}
                        {provider.connected ? 'Reconnect' : 'Connect'}
                      </button>
                      {provider.accounts.length > 0 && (
                        <button
                          type="button"
                          className="btn btn-danger-ghost btn-sm"
                          disabled={!canIntegrations || integrationBusy !== null}
                          onClick={() => setDisconnectTarget(provider)}
                        >
                          <Unplug size={14} /> Disconnect
                        </button>
                      )}
                    </div>
                    <p className="card-footnote">
                      Callback URL: <code>{integrations.data?.redirect_uri}</code>
                    </p>
                  </Card>
                ))}
              </div>

              <Card>
                <CardHeader
                  title="Active adapters"
                  subtitle="Which provider the agent uses for incoming mail, replies and calendar availability."
                  icon={Mail}
                />
                <dl className="env-rows">
                  <div className="env-row">
                    <dt>Mail provider</dt>
                    <dd><Badge tone="blue">{integrations.data.mail_provider}</Badge></dd>
                  </div>
                  <div className="env-row">
                    <dt>Calendar provider</dt>
                    <dd><Badge tone="blue">{integrations.data.calendar_provider}</Badge></dd>
                  </div>
                  <div className="env-row">
                    <dt>Token storage</dt>
                    <dd>
                      <Badge tone={integrations.data.token_storage === 'encrypted' ? 'green' : 'amber'}>
                        {integrations.data.token_storage === 'encrypted' ? 'Encrypted' : 'Unconfigured'}
                      </Badge>
                    </dd>
                  </div>
                </dl>
                <div className="inline-actions">
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    disabled={!canIntegrations || integrationBusy !== null}
                    onClick={() => void syncMailbox()}
                  >
                    {integrationBusy === 'sync'
                      ? <RefreshCw size={14} className="spin" />
                      : <CalendarDays size={14} />}
                    Sync mailbox now
                  </button>
                </div>
                <p className="card-footnote">
                  Change the active providers with MAIL_PROVIDER and CALENDAR_PROVIDER in the server
                  environment. Sync pulls new mail into the inbox queue; it never processes mail
                  directly from the provider.
                </p>
              </Card>
            </>
          )}
        </>
      )}

      {tab === 'environment' && (
        <>
          <InlineNotice tone="info" title="Secrets never reach the browser">
            API keys, database URLs, session secrets, cron and ingest secrets are read from server environment
            variables only. This view reports whether they are configured, never their values.
          </InlineNotice>
          <div className="env-grid">
            <EnvCard
              icon={<Server size={17} />}
              title="Runtime"
              rows={[
                ['Environment', env.environment, env.environment === 'production' ? 'violet' : 'slate'],
                ['Database', env.database, env.database === 'postgresql' ? 'green' : 'blue'],
                ['Queue mode', env.queue_mode === 'vercel' ? 'Vercel Queues + Workflows' : 'Local database queue', env.queue_mode === 'vercel' ? 'violet' : 'blue'],
                ['Inline jobs (local/test)', env.inline_jobs ? 'Enabled' : 'Disabled', env.inline_jobs ? 'amber' : 'slate'],
                ['Workflows enabled', env.workflows_enabled ? 'Enabled' : 'Disabled', env.workflows_enabled ? 'green' : 'slate'],
                ['Blob storage', env.blob_enabled ? 'Enabled (Vercel Blob)' : 'Disabled (database only)', env.blob_enabled ? 'green' : 'slate'],
              ]}
            />
            <EnvCard
              icon={<Lock size={17} />}
              title="Security"
              rows={[
                ['Secure cookies', env.cookie_secure ? 'Yes (HTTPS only)' : 'No (local HTTP)', env.cookie_secure ? 'green' : 'amber'],
                ['Session lifetime', `${Math.round(env.session_ttl_sec / 3600)} hours`, 'slate'],
                ['Admin bootstrap env', env.admin_bootstrap_configured ? 'Configured' : 'Not set', env.admin_bootstrap_configured ? 'green' : 'slate'],
                ['Demo seed enabled', env.demo_seed_enabled ? 'Yes' : 'No', env.demo_seed_enabled ? 'amber' : 'green'],
                ['Cron secret (CRON_SECRET)', env.cron_configured ? 'Configured' : 'Missing', env.cron_configured ? 'green' : 'amber'],
                ['Ingest secret', env.ingest_configured ? 'Configured' : 'Missing', env.ingest_configured ? 'green' : 'amber'],
              ]}
            />
            <EnvCard
              icon={<Info size={17} />}
              title="Model provider"
              rows={[
                ['Provider', env.llm_provider, 'slate'],
                ['Model', env.llm_model, 'slate'],
                ['Provider key configured', env.llm_configured ? 'Yes' : 'No', env.llm_configured ? 'green' : 'amber'],
              ]}
              footnote={
                env.llm_provider === 'anthropic' && !env.llm_configured
                  ? 'ANTHROPIC_API_KEY is missing on the server. Runs will fail safe and be held for review until it is set.'
                  : 'Provider keys are only ever read from server environment variables.'
              }
            />
            <EnvCard
              icon={<Layers size={17} />}
              title="Settings source"
              rows={[
                ['Overrides stored in DB', String(overridesCount), overridesCount > 0 ? 'violet' : 'slate'],
                ['Overridden keys', Object.keys(data.overrides).join(', ') || 'None', 'slate'],
              ]}
              footnote="Stored overrides are layered over environment defaults by the settings service."
            />
          </div>
          <Card>
            <CardHeader title="Current effective defaults" subtitle="Defaults from the deployment environment before database overrides." icon={Database} />
            <div className="env-defaults-grid">
              {Object.entries(data.defaults).map(([key, value]) => (
                <div key={key} className="env-default-item">
                  <span className="env-default-key">{titleCase(key)}</span>
                  <span className="env-default-value">{typeof value === 'boolean' ? (value ? 'true' : 'false') : String(value)}</span>
                </div>
              ))}
            </div>
          </Card>
        </>
      )}

      {tab === 'users' && canUsers && (
        <>
          <Card padded={false}>
            <div className="card-padded card-padded-bottom">
              <CardHeader
                title="Dashboard users"
                subtitle="Viewers are read-only. Operators can control the agent, review held mail, manage the inbox, calendar and queue. Admins also manage settings and users."
                icon={UsersIcon}
                actions={
                  <button type="button" className="btn btn-primary btn-sm" onClick={openCreateUser}>
                    <UserPlus size={14} /> Add user
                  </button>
                }
              />
            </div>
            {users.error && <div className="inline-banner">Could not refresh users: {users.error}</div>}
            {!users.data && users.loading && (
              <div className="card-padded">
                <Skeleton lines={5} />
              </div>
            )}
            {!users.data && !users.loading && users.error && (
              <div className="card-padded">
                <ErrorState message={users.error} onRetry={users.reload} />
              </div>
            )}
            {users.data && (team.length === 0 ? (
              <EmptyState icon={UsersIcon} title="No users" description="Add a teammate to give them dashboard access." />
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>User</th>
                      <th>Role</th>
                      <th>Status</th>
                      <th>Last login</th>
                      <th>Created</th>
                      <th className="cell-right">Actions</th>
                    </tr>
                  </thead>
                  <tbody>
                    {team.map((u) => {
                      const isSelf = currentUser?.id === u.id
                      return (
                        <tr key={u.id}>
                          <td>
                            <div className="user-cell">
                              <span className="avatar avatar-sm">{(u.name || u.email || '?').slice(0, 2).toUpperCase()}</span>
                              <div>
                                <div className="cell-strong">
                                  {u.name || u.email.split('@')[0]}{' '}
                                  {isSelf && <Badge tone="blue">You</Badge>}
                                </div>
                                <div className="cell-sub">{u.email}</div>
                              </div>
                            </div>
                          </td>
                          <td>
                            <Badge tone={u.role === 'admin' ? 'violet' : u.role === 'operator' ? 'blue' : 'slate'}>
                              {titleCase(u.role)}
                            </Badge>
                          </td>
                          <td>
                            <Badge tone={u.active ? 'green' : 'red'} dot>
                              {u.active ? 'Active' : 'Disabled'}
                            </Badge>
                          </td>
                          <td title={u.last_login_at || ''}>{u.last_login_at ? formatRelative(u.last_login_at) : 'Never'}</td>
                          <td>{formatFullDate(u.created_at)}</td>
                          <td className="cell-right">
                            <div className="row-actions">
                              <button type="button" className="btn btn-secondary btn-xs" onClick={() => openEditUser(u)}>
                                <Pencil size={12} /> Edit
                              </button>
                              <button
                                type="button"
                                className="btn btn-danger-ghost btn-xs"
                                disabled={isSelf}
                                title={isSelf ? 'You cannot delete your own account' : 'Delete user'}
                                onClick={() => setDeleteUser(u)}
                              >
                                <Trash2 size={12} /> Delete
                              </button>
                            </div>
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              </div>
            ))}
            <div className="card-footnote card-padded">
              Changing a password revokes that user's existing sessions immediately. Disabled users are signed out on
              their next request. The last active admin cannot be deleted or demoted.
            </div>
          </Card>
        </>
      )}

      {/* User modal */}
      <Modal
        open={userModalOpen}
        onClose={() => !userSaving && setUserModalOpen(false)}
        title={editingUser ? `Edit ${editingUser.email}` : 'Add dashboard user'}
        subtitle={
          editingUser
            ? 'Update role, status or reset the password. Leave password blank to keep it unchanged.'
            : 'Create an account that can sign in to this dashboard.'
        }
        size="md"
        footer={
          <>
            <button type="button" className="btn btn-secondary" disabled={userSaving} onClick={() => setUserModalOpen(false)}>
              Cancel
            </button>
            <button type="submit" form="user-form" className="btn btn-primary" disabled={userSaving}>
              {userSaving ? <RefreshCw size={14} className="spin" /> : editingUser ? <Save size={14} /> : <Plus size={14} />}
              {userSaving ? 'Saving…' : editingUser ? 'Save user' : 'Create user'}
            </button>
          </>
        }
      >
        <form id="user-form" className="form-stack" onSubmit={(e) => void submitUser(e)} noValidate>
          {!editingUser && (
            <label className="field">
              <span className="field-label">Email address</span>
              <input
                className="input"
                type="email"
                value={userForm.email}
                onChange={(e) => setUserForm((f) => ({ ...f, email: e.target.value }))}
                placeholder="teammate@company.com"
                autoComplete="off"
                disabled={userSaving}
              />
            </label>
          )}
          <label className="field">
            <span className="field-label">Display name</span>
            <input
              className="input"
              value={userForm.name}
              onChange={(e) => setUserForm((f) => ({ ...f, name: e.target.value }))}
              placeholder="Optional"
              maxLength={200}
              disabled={userSaving}
            />
          </label>
          <label className="field">
            <span className="field-label">{editingUser ? 'New password (optional)' : 'Password'}</span>
            <input
              className="input"
              type="password"
              value={userForm.password}
              onChange={(e) => setUserForm((f) => ({ ...f, password: e.target.value }))}
              placeholder={editingUser ? 'Leave blank to keep current password' : 'At least 8 characters'}
              autoComplete="new-password"
              disabled={userSaving}
            />
            <span className="field-hint">
              {editingUser?.id === currentUser?.id
                ? 'Changing your own password signs out every session, including this one.'
                : 'Stored as a salted PBKDF2-HMAC-SHA256 hash.'}
            </span>
          </label>
          <label className="field">
            <span className="field-label">Role</span>
            <select
              className="select"
              value={userForm.role}
              onChange={(e) => setUserForm((f) => ({ ...f, role: e.target.value as Role }))}
              disabled={userSaving}
            >
              <option value="viewer">Viewer — read-only access</option>
              <option value="operator">Operator — agent control, reviews, inbox, calendar</option>
              <option value="admin">Admin — everything, including settings and users</option>
            </select>
          </label>
          {editingUser && (
            <div className="switch-row">
              <div>
                <div className="switch-title">Account active</div>
                <div className="switch-desc">Disabled accounts cannot sign in and existing sessions stop working.</div>
              </div>
              <Toggle
                checked={userForm.active}
                onChange={(v) => setUserForm((f) => ({ ...f, active: v }))}
                disabled={userSaving || editingUser.id === currentUser?.id}
                label="Account active"
              />
            </div>
          )}
          {userError && (
            <div className="form-error" role="alert">
              <AlertTriangle size={15} /> {userError}
            </div>
          )}
        </form>
      </Modal>

      <ConfirmDialog
        open={deleteUser !== null}
        onClose={() => !userDeleting && setDeleteUser(null)}
        onConfirm={() => void confirmDeleteUser()}
        title="Delete this user?"
        description={
          <>
            <strong>{deleteUser?.email}</strong> will lose access immediately and their sessions will stop working. This
            cannot be undone.
          </>
        }
        confirmLabel="Delete user"
        danger
        loading={userDeleting}
      />

      <ConfirmDialog
        open={disconnectTarget !== null}
        onClose={() => integrationBusy === null && setDisconnectTarget(null)}
        onConfirm={() => void confirmDisconnect()}
        title={`Disconnect ${disconnectTarget?.provider || ''}?`}
        description={
          <>
            The stored OAuth tokens for <strong>{disconnectTarget?.label}</strong> will be deleted
            (and revoked at the provider when supported). Mail and calendar access stops until you
            reconnect. Existing inbox messages and runs are kept.
          </>
        }
        confirmLabel="Disconnect"
        danger
        loading={integrationBusy !== null}
      />
    </div>
  )
}

function EnvCard({
  icon,
  title,
  rows,
  footnote,
}: {
  icon: React.ReactNode
  title: string
  rows: Array<[string, string, string]>
  footnote?: string
}) {
  return (
    <Card className="env-card">
      <div className="env-card-head">
        <span className="card-icon">{icon}</span>
        <h2 className="card-title">{title}</h2>
      </div>
      <dl className="env-rows">
        {rows.map(([label, value, tone]) => (
          <div key={label} className="env-row">
            <dt>{label}</dt>
            <dd>
              <Badge tone={tone as 'slate'}>{value}</Badge>
            </dd>
          </div>
        ))}
      </dl>
      {footnote && <p className="card-footnote">{footnote}</p>}
    </Card>
  )
}
