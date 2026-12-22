import { describe, it, expect, vi, beforeEach } from 'vitest'
import { act, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router'
import { Conversations } from './Conversations'
import { presenceText } from './usePresence'
import { FakeEventSource, callsTo, mockApi } from '../../test/utils'
import { __resetEventsForTests } from '../../hooks/useEvents'

const AT = '2026-12-22T10:00:00Z'
const conv = {
  id: 1, chat_jid: '77010000001@s.whatsapp.net', phone: '77010000001', name: 'Данияр', status: 'paused', paused_until: null,
  last_message_at: AT, unread: 0, last_message: { text: 'Добрый день', author: 'operator', direction: 'out', created_at: AT },
}
const out = { id: 5, conversation_id: 1, direction: 'out', author: 'operator', text: 'Добрый день', media: null, created_at: AT, status: 'sent', reactions: null }

const emit = (type: string, data: unknown) => act(() => FakeEventSource.instances[0].emit(type, data))

async function open() {
  const fetchMock = mockApi({
    'GET /api/conversations': { items: [conv], next_cursor: null },
    'GET /api/conversations/1/messages': { items: [out], next_cursor: null },
    'POST /api/conversations/1/presence': { state: null, last_seen_at: null },
  })
  render(
    <MemoryRouter initialEntries={['/conversations/1']}>
      <Routes>
        <Route path="/conversations/:id?" element={<Conversations />} />
      </Routes>
    </MemoryRouter>,
  )
  const log = await screen.findByRole('log')
  await within(log).findByText('Добрый день')
  return { log, fetchMock }
}

describe('messenger features', () => {
  beforeEach(() => {
    FakeEventSource.instances = []
    __resetEventsForTests()
    vi.stubGlobal('EventSource', FakeEventSource)
  })

  it('ticks and reactions change live', async () => {
    const { log } = await open()
    expect(within(log).getByRole('img', { name: 'Отправлено' })).toBeInTheDocument()
    emit('message.updated', { conversation_id: 1, message: { ...out, status: 'read', reactions: { client: '👍' } } })
    expect(within(log).getByRole('img', { name: 'Прочитано' })).toBeInTheDocument()
    expect(within(log).getByLabelText('Реакция: 👍')).toBeInTheDocument()
    emit('message.updated', { conversation_id: 1, message: { ...out, id: 1, text: 'старое' } })
    expect(within(log).queryByText('старое')).not.toBeInTheDocument()
  })

  it('typing shows in the header and the list until the message comes', async () => {
    const { fetchMock } = await open()
    expect(callsTo(fetchMock, 'POST', '/api/conversations/1/presence')).toHaveLength(1)
    emit('presence', { conversation_id: 1, state: 'typing', last_seen_at: null })
    expect(screen.getAllByText('печатает…')).toHaveLength(2)
    emit('presence', { conversation_id: 1, state: 'recording', last_seen_at: null })
    expect(screen.getAllByText('записывает голосовое…')).toHaveLength(2)
    emit('message.new', { conversation_id: 1, message: { ...out, id: 6, direction: 'in', author: 'client', text: 'Ок', status: null } })
    expect(screen.queryByText('записывает голосовое…')).not.toBeInTheDocument()
    expect(screen.getByText('в сети')).toBeInTheDocument()
  })

  it('inserts an emoji at the cursor', async () => {
    await open()
    const box = screen.getByLabelText('Ответ клиенту') as HTMLTextAreaElement
    await userEvent.type(box, 'Привет!')
    box.setSelectionRange(6, 6)
    await userEvent.click(screen.getByRole('button', { name: 'Смайлы' }))
    await userEvent.click(screen.getByRole('button', { name: '👍' }))
    expect(box.value).toBe('Привет👍!')
  })
})

it('presence text', () => {
  expect(presenceText(null)).toBeNull()
  expect(presenceText({ state: 'offline', last_seen_at: null })).toBeNull()
  expect(presenceText({ state: 'online', last_seen_at: null })).toBe('в сети')
  expect(presenceText({ state: 'offline', last_seen_at: new Date().toISOString() })).toMatch(/^был\(а\) в сети в \d\d:\d\d$/)
  expect(presenceText({ state: 'offline', last_seen_at: '2026-01-02T10:00:00Z' })).toMatch(/^был\(а\) в сети .+ в \d\d:\d\d$/)
})
