export type Role = 'viewer' | 'operator' | 'admin'

export interface User {
  id: string
  email: string
  name: string
  role: Role
  active: boolean
  created_at: string | null
  last_login_at: string | null
}

export interface Capabilities {
  read: boolean
  control: boolean
  review: boolean
  inbox: boolean
  calendar: boolean
  integrations: boolean
  settings: boolean
  users: boolean
}

export interface OAuthAccount {
  id: string
  provider: string
  account_email: string
  scopes: string[]
  status: string
  last_error: string
  expires_at: string | null
  connected_by: string
  created_at: string | null
  updated_at: string | null
}

export interface IntegrationProvider {
  provider: string
  label: string
  configured: boolean
  accounts: OAuthAccount[]
  connected: boolean
}

export interface IntegrationsPayload {
  providers: IntegrationProvider[]
  mail_provider: string
  calendar_provider: string
  active: { mail: string; calendar: string }
  connected: Record<string, boolean>
  available: Record<string, string[]>
  error: string
  redirect_uri: string
  token_storage: string
}

export interface AuthMe {
  user: User
  capabilities: Capabilities
}

export interface AuthConfig {
  app_name: string
  version: string
  environment: string
  requires_login: boolean
  demo_credentials: { email: string; password: string } | null
  signup_enabled: boolean
  signup_role: Role | null
}

export interface LoginResponse {
  user: User
  capabilities: Capabilities
}

export interface Flag {
  kind: string
  severity: string
  detail: string
}

export interface AgentStatus {
  status: 'running' | 'paused' | 'killed' | string
  state: string
  kill_active: boolean
  kill_reason: string
  kill_updated_at: string | null
  kill_updated_by: string
  llm: { provider: string; model: string; available: boolean }
  environment: string
}

export interface RunItem {
  run_id: string
  file: string
  message_id: string
  subject: string
  from_addr: string
  outcome: string
  reason: string
  llm: string
  model: string
  steps: number
  input_tokens: number
  output_tokens: number
  cost_usd: number
  flags: Flag[]
  status: string
  error: string | null
  started_at: string | null
  finished_at: string | null
  trace_sha256: string | null
}

export interface TraceEvent {
  seq: number
  ts: string
  run_id: string
  type: string
  data: Record<string, unknown>
  prev?: string
  hash?: string
}

export interface RunTrace {
  schema?: number
  run_id?: string
  events?: TraceEvent[]
  integrity?: { sha256?: string }
  [key: string]: unknown
}

export interface InboundMessage {
  id: string
  message_id: string
  filename: string
  from_name: string
  from_addr: string
  subject: string
  received_at: string | null
  preview: string
  hidden_count: number
  injection_phrases: string[]
  status: string
  outcome: string
  reason: string
  run_id: string | null
  flags: Flag[]
  blob_url: string | null
  created_at: string | null
  updated_at: string | null
  visible_text?: string
  hidden?: { kind: string; text: string }[]
  raw_email?: string
}

export interface ReviewEmail {
  from_name: string
  from_addr: string
  subject: string
  date: string
  visible_text: string
  truncated?: boolean
  hidden: { kind: string; text: string }[]
  injection_phrases: string[]
}

export interface ReviewDraft {
  reply_body?: string
  slot_start?: string
  slot_end?: string
}

export interface ReviewActionItem {
  id: string
  review_id: string
  action: string
  actor: string
  note: string
  payload: Record<string, unknown>
  created_at: string | null
}

export interface ReviewItem {
  id: string
  run_id: string
  message_id: string
  file: string
  reason: string
  flags: Flag[]
  status: string
  created_at: string | null
  reviewed_at: string | null
  reviewed_by: string | null
  note: string
  resolution_run_id: string | null
  resolution_outcome: string
  blob_url: string | null
  draft: ReviewDraft | null
  email: ReviewEmail | null
}

export interface OutboxItem {
  id: string
  run_id: string
  kind: string
  to_addr: string
  subject: string
  preview: string
  body_length: number
  in_reply_to: string
  blob_url: string | null
  created_at: string | null
  body?: string
  raw_eml?: string
}

export interface NoteItem {
  id: string
  run_id: string
  kind: string
  title: string
  body: string
  day: string
  created_at: string | null
}

export interface RunDetail {
  run: RunItem & { trace: RunTrace }
  events: TraceEvent[]
  inbound: InboundMessage | null
  review: ReviewItem | null
  outbox: OutboxItem[]
  notes: NoteItem[]
}

