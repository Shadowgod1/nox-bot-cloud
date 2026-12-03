import { formatDate, type BotStats } from '../../api'
import { waDetail, WaBadge } from './botStats'

/** The bot's own report in the application card: WhatsApp and activity of the last 30 days. */
export function BotActivity({ stats }: { stats: BotStats | null | undefined }) {
  const items: [string, string][] = stats
    ? [
        ['Диалогов за 30 дней', `${stats.conversations_30d} (всего ${stats.conversations})`],
        ['Ждут оператора', String(stats.needs_operator)],
        ['Сообщений от клиентов', String(stats.msgs_in_30d)],
        ['Ответов бота / оператора', `${stats.msgs_bot_30d} / ${stats.msgs_operator_30d}`],
        ['Заявок на запись', `${stats.bookings_30d} (подтверждено ${stats.bookings_confirmed_30d})`],
        ['Последнее сообщение клиента', stats.last_inbound_at ? formatDate(stats.last_inbound_at) : 'не было'],
      ]
    : []
  return (
    <div className="flex flex-col gap-3 text-[13.5px]" data-testid="bot-activity">
      <div className="flex flex-wrap items-center gap-3">
        <WaBadge stats={stats} />
        <span className="text-ink-2">{waDetail(stats)}</span>
      </div>
      {stats?.wa_status !== 'open' && stats?.wa_error && (
        <p className="text-[12.5px] text-ink-3">Последняя ошибка бота: {stats.wa_error}</p>
      )}
      {stats && stats.inbound_failed_24h > 0 && (
        <p className="text-[12.5px] text-danger">Не обработано входящих за сутки: {stats.inbound_failed_24h}</p>
      )}
      {items.length > 0 && (
        <dl className="grid grid-cols-2 gap-x-4 gap-y-2 sm:grid-cols-3">
          {items.map(([k, v]) => (
            <div key={k}>
              <dt className="text-[12px] font-semibold text-ink-3">{k}</dt>
              <dd className="tabular-nums text-ink">{v}</dd>
            </div>
          ))}
        </dl>
      )}
      <p className="text-[12px] text-ink-3">
        {stats ? `Данные от бота на ${formatDate(stats.collected_at)}, обновляются каждые 5 минут.` : 'Бот ещё не присылал данные: они приходят каждые 5 минут.'}
      </p>
    </div>
  )
}
