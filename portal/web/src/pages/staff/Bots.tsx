import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { api, coins, formatDate, formatDay, spentCoins, type BotRow, type BotsOverview, type StaffConfig } from '../../api'
import { Shell } from '../../components/Shell'
import { Alert, Card, cx, StatusBadge } from '../../components/ui'
import { waDetail, WaBadge, waState } from './botStats'
import { useStaff } from './useStaff'

const DAY = 86_400_000

/** Coins nearly used up (under 20 % of the period) or the Free test ends within 2 days. */
export function runningOut(b: BotRow, now = Date.now()): boolean {
  const low = b.monthly_limit !== null && b.coins_left !== null && b.monthly_limit > 0 && b.coins_left < b.monthly_limit * 0.2
  const trial = b.trial_end !== null && new Date(b.trial_end).getTime() - now < 2 * DAY
  return low || trial
}

/** A created bot that does not answer clients: WhatsApp not linked, stale data or the bot is down. */
export function notWorking(b: BotRow, now = Date.now()): boolean {
  return b.status === 'active' && !waState(b.stats, now).connected
}

function Stat({ label, value, hint, testId }: { label: string; value: string; hint?: string; testId?: string }) {
  return (
    <Card className="p-4" data-testid={testId}>
      <div className="text-[12.5px] font-semibold text-ink-3">{label}</div>
      <div className="mt-1 text-[24px] font-extrabold tabular-nums tracking-tight text-ink">{value}</div>
      {hint && <div className="mt-0.5 text-[12px] text-ink-3">{hint}</div>}
    </Card>
  )
}

function Meter({ b }: { b: BotRow }) {
  if (b.monthly_limit === null || b.spent === null) return <span className="text-ink-3">—</span>
  const total = b.spent + (b.coins_left ?? 0)
  const share = total > 0 ? Math.min(b.spent / total, 1) : 0
  return (
    <div className="min-w-[140px]">
      <div className="tabular-nums text-ink">
        {spentCoins(b.spent)} <span className="text-ink-3">из {coins(total)}</span>
      </div>
      <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-sunken" aria-hidden>
        <div className={cx('h-full rounded-full', share >= 0.8 ? 'bg-danger' : 'bg-accent')} style={{ width: `${share * 100}%` }} />
      </div>
    </div>
  )
}

/** Coins of all bots per day: one series, thin bars, a tooltip per day; a sentence for screen readers. */
export function DailyCoins({ days }: { days: { day: string; coins: number }[] }) {
  const [hover, setHover] = useState<number | null>(null)
  if (days.length === 0) return null
  const max = Math.max(...days.map((d) => d.coins), 1)
  const total = days.reduce((a, d) => a + d.coins, 0)
  const label = (iso: string) => `${iso.slice(8, 10)}.${iso.slice(5, 7)}`
  const h = 120
  return (
    <Card className="p-4" data-testid="daily-coins">
      <div className="flex items-baseline gap-2">
        <h2 className="text-[14px] font-bold text-ink">Расход коинов по дням</h2>
        <span className="text-[12.5px] text-ink-3">30 дней, все боты · всего {spentCoins(total)}</span>
        <span className="ml-auto text-[12.5px] tabular-nums text-ink-2" aria-live="polite">
          {hover !== null ? `${label(days[hover].day)}: ${spentCoins(days[hover].coins)} коинов` : ''}
        </span>
      </div>
      <p className="sr-only">
        Расход по дням: {days.map((d) => `${label(d.day)} — ${spentCoins(d.coins)}`).join('; ')}
      </p>
      <div className="relative mt-3" style={{ height: h }} aria-hidden onMouseLeave={() => setHover(null)}>
        <div className="absolute inset-x-0 bottom-0 border-t border-line" />
        <div className="absolute inset-0 flex items-end gap-[2px]">
          {days.map((d, i) => (
            <div key={d.day} className="flex h-full flex-1 items-end" onMouseEnter={() => setHover(i)} title={`${label(d.day)}: ${spentCoins(d.coins)}`}>
              <div
                className={cx('w-full rounded-t-[4px]', hover === i ? 'bg-accent-hover' : 'bg-accent', d.coins === 0 && 'opacity-0')}
                style={{ height: `${Math.max((d.coins / max) * 100, d.coins > 0 ? 2 : 0)}%` }}
              />
            </div>
          ))}
        </div>
      </div>
      <div className="mt-1.5 flex justify-between text-[11.5px] tabular-nums text-ink-3">
        <span>{label(days[0].day)}</span>
        <span>сегодня</span>
      </div>
    </Card>
  )
}

const FUNNEL_STEPS: [keyof NonNullable<BotsOverview['funnel']>, string][] = [
  ['registered', 'Зарегистрировались'],
  ['verified', 'Подтвердили почту'],
  ['tariff_chosen', 'Выбрали тариф'],
  ['bot_created', 'Бот создан'],
  ['wa_connected', 'Подключили WhatsApp'],
  ['paid', 'Оплатили'],
]