export interface CalendarEvent {
  id: string
  uid: string
  summary: string
  status: string
  start: string
  end: string
  rrule: string | null
  exdates: string[]
  rdates: string[]
  source: string
  run_id: string | null
  recurring: boolean
  occurrence: boolean
  created_at: string | null
  unreadable?: boolean
  reason?: string
}

export interface CalendarList {
  items: CalendarEvent[]
  start: string
  end: string
  count: number
}

export interface AuditEvent {
  seq: number
  ts: string
  run_id: string
  type: string
  data: Record<string, unknown>
  prev: string
  hash: string
}

export interface AuditVerify {
  ok: boolean
  first_bad_seq: number | null
  events: number
  verified_at?: string
}

export interface QueueStats {
  pending: number
  running: number
  completed: number
  dead: number
  due: number
  total: number
}

export interface QueueJob {
  id: string
  type: string
  payload: Record<string, unknown>
  idempotency_key: string | null
  status: string
  attempts: number
  max_attempts: number
  run_after: string | null
  last_error: string | null
  result: Record<string, unknown> | null
  published_at: string | null
  remote_id: string | null
  created_at: string | null
  updated_at: string | null
  started_at: string | null
  finished_at: string | null
}

export interface ActivityItem {
  seq: number
  ts: string
  run_id: string
  type: string
  summary: string
}

export interface OverviewStats {
  runs_total: number
  runs_today: number
  runs_24h: number
  outcomes: Record<string, number>
  run_statuses: Record<string, number>
  inbound_total: number
  inbound_by_status: Record<string, number>
  reviews_total: number
  reviews_by_status: Record<string, number>
  pending_reviews: number
  calendar_total: number
  calendar_upcoming: number
  calendar_today: number
  outbox_total: number
  audit_events: number
  contacts_total: number
}

export interface Overview {
  agent: AgentStatus
  kill_switch: { active: boolean; reason: string; updated_at: string | null; updated_by: string }
  stats: OverviewStats
  queue: QueueStats
  audit: { ok: boolean; first_bad_seq: number | null; events: number }
  recent_runs: RunItem[]
  pending_reviews: ReviewItem[]
  upcoming_events: CalendarEvent[]
  activity: ActivityItem[]
  database: string
  environment: string
  workspace: { owner_name: string; owner_address: string; default_timezone: string }
  features: { queue_mode: string; inline_jobs: boolean; workflows_enabled: boolean; blob_enabled: boolean }
}

export interface SettingsValues {
  [key: string]: string | number | boolean
  owner_name: string
  owner_address: string
  default_timezone: string
  max_steps: number
  run_timeout_sec: number
  max_replies_per_hour: number
  max_bookings_per_day: number
  allow_first_contact: boolean
  poll_sec: number
  llm_provider: string
  llm_model: string
  price_in_per_mtok: number
  price_out_per_mtok: number
}

export interface SettingsEnvironment {
  environment: string
  database: string
  llm_provider: string
  llm_model: string
  llm_configured: boolean
  queue_mode: string
  inline_jobs: boolean
  workflows_enabled: boolean
  blob_enabled: boolean
  cookie_secure: boolean
  demo_seed_enabled: boolean
  session_ttl_sec: number
  cron_configured: boolean
  ingest_configured: boolean
  admin_bootstrap_configured: boolean
  signup_mode: string
  signup_role: string
}

export interface SettingsPayload {
  settings: SettingsValues
  overrides: Partial<SettingsValues>
  defaults: SettingsValues
  environment: SettingsEnvironment
}

export interface Paged<T> {
  items: T[]
  total: number
  limit: number
  offset: number
}

export interface InboxList extends Paged<InboundMessage> {
  counts: Record<string, number>
}

export interface InboxDetail {
  message: InboundMessage
  run: RunItem | null
  review: ReviewItem | null
  outbox: OutboxItem[]
}

export interface ReviewList extends Paged<ReviewItem> {
  pending: number
}

export interface ReviewDetail {
  review: ReviewItem
  inbound: InboundMessage | null
  run: RunItem | null
  resolution_run: RunItem | null
  actions: ReviewActionItem[]
}

export interface ReviewApproveResult {
  review: ReviewItem
  resolved: boolean
  result: { run_id: string; outcome: string; reason: string; status: string }
}

export interface AuditList extends Paged<AuditEvent> {}

export interface JobList extends Paged<QueueJob> {
  stats: QueueStats
}

export interface IngestResult {
  id: string
  duplicate: boolean
  inbound: InboundMessage | null
  job: QueueJob | null
  result: { run_id: string; outcome: string; reason: string } | null
}

export interface ErrorEnvelope {
  error?: { code?: string; message?: string; details?: unknown }
}
