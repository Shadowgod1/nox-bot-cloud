// Types for the web <-> core contract. Source of truth: core/iler/api/*.py, core/iler/auth/schemas.py,
// core/iler/settings_models.py, core/iler/bookings/service.py, core/iler/engine/store.py.
// Hand-written until the OpenAPI generator is wired in; keep field names identical to core.

export type Role = 'owner' | 'operator'

/** GET /api/auth/me, POST /api/auth/login, POST /api/setup/owner, POST /api/users. */
export interface User {
  id: number
  email: string
  name: string
  role: Role
}

/** GET /api/users (owner only). */
export interface UserListItem extends User {
  created_at: string
  last_login_at: string | null
}

export interface UserCreate {
  email: string
  password: string
  name: string
  role: Role
}

export interface Ok {
  ok: boolean
}

export interface SetupState {
  needs_setup: boolean
  /** The owner was created from the Nox portal and has not finished the wizard (it starts after the owner step). */
  wizard_pending?: boolean
}

/** GET /api/brand (no session needed): deploy-time brand of the admin, from ILER_BRAND. */
export interface BrandInfo {
  brand: string
}

export type WhatsAppState = 'close' | 'connecting' | 'open' | 'degraded'

/** GET /api/whatsapp/status and the `whatsapp.status` SSE event. */
export interface WhatsAppStatus {
  status: WhatsAppState
  phone: string | null
  last_error: string | null
  /** Only on the SSE event sent when the number has been down for a while. */
  alert?: boolean
  down_minutes?: number
}

/** GET /api/dashboard. */
export interface Dashboard {
  whatsapp: { status: WhatsAppState; phone: string | null }
  bot_enabled: boolean
  today: {
    /** Distinct conversations with at least one message today. */
    conversations: number
    client_messages: number
    bot_replies: number
    /** All requests currently awaiting a decision (not only today's). */
    bookings_pending: number
    /** Requests created today. */
    bookings_total: number
  }
  errors_24h: {
    /** Failed LLM attempts in the last 24 h. */
    llm: number
    /** Outbound messages that ended failed/uncertain in the last 24 h. */
    send: number
  }
  /** Result of the last backup attempt (status null = no backup has run yet). */
  backup: { status: 'ok' | 'error' | null; at: string | null; message: string | null }
  health: DashboardHealth
  coins: DashboardCoins
}

export interface DashboardHealth {
  last_bot_reply_at: string | null
  last_client_message_at: string | null
  /** Mean model latency of today's successful requests, ms. */
  avg_reply_ms_today: number | null
  /** Conversations that got status needs_operator today, for any reason. */
  handovers_today: number
  /** Share (0..1) of today's client conversations the bot answered itself (a handover reply does not count). */
  answered_share_today: number | null
}

/** ILER coins: 1 coin = $0.001 of model cost; the monthly limit is set by ILER. */
export interface DashboardCoins {
  /** 0 = no limit configured. */
  limit: number
  spent: number
  remaining: number | null
  percent: number | null
  exhausted: boolean
  avg_per_day: number
  projected_month: number
  /** Date (YYYY-MM-DD) the limit is reached at the current pace; null = lasts the month (or no limit). */
  runs_out_on: string | null
  days_in_month: number
  /** Every day from the 1st to today, zeros included. */
  days: { date: string; coins: number }[]
  by_model: { model: string; coins: number }[]
  /** Models used this month with no price entry: billed at the highest tariff. */
  unpriced_models: string[]
  /** "gateway": limit/remaining/spent come from the LLM gateway balance; days/by_model stay local stats. */
  source?: 'local' | 'gateway'
  /** Gateway: end of the paid period (ISO-8601). */
  period_end?: string | null
  /** Gateway, Free test: the test ends then (ISO-8601); the forecast and runs_out_on stop there too. */
  trial_end?: string | null
  /** Gateway: the balance could not be read just now; the last known value is shown. */
  stale?: boolean
  /** Gateway: when the shown balance was read (ISO-8601). */
  balance_at?: string | null
  /** Gateway: set while the bot hands every conversation to the operator. */
  blocked?: 'insufficient_coins' | 'key_revoked' | null
  /** Where the owner tops up coins; null = no link. */
  topup_url?: string | null
}

export type ConversationStatus = 'active' | 'paused' | 'needs_operator' | 'closed'

export type MessageAuthor = 'client' | 'bot' | 'operator' | 'system'

export interface LastMessage {
  text: string
  author: MessageAuthor
  direction: 'in' | 'out'
  created_at: string
}

/** Item of GET /api/conversations; also returned by takeover / release. */
export interface Conversation {
  id: number
  chat_jid: string
  phone: string
  name: string
  status: ConversationStatus
  paused_until: string | null
  last_message_at: string | null
  unread: number
  last_message: LastMessage | null
}

