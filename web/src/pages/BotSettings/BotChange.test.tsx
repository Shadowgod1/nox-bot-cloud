import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { BotSettingsPage } from './BotSettings'
import { BOT } from '../../test/fixtures'
import { callsTo, jsonResponse, mockApi } from '../../test/utils'
import type { BotSettings } from '../../api/types'

const bot: BotSettings = { ...BOT, prompt: 'Чиним технику', rules: [{ id: 'r1', text: 'Пиши коротко' }] }
const blank = { id: '', text: '', name: '', price: '', before: '', jump: 0 }
const PREVIEW = {
  understood: 'Мониторы больше не берём.',
  actions: [
    { ...blank, type: 'rule_add', text: 'Мониторы не ремонтируем' },
    { ...blank, type: 'service_set', name: 'Чистка', price: 'от 7 000 ₸', before: 'от 6 000 ₸' },
  ],
  question: 'Мониторы чините?',
  before: 'Привозите монитор.',
  reply: 'Мониторы не ремонтируем.',
  handed_over: false,
  clarify: '',
  coins: 1,
}
const changed: BotSettings = { ...bot, rules: [...bot.rules, { id: 'r2', text: 'Мониторы не ремонтируем' }] }

function setup(extra: Record<string, unknown> = {}, initial = bot) {
  const fetchMock = mockApi({
    'GET /api/settings/bot': initial,
    'GET /api/templates': [],
    'GET /api/bot-changes': { undo: null },
    'POST /api/bot-changes/preview': PREVIEW,
    'POST /api/bot-changes/apply': { bot: changed, undo: { summary: 'Мониторы больше не берём.', at: '2026-12-22T10:00:00Z' } },
    'POST /api/bot-changes/undo': { bot, undo: null },
    'PUT /api/settings/bot': (init: RequestInit) => JSON.parse(String(init.body)),
    ...extra,
  })
  render(<BotSettingsPage />)
  return fetchMock
}
const body = (call: unknown[]) => JSON.parse(String((call[1] as RequestInit).body))
const rules = () => within(screen.getByRole('region', { name: 'Правила бота' }))