export function FunnelCard({ funnel }: { funnel: NonNullable<BotsOverview['funnel']> }) {
  const top = Math.max(funnel.registered, 1)
  return (
    <Card className="p-4" data-testid="funnel">
      <h2 className="text-[14px] font-bold text-ink">Воронка заявок</h2>
      <p className="text-[12.5px] text-ink-3">заявки за 30 дней и до какого шага дошли</p>
      <ul className="mt-3 flex flex-col gap-2">
        {FUNNEL_STEPS.map(([key, name]) => {
          const n = funnel[key]
          return (
            <li key={key} className="grid grid-cols-[150px_1fr_64px] items-center gap-3 text-[13px]">
              <span className="text-ink-2">{name}</span>
              <div className="h-2 overflow-hidden rounded-full bg-sunken" aria-hidden>
                <div className="h-full rounded-full bg-accent" style={{ width: `${(n / top) * 100}%` }} />
              </div>
              <span className="text-right tabular-nums text-ink">
                {n}
                {key !== 'registered' && funnel.registered > 0 && (
                  <span className="text-ink-3"> · {Math.round((n / funnel.registered) * 100)}%</span>
                )}
              </span>
            </li>
          )
        })}
      </ul>
    </Card>
  )
}

type Filter = 'all' | 'not_working' | 'running_out'