export interface Message {
  id: number
  conversation_id: number
  direction: 'in' | 'out'
  author: MessageAuthor
  text: string
  media: Record<string, unknown> | unknown[] | null
  created_at: string
  /** Our messages only; null when WhatsApp never confirmed the send. */
  status?: 'sent' | 'delivered' | 'read' | 'error' | null
  /** Emoji reactions: the client's and ours. */
  reactions?: { client?: string; me?: string } | null
}

/** POST /api/conversations/{id}/presence and the SSE event `presence`. */
export interface Presence {
  /** null = nothing known yet */
  state: 'online' | 'typing' | 'recording' | 'offline' | null
  /** null = hidden by the client or never seen */
  last_seen_at: string | null
}

/**
 * Cursor page (conversations and messages). `next_cursor` is opaque: pass it back as `?cursor=`.
 * Messages come newest first.
 */
export interface Page<T> {
  items: T[]
  next_cursor: string | null
}

export type BookingStatus = 'pending' | 'confirmed' | 'rejected' | 'expired'

/** Free-form dict filled by the LLM tool; these are the keys core knows how to describe. */
export interface BookingPayload {
  date?: string
  time?: string
  /** service or reason (salon, clinic, any business); seats / hours / zone are for seat bookings (club) */
  service?: string | null
  specialist?: string | null
  duration_hours?: number | string
  seats?: number | string
  zone?: string | null
  name?: string | null
  comment?: string | null
  [key: string]: unknown
}

/** GET /api/bookings returns a plain array (newest first, max 200); confirm / reject return one item. */
export interface Booking {
  id: number
  conversation_id: number
  payload: BookingPayload
  status: BookingStatus
  admin_note: string | null
  timeout_notified: boolean
  created_at: string
  decided_at: string | null
  decided_by: string | null
  /** Client phone and WhatsApp name from the conversation ('' when unknown). */
  phone: string
  name: string
}

export interface DayHours {
  open: string
  close: string
  closed: boolean
}

export const WEEKDAYS = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'] as const
export type Weekday = (typeof WEEKDAYS)[number]

export type WeeklyHours = { always_open: boolean } & Record<Weekday, DayHours>

export type AfterHoursMode = 'reply' | 'silent' | 'fixed_message'

export interface BotSettings {
  enabled: boolean
  name: string
  /** Template the prompt was last generated from (null = written by hand / never generated). */
  template_id: string | null
  /** Field values of that template's form (key -> text). */
  template_values: Record<string, string>
  /** The business prompt the bot actually uses (max 20000). While empty the bot does not reply. */
  prompt: string
  /** The prompt was edited manually since it was last generated from the template. */
  prompt_edited: boolean
  /** Short instructions of the owner; they win over the prompt. Changed through /api/bot-changes. */
  rules: BotRule[]
  hours: WeeklyHours
  after_hours_mode: AfterHoursMode
  after_hours_message: string
  greeting: string
  buffer_delay_seconds: number
  handover_pause_minutes: number
  memory_messages: number
  booking_confirm_template: string
  booking_reject_template: string
  booking_request_timeout_min: number
  booking_timeout_message: string
  /** Sent once per conversation when the coins run out and the conversation goes to the operator. */
  no_coins_message: string
  /** Price list ("Услуги и мастера"); the bot quotes prices only from here. */
  services: ServiceItem[]
  /** Masters / doctors with their working days. */
  staff: StaffMember[]
  /** Voice message without text: transcribe and answer (default), ask to write in text, or hand over. */
  voice_mode: 'transcribe' | 'ask_text' | 'handover'
  voice_message: string
  /** Photo: the bot looks at it and answers (default), thank and hand over, or only thank. Video is never read. */
  photo_mode: 'read' | 'handover' | 'reply'
  photo_message: string

  // reply rules
  /** Answer only contacts that did not write to the number before the bot was linked. */
  new_contacts_only: boolean
  /** Numbers the bot never answers (digits). */
  exclude_phones: string[]
  /** Inside working hours: reply as usual or stay silent (staff answers during the day). */
  work_hours_mode: WorkHoursMode
  /** IANA time zone of `hours` (default Asia/Almaty). */
  timezone: string
}

export interface BotRule {
  id: string
  text: string
}

/** One change proposed from the owner's phrase (core: engine/bot_change.py). */
export interface BotChangeAction {
  type: 'rule_add' | 'rule_set' | 'rule_remove' | 'service_set' | 'service_remove'
  id: string
  text: string
  name: string
  price: string
  /** What it was before the change (shown only). */
  before: string
  /** Price change in percent when it is suspiciously big (needs a confirmation), else 0. */
  jump: number
}

export interface BotChangePreview {
  understood: string
  /** Empty = nothing to apply, see `clarify`. */
  actions: BotChangeAction[]
  question: string
  /** What the bot answers now; for a corrected reply, what it did answer. */
  before: string
  reply: string
  handed_over: boolean
  clarify: string
  coins: number
}

