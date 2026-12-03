import { render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import type { BotRow } from '../api'
import { json, mockFetch } from '../test/utils'
import { ApplicationView } from './staff/ApplicationView'
import { Applications } from './staff/Applications'
import { Bots, notWorking, runningOut } from './staff/Bots'
import { formatPhone, waState } from './staff/botStats'

const ADMIN = { kind: 'staff', id: 1, email: 'ops@example.kz', name: 'Ops', role: 'admin' }
const VIEWER = { kind: 'staff', id: 2, email: 'managers@example.kz', name: 'Менеджеры', role: 'viewer' }
const CONFIG = {
  tariffs: [
    { code: 'free', name: 'Тест', price_kzt: 0, coins: 2000, description: '' },
    { code: 'business', name: 'Бизнес', price_kzt: 119990, coins: 60000, description: '' },
  ],
  coin_presets: [], instance_domain: 'example.kz', custom_key_supported: false,
}

function bot(extra: Partial<BotRow> = {}): BotRow {
  return {
    id: 1, company: 'Клиника', slug: 'klinika', status: 'active', tariff: 'business', admin_url: 'https://klinika.example.kz',
    local_install: false, monthly_limit: 60000, coins_left: 58000, spent: 2000, period_end: '2026-12-31T10:00:00Z',
    trial_end: null, coins_30d: 2000, requests_30d: 410, last_used_at: '2026-12-03T09:00:00Z', ...extra,
  }
}

const FRESH = new Date(Date.now() - 60_000).toISOString()
const STATS = {
  collected_at: FRESH, reachable: true, wa_status: 'open' as const, wa_phone: '77012345678', wa_linked_at: '2026-12-01T09:00:00Z',
  wa_last_seen_at: FRESH, wa_error: null, conversations: 12, conversations_30d: 9, needs_operator: 1, msgs_in_30d: 140,
  msgs_bot_30d: 120, msgs_operator_30d: 6, bookings_30d: 4, bookings_confirmed_30d: 3, last_inbound_at: '2026-12-03T11:00:00Z',
  inbound_failed_24h: 0,
}

const OVERVIEW = {
  bots: [
    bot({ stats: STATS }),
    bot({ id: 2, company: 'Салон', slug: 'salon', tariff: 'free', monthly_limit: 2000, coins_left: 150, spent: 1850,
          trial_end: '2026-12-04T10:00:00Z', coins_30d: 1850.5, requests_30d: 300,
          stats: { ...STATS, wa_status: 'close', wa_phone: null, wa_error: 'evolution unreachable: ConnectError', msgs_in_30d: 0 } }),
    bot({ id: 3, company: 'Новый', slug: 'novyi', status: 'failed', tariff: 'free', monthly_limit: null, coins_left: null,
          spent: null, period_end: null, coins_30d: 0, requests_30d: 0, last_used_at: null }),
  ],
  totals: { bots: 3, active: 2, coins_30d: 3850.5, usd_30d: 3.85, wa_connected: 1, conversations_30d: 9, msgs_in_30d: 140,
            msgs_bot_30d: 120, msgs_operator_30d: 6, bookings_30d: 4, needs_operator: 1 },
  daily: Array.from({ length: 30 }, (_, i) => ({ day: `2026-11-${String(i + 1).padStart(2, '0')}`, coins: i === 29 ? 120 : i % 3 })),
  funnel: { registered: 10, verified: 8, tariff_chosen: 6, bot_created: 5, wa_connected: 2, paid: 1 },
}

function renderAt(path: string, me: object) {
  mockFetch({
    'GET /api/staff/auth/me': () => json(me),
    'GET /api/staff/bots': () => json(OVERVIEW),
    'GET /api/staff/config': () => json(CONFIG),
    'GET /api/staff/applications': () => json([]),
    'GET /api/staff/counts': () => json({}),
    'GET /api/staff/applications/2': () => json(APP),
  })
  render(
    <MemoryRouter initialEntries={[path]}>
      <Routes>
        <Route path="/staff" element={<Applications />} />
        <Route path="/staff/bots" element={<Bots />} />
        <Route path="/staff/applications/:id" element={<ApplicationView />} />
      </Routes>
    </MemoryRouter>,
  )
}

const APP = {
  id: 2, company: 'Салон', contact_name: 'А', email: 'o@example.kz', phone: '+7 701 000 00 00', slug: 'salon', status: 'active',
  coins_limit: 2000, tariff: 'free', created_at: '2026-11-20T00:00:00Z', updated_at: '2026-11-20T00:00:00Z', bot_host: 'salon.example.kz',
  admin_url: 'https://salon.example.kz', port: 8110, reject_reason: null, last_error: null, email_verified_at: null, register_ip: null,
  invoice_no: null, invoice_amount: null, invoice_issued_at: null, setup_help_requested_at: '2026-11-26T05:00:00Z',
  setup_help_contacted_at: null, payments: [], jobs: [], audit: [], keys: [], stats: null,
  llm: { coins_left: 150, monthly_limit: 2000, monthly_coins: 2000, topup_coins: 0, spent: 1850, period_start: null,
         period_end: null, status: 'active', dialogs_left: 30, trial_end: null },
}

describe('staff: bots and coin spend', () => {
  it('totals, WhatsApp state per bot, activity, spend, link to the card; filters', async () => {
    const user = userEvent.setup()
    renderAt('/staff/bots', ADMIN)
    const totals = await screen.findByTestId('bots-totals')
    expect(totals).toHaveTextContent('Подключено к WhatsApp1 из 3')
    expect(totals).toHaveTextContent('ждут оператора: 1')
    expect(totals).toHaveTextContent('бот ответил 120, оператор 6')
    expect(totals).toHaveTextContent('$3.85')
    expect(screen.getByTestId('stat-not-working')).toHaveTextContent('Не работают1')
    const rows = await screen.findAllByTestId('bot-row')
    expect(rows).toHaveLength(3)
    expect(within(rows[0]).getByRole('link', { name: 'Клиника' })).toHaveAttribute('href', '/staff/applications/1')
    expect(rows[0]).toHaveTextContent('Бизнес')
    expect(within(rows[0]).getByTestId('wa-badge')).toHaveTextContent('Подключён')
    expect(rows[0]).toHaveTextContent('+7 701 234 56 78')
    expect(rows[0]).toHaveTextContent('2 000 из 60 000')
    expect(rows[0]).toHaveTextContent('запросов 410')
    expect(rows[0]).toHaveTextContent('ждут оператора: 1')
    // the created test bot without a linked number does not say "работает"
    expect(within(rows[1]).getByTestId('wa-badge')).toHaveTextContent('Не подключён')
    expect(rows[1]).toHaveTextContent('номер не привязан')
    expect(rows[1]).toHaveTextContent('(тест)')
    expect(rows[1].textContent).not.toMatch(/Работает/)
    expect(within(rows[2]).getByTestId('wa-badge')).toHaveTextContent('Нет данных')
    expect(rows[2]).toHaveTextContent('Ошибка')
    expect(screen.queryByTestId('view-only')).toBeNull()
    await user.click(screen.getByRole('tab', { name: /Не работают/ }))
    expect(screen.getAllByTestId('bot-row').map((r) => within(r).getByRole('link').textContent)).toEqual(['Салон'])
    await user.click(screen.getByRole('tab', { name: /Скоро закончатся/ }))
    expect(screen.getAllByTestId('bot-row')).toHaveLength(1)
  })

  it('daily coins chart and the funnel', async () => {
    renderAt('/staff/bots', ADMIN)
    const chart = await screen.findByTestId('daily-coins')
    expect(chart).toHaveTextContent('Расход коинов по дням')
    expect(chart).toHaveTextContent('30.11 — 120')
    const funnel = screen.getByTestId('funnel')
    expect(funnel).toHaveTextContent('Зарегистрировались10')
    expect(funnel).toHaveTextContent('Подключили WhatsApp2 · 20%')
    expect(funnel).toHaveTextContent('Оплатили1 · 10%')
  })

  it('waState: no data, unreachable, stale, open, close; phone format', () => {
    const now = Date.now()
    expect(waState(null).label).toBe('Нет данных')
    expect(waState({ ...STATS, reachable: false }).label).toBe('Бот не отвечает')
    expect(waState({ ...STATS, collected_at: new Date(now - 30 * 60_000).toISOString() }, now).label).toBe('Данные устарели')
    expect(waState(STATS, now)).toEqual({ label: 'Подключён', tone: 'ok', connected: true })
    expect(waState({ ...STATS, wa_status: 'close' }, now).connected).toBe(false)
    expect(waState({ ...STATS, wa_status: 'degraded' }, now).connected).toBe(true)
    expect(formatPhone('77012345678')).toBe('+7 701 234 56 78')
    expect(formatPhone('491701234567')).toBe('+491701234567')
    expect(notWorking(bot({ stats: STATS }), now)).toBe(false)
    expect(notWorking(bot({ stats: null }), now)).toBe(true)
    expect(notWorking(bot({ status: 'failed', stats: null }), now)).toBe(false)
  })

  it('runningOut: under 20 % of the coins or the test ends within 2 days', () => {
    const now = new Date('2026-12-03T10:00:00Z').getTime()
    expect(runningOut(bot(), now)).toBe(false)
    expect(runningOut(bot({ coins_left: 11000 }), now)).toBe(true)
    expect(runningOut(bot({ trial_end: '2026-12-05T09:00:00Z' }), now)).toBe(true)
    expect(runningOut(bot({ monthly_limit: null, coins_left: null }), now)).toBe(false)
  })

  it('applications list links to the bots page; a viewer has no local-install link', async () => {
    renderAt('/staff', VIEWER)
    expect(await screen.findByRole('link', { name: 'Боты и статистика' })).toHaveAttribute('href', '/staff/bots')
    expect(screen.queryByRole('link', { name: 'Локальная установка' })).toBeNull()
  })

  it('viewer: the card shows the data and coins, but no action buttons', async () => {
    renderAt('/staff/applications/2', VIEWER)
    expect(await screen.findByTestId('view-only')).toBeInTheDocument()
    expect(screen.getByText(/Просит помощь с настройкой/)).toBeInTheDocument()
    expect(screen.getByText('Осталось коинов')).toBeInTheDocument()
    expect(within(screen.getByTestId('bot-activity')).getByTestId('wa-badge')).toHaveTextContent('Нет данных')
    for (const name of ['Отметить, что связались', 'Перевыпустить ключ', 'Отозвать', 'Приостановить', 'Удалить навсегда']) {
      expect(screen.queryByRole('button', { name })).toBeNull()
    }
  })

  it('admin: the same card keeps the actions', async () => {
    renderAt('/staff/applications/2', ADMIN)
    expect(await screen.findByRole('button', { name: 'Приостановить' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Перевыпустить ключ' })).toBeInTheDocument()
    expect(screen.queryByTestId('view-only')).toBeNull()
  })
})

describe('staff: WhatsApp and activity in the card', () => {
  it('shows the number, the counters and when the data came', async () => {
    mockFetch({
      'GET /api/staff/auth/me': () => json(ADMIN),
      'GET /api/staff/config': () => json(CONFIG),
      'GET /api/staff/applications/2': () => json({ ...APP, stats: STATS }),
    })
    render(
      <MemoryRouter initialEntries={['/staff/applications/2']}>
        <Routes>
          <Route path="/staff/applications/:id" element={<ApplicationView />} />
        </Routes>
      </MemoryRouter>,
    )
    const block = await screen.findByTestId('bot-activity')
    expect(within(block).getByTestId('wa-badge')).toHaveTextContent('Подключён')
    expect(block).toHaveTextContent('+7 701 234 56 78')
    expect(block).toHaveTextContent('Диалогов за 30 дней9 (всего 12)')
    expect(block).toHaveTextContent('Заявок на запись4 (подтверждено 3)')
    expect(block).toHaveTextContent('обновляются каждые 5 минут')
  })
})