export function Bots() {
  const { staff, logout } = useStaff()
  const [data, setData] = useState<BotsOverview | null>(null)
  const [tariffs, setTariffs] = useState<Record<string, string>>({})
  const [filter, setFilter] = useState<Filter>('all')
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!staff) return
    api
      .get<BotsOverview>('/api/staff/bots')
      .then((r) => {
        setData(r)
        setError(null)
      })
      .catch((err) => setError(err instanceof Error ? err.message : 'Ошибка загрузки'))
    api
      .get<StaffConfig>('/api/staff/config')
      .then((c) => setTariffs(Object.fromEntries(c.tariffs.map((t) => [t.code, t.name]))))
      .catch(() => undefined)
  }, [staff])

  const all = data?.bots ?? []
  const counts: Record<Filter, number> = {
    all: all.length,
    not_working: all.filter((b) => notWorking(b)).length,
    running_out: all.filter((b) => runningOut(b)).length,
  }
  const rows = all.filter((b) => filter === 'all' || (filter === 'not_working' ? notWorking(b) : runningOut(b)))
  const t = data?.totals

  return (
    <Shell subtitle="Боты и статистика" home="/staff" user={staff?.email} onLogout={logout} wide>
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-[22px] font-extrabold tracking-tight text-ink">Боты и статистика</h1>
        <Link to="/staff" className="ml-auto text-[13.5px] font-semibold text-accent hover:text-accent-hover">
          Заявки
        </Link>
      </div>
      {staff?.role === 'viewer' && (
        <p className="mt-1 text-[13px] text-ink-3" data-testid="view-only">
          Режим просмотра: данные видны, действия с заявками и ботами недоступны.
        </p>
      )}
      {error && (
        <div className="mt-4">
          <Alert>{error}</Alert>
        </div>
      )}
      {data && t && (
        <>
          <div className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-4" data-testid="bots-totals">
            <Stat label="Подключено к WhatsApp" value={`${t.wa_connected ?? 0} из ${t.bots}`} hint={`ботов создано: ${t.active}`} />
            <Stat label="Диалогов за 30 дней" value={String(t.conversations_30d ?? 0)} hint={`ждут оператора: ${t.needs_operator ?? 0}`} />
            <Stat
              label="Сообщений за 30 дней"
              value={String(t.msgs_in_30d ?? 0)}
              hint={`от клиентов · бот ответил ${t.msgs_bot_30d ?? 0}, оператор ${t.msgs_operator_30d ?? 0}`}
            />
            <Stat label="Заявок на запись" value={String(t.bookings_30d ?? 0)} hint="за 30 дней" />
            <Stat label="Коинов за 30 дней" value={spentCoins(t.coins_30d)} hint="по всем ботам" />
            <Stat label="Расход модели" value={`$${t.usd_30d.toFixed(2)}`} hint="за 30 дней · 1 коин = $0.001" />
            <Stat label="Не работают" value={String(counts.not_working)} hint="бот создан, WhatsApp не отвечает" testId="stat-not-working" />
            <Stat label="Скоро закончатся" value={String(counts.running_out)} hint="коинов < 20 % или тест ≤ 2 дней" />
          </div>
          <div className="mt-3 grid gap-3 lg:grid-cols-[1fr_420px]">
            <DailyCoins days={data.daily ?? []} />
            {data.funnel && <FunnelCard funnel={data.funnel} />}
          </div>
          <div className="mt-4 flex flex-wrap gap-1.5" role="tablist" aria-label="Фильтр ботов">
            {(
              [
                ['all', 'Все'],
                ['not_working', 'Не работают'],
                ['running_out', 'Скоро закончатся'],
              ] as [Filter, string][]
            ).map(([f, name]) => (
              <button
                key={f}
                role="tab"
                aria-selected={filter === f}
                onClick={() => setFilter(f)}
                className={cx(
                  'h-8 rounded-nx border px-3 text-[13px] font-semibold',
                  filter === f ? 'border-accent bg-accent text-on-accent' : 'border-line bg-surface text-ink-2 hover:bg-sunken',
                )}
              >
                {name}
                <span className={cx('ml-1.5 tabular-nums', filter === f ? 'text-on-accent/75' : 'text-ink-3')}>{counts[f]}</span>
              </button>
            ))}
          </div>
          <Card className="mt-3 overflow-x-auto">
            {rows.length === 0 ? (
              <p className="p-5 text-[13.5px] text-ink-3">{filter === 'all' ? 'Ботов пока нет' : 'Таких ботов нет'}</p>
            ) : (
              <table className="w-full text-left text-[13.5px]">
                <thead className="border-b border-line text-[12px] font-semibold text-ink-3">
                  <tr>
                    <th className="px-4 py-2.5">Компания</th>
                    <th className="px-4 py-2.5">WhatsApp</th>
                    <th className="px-4 py-2.5 text-right">Диалоги, 30 дн.</th>
                    <th className="px-4 py-2.5 text-right">Сообщения, 30 дн.</th>
                    <th className="px-4 py-2.5 text-right">Заявки</th>
                    <th className="px-4 py-2.5">Коины периода</th>
                    <th className="px-4 py-2.5">Действует до</th>
                    <th className="px-4 py-2.5">Последнее от клиента</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {rows.map((b) => {
                    const s = b.stats
                    return (
                      <tr key={b.id} data-testid="bot-row" className={cx((notWorking(b) || runningOut(b)) && 'bg-warn/5')}>
                        <td className="px-4 py-3">
                          <Link to={`/staff/applications/${b.id}`} className="font-semibold text-ink hover:text-accent">
                            {b.company}
                          </Link>
                          <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[12px] text-ink-3">
                            <span>{b.slug}</span>
                            <span>{b.tariff ? tariffs[b.tariff] ?? b.tariff : ''}</span>
                            {b.local_install && <span>локальная установка</span>}
                          </div>
                          {b.status !== 'active' && (
                            <div className="mt-1">
                              <StatusBadge status={b.status} />
                            </div>
                          )}
                        </td>
                        <td className="px-4 py-3">
                          {b.local_install ? (
                            <span className="text-ink-3">на сервере клиента</span>
                          ) : (
                            <>
                              <WaBadge stats={s} />
                              <div className="mt-1 max-w-[220px] truncate text-[12px] text-ink-3" title={s?.wa_error ?? undefined}>
                                {waDetail(s)}
                              </div>
                            </>
                          )}
                        </td>
                        <td className="px-4 py-3 text-right tabular-nums">
                          <div className="text-ink">{s ? s.conversations_30d : '—'}</div>
                          {s && s.needs_operator > 0 && <div className="text-[12px] text-warn">ждут оператора: {s.needs_operator}</div>}
                        </td>
                        <td className="px-4 py-3 text-right tabular-nums">
                          <div className="text-ink">{s ? s.msgs_in_30d : '—'}</div>
                          {s && <div className="text-[12px] text-ink-3">бот {s.msgs_bot_30d} · оператор {s.msgs_operator_30d}</div>}
                        </td>
                        <td className="px-4 py-3 text-right tabular-nums">
                          <div className="text-ink">{s ? s.bookings_30d : '—'}</div>
                          {s && s.bookings_30d > 0 && <div className="text-[12px] text-ink-3">подтв. {s.bookings_confirmed_30d}</div>}
                        </td>
                        <td className="px-4 py-3">
                          <Meter b={b} />
                          <div className="mt-1 text-[12px] tabular-nums text-ink-3">
                            за 30 дн. {spentCoins(b.coins_30d)} · запросов {b.requests_30d}
                          </div>
                        </td>
                        <td className="px-4 py-3 tabular-nums text-ink-2">
                          {formatDay(b.trial_end ?? b.period_end)}
                          {b.trial_end && <span className="text-ink-3"> (тест)</span>}
                        </td>
                        <td className="px-4 py-3 tabular-nums text-ink-2">
                          {s?.last_inbound_at ? formatDate(s.last_inbound_at) : 'не было'}
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            )}
          </Card>
        </>
      )}
    </Shell>
  )
}