export interface BotUndo {
  summary: string
  at: string
}

export interface BotChangeResult {
  bot: BotSettings
  undo: BotUndo | null
}

export interface ServiceItem {
  name: string
  /** As the owner writes it: "5 000 ₸", "от 5 000 ₸"; "от … ₸" or "" = not filled yet. */
  price: string
  duration_min: number | null
}

export interface StaffDay {
  works: boolean
  open: string
  close: string
}

export type StaffMember = {
  name: string
  role: string
  /** ServiceItem names. */
  services: string[]
  no_online_booking: boolean
  note: string
} & Record<Weekday, StaffDay>

/** POST /api/knowledge/import-prices: parsed rows, nothing saved. */
export interface PriceImportResult {
  source: 'text' | 'csv' | 'xlsx' | 'image'
  rows: ServiceItem[]
  warnings: string[]
  /** Photo: coins spent on recognition. */
  coins: number | null
}

/** GET /api/knowledge/import-prices: whether a photo can be recognised on this install. */
export interface PriceImportSupport {
  photo: boolean
  provider: string | null
}

/** GET /api/dashboard/roi?days=7|30. */
/** GET /api/dashboard/activity: overview charts. */
export interface ActivityDay {
  date: string
  conversations: number
  client_messages: number
  bot_replies: number
  bookings: number
  handovers: number
}

export interface ActivityTotals {
  conversations: number
  client_messages: number
  bot_replies: number
  bookings: number
  handovers: number
}

export interface Activity {
  days: number
  since: string
  series: ActivityDay[]
  hours: number[]
  totals: ActivityTotals
  previous: ActivityTotals
  median_reply_seconds: number | null
}

export interface RoiStats {
  days: 7 | 30
  since: string
  bot_conversations: number
  bookings: number
  after_hours_conversations: number
  handovers: number
  coins: number
  hours_source: 'settings' | 'default'
  has_activity: boolean
}

export type WorkHoursMode = 'reply' | 'silent'

/** GET/POST /api/settings/bot/pause */
export interface BotPauseState {
  enabled: boolean
}

export type LlmProvider = 'openai' | 'gemini' | 'anthropic'

/** Claude thinking depth (`output_config.effort`): low = fastest replies. */
export type AnthropicEffort = 'low' | 'medium' | 'high'

/**
 * Secret fields come back masked ("••••abcd") or null.
 * Sending the masked string back means "unchanged"; null or "" means "remove".
 */
export type SecretValue = string | null

export interface LlmSettings {
  provider: LlmProvider
  openai_model: string
  openai_fallback_model: string | null
  gemini_model: string
  anthropic_model: string
  anthropic_effort: AnthropicEffort
  emergency_provider: LlmProvider | null
}

export interface SmtpSettings {
  host: string
  port: number
  user: string
  password: SecretValue
  sender: string
  to: string[]
  starttls: boolean
}

export interface NotifySettings {
  admin_phones: string[]
  admin_group_jid: string | null
  smtp: SmtpSettings | null
  // lead notifications
  /** Write-only: "••••" when set, null when not. */
  telegram_bot_token: SecretValue
  telegram_chat_ids: string[]
  /** Address of this admin panel for links in notifications. */
  admin_url: string
}

/** POST /api/settings/notify/telegram/chats */
export interface TelegramChatsResult {
  ok: boolean
  chats: { id: string; title: string }[]
  error?: string
}

export interface NotifyChannelResult {
  ok: boolean
  sent: number
  error?: string | null
}

/** POST /api/settings/notify/test: channels that are not set up are null. */
export interface NotifyTestResult {
  whatsapp: NotifyChannelResult | null
  telegram: NotifyChannelResult | null
}

/** GET /api/settings/llm/providers: providers that have an ILER (vendor) key, in order anthropic, openai, gemini. */
export interface LlmProvidersResult {
  providers: LlmProvider[]
}

/** POST /api/settings/llm/test (body: optional unsaved LlmSettings; nothing is saved). */
export interface LlmTestResult {
  ok: boolean
  error?: string
}

export type TemplateFieldType = 'text' | 'textarea' | 'phone'

export interface TemplateField {
  key: string
  label: string
  type: TemplateFieldType
  required: boolean
  placeholder: string
  hint: string
  /** Prefilled text (typical FAQ, tone, booking rules) the owner edits; "" = empty. */
  default?: string
}

/** GET /api/templates item. defaults: optional BotSettings presets (e.g. name, greeting). */
export interface TemplateMeta {
  id: string
  name: string
  description: string
  fields: TemplateField[]
  defaults: Partial<BotSettings>
}

/** POST /api/templates/{id}/render body; saves nothing. Unknown keys / values > 4000 chars -> 422. */
export interface TemplateRenderRequest {
  values: Record<string, string>
}

