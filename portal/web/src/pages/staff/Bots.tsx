import { useEffect, useState } from 'react'
import { Link } from 'react-router'
import { api, coins, formatDate, formatDay, spentCoins, type BotRow, type BotsOverview, type StaffConfig } from '../../api'
import { Shell } from '../../components/Shell'
import { Alert, Card, cx, StatusBadge } from '../../components/ui'
import { useStaff } from './useStaff'

const DAY = 86_400_000

/** Coins nearly used up (under 20 % of the period) or the Free test ends within 2 days. */
export function runningOut(b: BotRow, now = Date.now()): boolean {
  const low = b.monthly_limit !== null && b.coins_left !== null && b.monthly_limit > 0 && b.coins_left < b.monthly_limit * 0.2
  const trial = b.trial_end !== null && new Date(b.trial_end).getTime() - now < 2 * DAY
  return low || trial
}

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <Card className="p-4">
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
    <div className="min-w-[150px]">
      <div className="tabular-nums text-ink">
        {spentCoins(b.spent)} <span className="text-ink-3">из {coins(total)}</span>
      </div>
      <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-sunken" aria-hidden>
        <div className={cx('h-full rounded-full', share >= 0.8 ? 'bg-danger' : 'bg-accent')} style={{ width: `${share * 100}%` }} />
      </div>
    </div>
  )
}

export function Bots() {
  const { staff, logout } = useStaff()
  const [data, setData] = useState<BotsOverview | null>(null)
  const [tariffs, setTariffs] = useState<Record<string, string>>({})
  const [onlyLow, setOnlyLow] = useState(false)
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

  const rows = (data?.bots ?? []).filter((b) => !onlyLow || runningOut(b))
  const low = (data?.bots ?? []).filter((b) => runningOut(b)).length

  return (
    <Shell subtitle="Боты и расход" home="/staff" user={staff?.email} onLogout={logout} wide>
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-[22px] font-extrabold tracking-tight text-ink">Боты и расход коинов</h1>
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
      {data && (
        <>
          <div className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-4" data-testid="bots-totals">
            <Stat label="Ботов" value={String(data.totals.bots)} hint={`работают: ${data.totals.active}`} />
            <Stat label="Коинов за 30 дней" value={spentCoins(data.totals.coins_30d)} hint="по всем ботам" />
            <Stat label="Расход модели за 30 дней" value={`$${data.totals.usd_30d.toFixed(2)}`} hint="1 коин = $0.001" />
            <Stat label="Скоро закончатся" value={String(low)} hint="коинов < 20 % или тест ≤ 2 дней" />
          </div>
          <label className="mt-4 inline-flex items-center gap-2 text-[13.5px] text-ink-2">
            <input type="checkbox" checked={onlyLow} onChange={(e) => setOnlyLow(e.target.checked)} />
            Только те, у кого скоро закончатся коины или тест
          </label>
          <Card className="mt-3 overflow-x-auto">
            {rows.length === 0 ? (
              <p className="p-5 text-[13.5px] text-ink-3">{onlyLow ? 'Таких ботов нет' : 'Ботов пока нет'}</p>
            ) : (
              <table className="w-full text-left text-[13.5px]">
                <thead className="border-b border-line text-[12px] font-semibold text-ink-3">
                  <tr>
                    <th className="px-4 py-2.5">Компания</th>
                    <th className="px-4 py-2.5">Статус</th>
                    <th className="px-4 py-2.5">Тариф</th>
                    <th className="px-4 py-2.5">Потрачено за период</th>
                    <th className="px-4 py-2.5">Осталось</th>
                    <th className="px-4 py-2.5">Действует до</th>
                    <th className="px-4 py-2.5 text-right">За 30 дней</th>
                    <th className="px-4 py-2.5">Последний запрос</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {rows.map((b) => (
                    <tr key={b.id} data-testid="bot-row" className={cx(runningOut(b) && 'bg-warn/5')}>
                      <td className="px-4 py-3">
                        <Link to={`/staff/applications/${b.id}`} className="font-semibold text-ink hover:text-accent">
                          {b.company}
                        </Link>
                        <div className="text-[12px] text-ink-3">
                          {b.slug}
                          {b.local_install && ' · локальная установка'}
                        </div>
                      </td>
                      <td className="px-4 py-3">
                        <StatusBadge status={b.status} />
                      </td>
                      <td className="px-4 py-3 text-ink-2">{b.tariff ? tariffs[b.tariff] ?? b.tariff : '—'}</td>
                      <td className="px-4 py-3">
                        <Meter b={b} />
                      </td>
                      <td className="px-4 py-3 tabular-nums text-ink">{b.coins_left === null ? '—' : coins(b.coins_left)}</td>
                      <td className="px-4 py-3 tabular-nums text-ink-2">
                        {formatDay(b.trial_end ?? b.period_end)}
                        {b.trial_end && <span className="text-ink-3"> (тест)</span>}
                      </td>
                      <td className="px-4 py-3 text-right tabular-nums">
                        <div className="text-ink">{spentCoins(b.coins_30d)}</div>
                        <div className="text-[12px] text-ink-3">запросов: {b.requests_30d}</div>
                      </td>
                      <td className="px-4 py-3 tabular-nums text-ink-2">{b.last_used_at ? formatDate(b.last_used_at) : 'не было'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Card>
        </>
      )}
    </Shell>
  )
}
