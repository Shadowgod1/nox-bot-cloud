import { render, screen, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { describe, expect, it } from 'vitest'
import type { BotRow } from '../api'
import { json, mockFetch } from '../test/utils'
import { ApplicationView } from './staff/ApplicationView'
import { Applications } from './staff/Applications'
import { Bots, runningOut } from './staff/Bots'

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

const OVERVIEW = {
  bots: [
    bot(),
    bot({ id: 2, company: 'Салон', slug: 'salon', tariff: 'free', monthly_limit: 2000, coins_left: 150, spent: 1850,
          trial_end: '2026-12-04T10:00:00Z', coins_30d: 1850.5, requests_30d: 300 }),
    bot({ id: 3, company: 'Новый', slug: 'novyi', status: 'failed', tariff: 'free', monthly_limit: null, coins_left: null,
          spent: null, period_end: null, coins_30d: 0, requests_30d: 0, last_used_at: null }),
  ],
  totals: { bots: 3, active: 2, coins_30d: 3850.5, usd_30d: 3.85 },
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
  setup_help_contacted_at: null, payments: [], jobs: [], audit: [], keys: [],
  llm: { coins_left: 150, monthly_limit: 2000, monthly_coins: 2000, topup_coins: 0, spent: 1850, period_start: null,
         period_end: null, status: 'active', dialogs_left: 30, trial_end: null },
}

describe('staff: bots and coin spend', () => {
  it('totals, one row per bot with spend, link to the card; "running out" filter', async () => {
    renderAt('/staff/bots', ADMIN)
    const totals = await screen.findByTestId('bots-totals')
    expect(totals).toHaveTextContent('Ботов3')
    expect(totals).toHaveTextContent('работают: 2')
    expect(totals).toHaveTextContent('$3.85')
    const rows = await screen.findAllByTestId('bot-row')
    expect(rows).toHaveLength(3)
    expect(within(rows[0]).getByRole('link', { name: 'Клиника' })).toHaveAttribute('href', '/staff/applications/1')
    expect(rows[0]).toHaveTextContent('Бизнес')
    expect(rows[0]).toHaveTextContent('2 000 из 60 000')
    expect(rows[0]).toHaveTextContent('запросов: 410')
    expect(rows[1]).toHaveTextContent('(тест)')
    expect(rows[2]).toHaveTextContent('не было')
    expect(screen.queryByTestId('view-only')).toBeNull()
    screen.getByRole('checkbox').click()
    expect(await screen.findAllByTestId('bot-row')).toHaveLength(1)
    expect(screen.getByTestId('bot-row')).toHaveTextContent('Салон')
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
    expect(await screen.findByRole('link', { name: 'Боты и расход' })).toHaveAttribute('href', '/staff/bots')
    expect(screen.queryByRole('link', { name: 'Локальная установка' })).toBeNull()
  })

  it('viewer: the card shows the data and coins, but no action buttons', async () => {
    renderAt('/staff/applications/2', VIEWER)
    expect(await screen.findByTestId('view-only')).toBeInTheDocument()
    expect(screen.getByText(/Просит помощь с настройкой/)).toBeInTheDocument()
    expect(screen.getByText('Осталось коинов')).toBeInTheDocument()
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