describe('BotChange', () => {
  afterEach(() => vi.restoreAllMocks())

  it('shows the sample answer first, saves only on apply, then undoes', async () => {
    const user = userEvent.setup()
    const f = setup()
    await user.type(await screen.findByLabelText('Что поменять'), 'мы не ремонтируем мониторы{Enter}')
    expect(await screen.findByText('«Мониторы чините?»')).toBeInTheDocument()
    expect(screen.getByText('Привозите монитор.')).toBeInTheDocument()
    expect(screen.getByText('от 6 000 ₸')).toBeInTheDocument()
    expect(screen.getByText('Чистка: от 7 000 ₸')).toBeInTheDocument()
    expect(callsTo(f, 'POST', '/api/bot-changes/apply')).toHaveLength(0)
    expect(rules().queryByText('Мониторы не ремонтируем')).not.toBeInTheDocument()

    await user.click(screen.getByRole('button', { name: 'Применить' }))
    expect(await rules().findByText('Мониторы не ремонтируем')).toBeInTheDocument()
    expect(body(callsTo(f, 'POST', '/api/bot-changes/apply')[0])).toEqual({ actions: PREVIEW.actions, summary: PREVIEW.understood, prices_confirmed: false })
    expect(screen.getByLabelText('Что поменять')).toHaveValue('')

    await user.click(screen.getByRole('button', { name: 'Отменить' }))
    await waitFor(() => expect(rules().queryByText('Мониторы не ремонтируем')).not.toBeInTheDocument())
  })

  it('asks back when the phrase is unclear and offers nothing to apply', async () => {
    const user = userEvent.setup()
    setup({ 'POST /api/bot-changes/preview': { ...PREVIEW, actions: [], clarify: 'Что именно улучшить?', reply: '' } })
    await user.type(await screen.findByLabelText('Что поменять'), 'отвечай лучше{Enter}')
    expect(await screen.findByText('Что именно улучшить?')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Применить' })).not.toBeInTheDocument()
  })

  it('a big price change is applied only after the confirmation', async () => {
    const user = userEvent.setup()
    const actions = [{ ...blank, type: 'service_set', name: 'Чистка', price: '700 ₸', before: '7 000 ₸', jump: -90 }]
    const f = setup({ 'POST /api/bot-changes/preview': { ...PREVIEW, actions } })
    await user.type(await screen.findByLabelText('Что поменять'), 'чистка 700{Enter}')
    expect(await screen.findByText(/ниже на 90%/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Применить' }))
    expect(screen.getByRole('alert')).toHaveTextContent('отметьте, что цена верная')
    expect(callsTo(f, 'POST', '/api/bot-changes/apply')).toHaveLength(0)
    await user.click(screen.getByRole('checkbox', { name: 'Всё верно, цена такая' }))
    await user.click(screen.getByRole('button', { name: 'Применить' }))
    await waitFor(() => expect(callsTo(f, 'POST', '/api/bot-changes/apply')).toHaveLength(1))
    expect(body(callsTo(f, 'POST', '/api/bot-changes/apply')[0])).toMatchObject({ prices_confirmed: true })
  })

  it('drops the shown answer when the phrase is edited and shows errors in place', async () => {
    const user = userEvent.setup()
    setup()
    const input = await screen.findByLabelText('Что поменять')
    await user.type(input, 'не чиним мониторы{Enter}')
    await screen.findByRole('button', { name: 'Применить' })
    await user.type(input, ' и телевизоры')
    expect(screen.queryByRole('button', { name: 'Применить' })).not.toBeInTheDocument()
    await user.clear(input)
    await user.click(screen.getByRole('button', { name: 'Показать, как ответит' }))
    expect(screen.getByRole('alert')).toHaveTextContent('Напишите, что поменять')
  })

  it('keeps the phrase when the model is unavailable', async () => {
    const user = userEvent.setup()
    setup({ 'POST /api/bot-changes/preview': () => jsonResponse({ error: { code: 'x', message: 'Модель недоступна' } }, 503) })
    await user.type(await screen.findByLabelText('Что поменять'), 'не чиним мониторы{Enter}')
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.getByLabelText('Что поменять')).toHaveValue('не чиним мониторы')
  })

  it('removes a rule and keeps the unsaved edits of the page; saving sends the fresh rules', async () => {
    const user = userEvent.setup()
    const f = setup({ 'POST /api/bot-changes/apply': { bot: { ...bot, rules: [] }, undo: null } })
    await user.click(await screen.findByRole('button', { name: /Для специалиста/ }))
    await user.type(screen.getByLabelText('Текст промпта'), '!')
    await user.click(screen.getByRole('button', { name: 'Убрать правило: Пиши коротко' }))
    await waitFor(() => expect(screen.queryByText('Пиши коротко')).not.toBeInTheDocument())
    expect(body(callsTo(f, 'POST', '/api/bot-changes/apply')[0]).actions).toEqual([{ type: 'rule_remove', id: 'r1' }])
    expect(screen.getByLabelText('Текст промпта')).toHaveValue('Чиним технику!')
    await user.click(screen.getByRole('button', { name: 'Сохранить' }))
    await waitFor(() => expect(callsTo(f, 'PUT', '/api/settings/bot')).toHaveLength(1))
    expect(body(callsTo(f, 'PUT', '/api/settings/bot')[0])).toMatchObject({ prompt: 'Чиним технику!', rules: [] })
  })

  it('hides the prompt of a configured bot, opens the setup of a new one', async () => {
    setup()
    expect(await screen.findByLabelText('Что поменять')).toBeInTheDocument()
    expect(screen.queryByLabelText('Текст промпта')).not.toBeInTheDocument()
  })

  it('a bot without a prompt starts with the template', async () => {
    setup({}, BOT)
    expect(await screen.findByLabelText('Текст промпта')).toBeInTheDocument()
    expect(screen.queryByLabelText('Что поменять')).not.toBeInTheDocument()
  })
})
