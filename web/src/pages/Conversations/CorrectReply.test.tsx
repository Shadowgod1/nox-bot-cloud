import { describe, it, expect, vi, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { Conversations } from './Conversations'
import { FakeEventSource, callsTo, jsonResponse, mockApi } from '../../test/utils'
import { __resetEventsForTests } from '../../hooks/useEvents'
import { BOT } from '../../test/fixtures'

const AT = '2026-12-22T10:00:00Z'
const conv = {
  id: 1, chat_jid: '77010000001@s.whatsapp.net', phone: '77010000001', name: 'Данияр', status: 'active', paused_until: null,
  last_message_at: AT, unread: 0, last_message: { text: 'ок', author: 'bot', direction: 'out', created_at: AT },
}
const msg = (id: number, author: string, text: string) => ({
  id, conversation_id: 1, direction: author === 'client' ? 'in' : 'out', author, text, media: null, created_at: AT, status: null, reactions: null,
})
const PREVIEW = {
  understood: 'Мониторы не берём.', question: '', before: 'Да, привозите.\n\nКогда удобно?', reply: 'Мониторы не ремонтируем.', handed_over: false, clarify: '', coins: 2,
  actions: [{ type: 'rule_add', id: '', text: 'Мониторы не ремонтируем', name: '', price: '', before: '', jump: 0 }],
}

async function open(extra: Record<string, unknown> = {}) {
  const f = mockApi({
    'GET /api/conversations': { items: [conv], next_cursor: null },
    'GET /api/conversations/1/messages': {
      items: [msg(5, 'operator', 'Я на связи'), msg(4, 'client', 'Ок'), msg(3, 'bot', 'Когда удобно?'), msg(2, 'bot', 'Да, привозите.'), msg(1, 'client', 'Почините монитор?')],
      next_cursor: null,
    },
    'POST /api/conversations/1/presence': { state: null, last_seen_at: null },
    'POST /api/bot-changes/preview': PREVIEW,
    'POST /api/bot-changes/apply': { bot: BOT, undo: { summary: 'x', at: AT } },
    'POST /api/bot-changes/undo': { bot: BOT, undo: null },
    ...extra,
  })
  render(
    <MemoryRouter initialEntries={['/conversations/1']}>
      <Routes>
        <Route path="/conversations/:id?" element={<Conversations />} />
      </Routes>
    </MemoryRouter>,
  )
  await screen.findByText('Почините монитор?')
  return f
}
const body = (call: unknown[]) => JSON.parse(String((call[1] as RequestInit).body))

describe('CorrectReply', () => {
  beforeEach(() => {
    FakeEventSource.instances = []
    __resetEventsForTests()
    vi.stubGlobal('EventSource', FakeEventSource)
  })

  it('one button per bot reply; the correction is shown, applied, undone and never sent to the client', async () => {
    const user = userEvent.setup()
    const f = await open()
    await user.click(screen.getByRole('button', { name: 'Ответить иначе' })) // getBy: exactly one
    await user.type(screen.getByLabelText('Как надо было ответить'), 'мы их не чиним{Enter}')
    expect(await screen.findByText('Так ответил бы теперь')).toBeInTheDocument()
    expect(body(callsTo(f, 'POST', '/api/bot-changes/preview')[0])).toEqual({ text: 'мы их не чиним', message_id: 3 })
    expect(callsTo(f, 'POST', '/api/bot-changes/apply')).toHaveLength(0)
    await user.click(screen.getByRole('button', { name: 'Применить' }))
    expect(await screen.findByText(/Применено/)).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Отменить' }))
    expect(await screen.findByText(/Отменено/)).toBeInTheDocument()
    expect(callsTo(f, 'POST', '/api/conversations/1/send')).toHaveLength(0)
    await user.click(screen.getByRole('button', { name: 'Закрыть' }))
    expect(screen.getByRole('button', { name: 'Ответить иначе' })).toBeInTheDocument()
  })

  it('explains why a fixed text cannot be corrected and keeps the phrase', async () => {
    const user = userEvent.setup()
    await open({ 'POST /api/bot-changes/preview': () => jsonResponse({ error: { code: 'not_correctable', message: 'Это готовый текст' } }, 409) })
    await user.click(screen.getByRole('button', { name: 'Ответить иначе' }))
    await user.type(screen.getByLabelText('Как надо было ответить'), 'не так{Enter}')
    expect(await screen.findByRole('alert')).toHaveTextContent('Это готовый текст')
    expect(screen.getByLabelText('Как надо было ответить')).toHaveValue('не так')
  })
})