/** missing: required field keys left empty. */
export interface TemplateRenderResult {
  prompt: string
  missing: string[]
}

export type TestMedia = 'audio' | 'image'

export interface ChatTurn {
  role: 'user' | 'assistant'
  content: string
  /** Simulated attachment of a client message (test chat). */
  media?: TestMedia
  /** Test chat: the photo itself (data URL); the bot sees it when photo_mode is 'read'. */
  image?: string
  /** Tool calls an earlier bot reply made (test chat): core builds the client card of the test from them. */
  tool_calls?: { name: string; args: Record<string, unknown>; error: string | null }[]
}

/** GET /api/conversations/{id}/client: what the bot knows about the client (core engine/client_memory). */
export interface ClientCard {
  /** The name the client gave themselves ("" = not given; the WhatsApp name is in the conversation). */
  name: string
  /** One lasting fact per item, oldest first. */
  notes: string[]
  /** Last booking requests, newest first. */
  bookings: { id: number; service: string; when: string; status: BookingStatus; created_at: string }[]
  updated_at: string | null
}

export interface ToolCallInfo {
  name: string
  args: Record<string, unknown>
  result: unknown
  error: string | null
}

export interface TestChatResponse {
  reply: string
  tool_calls: ToolCallInfo[]
  /** In WhatsApp the conversation would go to the operator. */
  handed_over?: boolean
  /** LLM spend of this reply; null = no model call (fixed voice / photo reply). */
  usage?: { coins: number; input_tokens: number; output_tokens: number } | null
}

/** GET /api/system/version. `current` / `available` are null when the updater is unreachable. */
export interface VersionInfo {
  current: string | null
  available: string | null
  core_version: string
  updater_available: boolean
  /** cloud: Nox service rolls out versions itself, the panel offers no update */
  managed?: boolean
}

export type UpdateState =
  | 'queued'
  | 'backup'
  | 'pulling'
  | 'restarting'
  | 'healthy'
  | 'rolled_back'
  | 'failed'

/** GET /api/system/update/status[?job_id=]; without job_id the last persisted job is used. */
export interface UpdateStatus {
  job_id: string | null
  /** null when no update was ever started. */
  state: UpdateState | null
  log: string
}

export interface BackupInfo {
  name: string
  size: number
  created_at: string
  sha256: string | null
}

/** GET /api/backups. */
export interface BackupList {
  items: BackupInfo[]
}

/** POST /api/backups/{name}/restore (synchronous: returns once the databases are restored). */
export interface RestoreResult {
  restored: string
  version: string | null
  safety_backup: string
  redis: string
}

export interface ApiErrorBody {
  error: { code: string; message: string }
}

/** Conversation row as published by the engine (core/iler/engine/store.py conv_dict): no last_message. */
export type ConversationRow = Omit<Conversation, 'last_message'> & { created_at?: string }

/**
 * SSE payloads (GET /api/events):
 * - message.new: `{conversation_id, message}` (engine/store.py);
 * - message.updated: same shape: a tick or a reaction of a stored message changed;
 * - presence: online / typing of an open chat (iler/presence.py);
 * - conversation.updated: `{conversation: row}` (engine/store.py publishes every change); the flat
 *   Conversation shape is still accepted for compatibility with older cores;
 * - booking.updated: `{booking}`;
 * - whatsapp.status: WhatsAppStatus.
 */
export type ServerEvent =
  | { type: 'message.new'; data: { conversation_id: number; message: Message & { evo_message_id?: string | null } } }
  | { type: 'message.updated'; data: { conversation_id: number; message: Message & { evo_message_id?: string | null } } }
  | { type: 'presence'; data: Presence & { conversation_id: number } }
  | { type: 'conversation.updated'; data: Conversation | { conversation: ConversationRow } }
  | { type: 'booking.updated'; data: { booking: Booking } }
  | { type: 'whatsapp.status'; data: WhatsAppStatus }
  | { type: 'bot.status'; data: BotPauseState }

/* ---------- webhook to the owner's CRM ---------- */

export type WebhookEvent = 'booking.created' | 'booking.updated' | 'handover.created'

/** GET/PUT /api/settings/webhook */
export interface WebhookSettings {
  url: string
  /** Write-only: "••••" when set, null when not. */
  secret: SecretValue
  events: WebhookEvent[]
}

/** POST /api/settings/webhook/test */
export interface WebhookTestResult {
  ok: boolean
  status: number | null
  error: string | null
}

/** GET /api/settings/webhook/deliveries */
export interface WebhookDelivery {
  id: number
  event: string
  status: 'pending' | 'sent' | 'failed'
  attempts: number
  last_status: number | null
  last_error: string | null
  created_at: string
  sent_at: string | null
  next_at: string
}
