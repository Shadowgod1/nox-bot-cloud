import { formatDate, type BotStats } from '../../api'
import { cx } from '../../components/ui'

/** The provisioner reports every ~5 minutes: older data means the bot (or the provisioner) is not answering. */
export const STALE_MS = 20 * 60_000

export type WaTone = 'ok' | 'warn' | 'danger' | 'muted'

export interface WaState {
  label: string
  tone: WaTone
  /** linked to a number and answering clients */
  connected: boolean
}

/** WhatsApp state of a bot from its last report; no report yet / stale report / bot unreachable come first. */
export function waState(stats: BotStats | null | undefined, now = Date.now()): WaState {
  if (!stats) return { label: 'Нет данных', tone: 'muted', connected: false }
  if (!stats.reachable) return { label: 'Бот не отвечает', tone: 'danger', connected: false }
  if (now - new Date(stats.collected_at).getTime() > STALE_MS) return { label: 'Данные устарели', tone: 'muted', connected: false }
  switch (stats.wa_status) {
    case 'open':
      return { label: 'Подключён', tone: 'ok', connected: true }
    case 'degraded':
      return { label: 'Сбои отправки', tone: 'warn', connected: true }
    case 'connecting':
      return { label: 'Подключается', tone: 'warn', connected: false }
    default:
      return { label: 'Не подключён', tone: 'danger', connected: false }
  }
}

/** 77012345678 -> +7 701 234 56 78 (Kazakhstan / Russia), anything else -> +digits. */
export function formatPhone(digits: string | null | undefined): string {
  if (!digits) return ''
  const m = /^7(\d{3})(\d{3})(\d{2})(\d{2})$/.exec(digits)
  return m ? `+7 ${m[1]} ${m[2]} ${m[3]} ${m[4]}` : `+${digits}`
}

const TONE: Record<WaTone, string> = {
  ok: 'bg-ok/12 text-ok',
  warn: 'bg-warn/12 text-warn',
  danger: 'bg-danger/10 text-danger',
  muted: 'bg-sunken text-ink-3',
}

export function WaBadge({ stats, now }: { stats: BotStats | null | undefined; now?: number }) {
  const s = waState(stats, now)
  return (
    <span data-testid="wa-badge" className={cx('inline-flex h-6 items-center gap-1.5 rounded-full px-2.5 text-[12.5px] font-semibold', TONE[s.tone])}>
      <span className="size-1.5 rounded-full bg-current" aria-hidden />
      {s.label}
    </span>
  )
}

/** One line under the badge: the number and since when, or the error, or when the data came. */
export function waDetail(stats: BotStats | null | undefined): string {
  if (!stats) return 'бот ещё не присылал данные'
  if (!stats.reachable) return stats.error ?? ''
  if (stats.wa_status === 'open' || stats.wa_status === 'degraded') {
    const since = stats.wa_linked_at ? ` с ${formatDate(stats.wa_linked_at)}` : ''
    return `${formatPhone(stats.wa_phone)}${since}`.trim()
  }
  return 'номер не привязан'
}
