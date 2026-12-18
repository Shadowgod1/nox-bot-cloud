import { describe, it, expect } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter } from 'react-router'
import { MAX_MESSAGE, TestChat } from './TestChat'
import { callsTo, jsonResponse, mockApi } from '../../test/utils'
import { BOT } from '../../test/fixtures'
import type { BotSettings } from '../../api/types'

const SALON: BotSettings = { ...BOT, template_id: 'beauty_salon', prompt: 'Ты — администратор салона.' }

function renderChat(reply: (body: { messages: { role: string; content: string; media?: string }[] }) => unknown, bot = SALON) {
  const fetchMock = mockApi({
    'GET /api/settings/bot': bot,
    'POST /api/test-chat': (init: RequestInit) => reply(JSON.parse(String(init.body))),
  })
  render(
    <MemoryRouter>
      <TestChat />
    </MemoryRouter>,
  )
  return fetchMock
}

describe('Тестовый чат', () => {
  it('offers salon examples, shows the reply with its coins and starts over', async () => {
    const user = userEvent.setup()
    const fetchMock = renderChat(() => ({ reply: 'Маникюр — от 6 000 ₸.', tool_calls: [], usage: { coins: 0.42, input_tokens: 3000, output_tokens: 80 } }))
    const examples = await screen.findByLabelText('Примеры вопросов')
    for (const q of ['Сколько стоит маникюр?', 'Можно к Айгерим в четверг после 6?', 'Где вы находитесь?']) {
      expect(within(examples).getByRole('button', { name: q })).toBeInTheDocument()
    }
    await user.click(within(examples).getByRole('button', { name: 'Сколько стоит маникюр?' }))
    expect(await screen.findByText('Маникюр — от 6 000 ₸.')).toBeInTheDocument()
    expect(screen.getByText('0,42 коина')).toBeInTheDocument()
    expect(screen.getByTestId('test-chat-spent')).toHaveTextContent('Потрачено в тесте: 0,42 коина')
    const body = JSON.parse(String((callsTo(fetchMock, 'POST', '/api/test-chat')[0][1] as RequestInit).body))
    expect(body).toEqual({ messages: [{ role: 'user', content: 'Сколько стоит маникюр?' }] })

    await user.click(screen.getByRole('button', { name: 'Начать заново' }))
    expect(screen.queryByText('Маникюр — от 6 000 ₸.')).not.toBeInTheDocument()
    expect(screen.getByLabelText('Примеры вопросов')).toBeInTheDocument()
  })

  it('echoes the tool calls of earlier replies so the test client card sees the booking', async () => {
    const user = userEvent.setup()
    const booking = { name: 'create_booking_request', args: { date: '2026-11-28', time: '15:00' }, result: { status: 'simulated' }, error: null }
    const limit = { name: 'remember_client_fact', args: { fact: '+7 701' }, result: 'error: не записывай телефоны', error: null }
    let n = 0
    const fetchMock = renderChat(() => (n++ === 0
      ? { reply: 'Заявка передана.', tool_calls: [booking, limit], usage: null }
      : { reply: 'Цену уточнит администратор.', tool_calls: [], usage: null }))
    const box = await screen.findByRole('textbox')
    await user.type(box, 'Запишите на маникюр{Enter}')
    await screen.findByText('Заявка передана.')
    await user.type(box, 'А сколько стоит?{Enter}')
    await screen.findByText('Цену уточнит администратор.')
    const body = JSON.parse(String((callsTo(fetchMock, 'POST', '/api/test-chat')[1][1] as RequestInit).body))
    expect(body.messages).toEqual([
      { role: 'user', content: 'Запишите на маникюр' },
      { role: 'assistant', content: 'Заявка передана.', tool_calls: [
        { name: 'create_booking_request', args: { date: '2026-11-28', time: '15:00' }, error: null },
        { name: 'remember_client_fact', args: { fact: '+7 701' }, error: 'error: не записывай телефоны' },
      ] },
      { role: 'user', content: 'А сколько стоит?' },
    ])
  })

  it('simulates a voice message and shows that WhatsApp would hand over', async () => {
    const user = userEvent.setup()
    const fetchMock = renderChat(() => ({ reply: 'Спасибо! Передам ваше голосовое администратору.', tool_calls: [], handed_over: true, usage: null }))
    await user.click(await screen.findByRole('button', { name: 'голосовое' }))
    expect(await screen.findByText('Спасибо! Передам ваше голосовое администратору.')).toBeInTheDocument()
    expect(screen.getByText('Голосовое сообщение')).toBeInTheDocument()
    expect(screen.getByText(/диалог перешёл бы к администратору/)).toBeInTheDocument()
    const body = JSON.parse(String((callsTo(fetchMock, 'POST', '/api/test-chat')[0][1] as RequestInit).body))
    expect(body.messages[0]).toEqual({ role: 'user', content: '', media: 'audio' })
  })

  it('sends a real photo with the typed caption; earlier photos go without the picture', async () => {
    const user = userEvent.setup()
    const fetchMock = renderChat(() => ({ reply: 'Красивый дизайн, сделаем!', tool_calls: [], usage: null }))
    await user.type(await screen.findByLabelText('Сообщение боту'), 'хочу такой дизайн')
    const file = new File([new Uint8Array([0xff, 0xd8, 0xff])], 'nails.jpg', { type: 'image/jpeg' })
    await user.upload(screen.getByLabelText('Фото от клиента'), file)
    await screen.findByText('Красивый дизайн, сделаем!')
    expect(screen.getByAltText('Фото клиента')).toBeInTheDocument()
    const first = JSON.parse(String((callsTo(fetchMock, 'POST', '/api/test-chat')[0][1] as RequestInit).body))
    expect(first.messages[0]).toEqual({ role: 'user', content: 'хочу такой дизайн', media: 'image', image: 'data:image/jpeg;base64,/9j/' })
    await user.type(screen.getByLabelText('Сообщение боту'), 'а сколько?{Enter}')
    await waitFor(() => expect(callsTo(fetchMock, 'POST', '/api/test-chat')).toHaveLength(2))
    const second = JSON.parse(String((callsTo(fetchMock, 'POST', '/api/test-chat')[1][1] as RequestInit).body))
    expect(second.messages[0]).toEqual({ role: 'user', content: 'хочу такой дизайн', media: 'image' })
  })

  it('a photo over 5 MB is not sent', async () => {
    const user = userEvent.setup()
    const fetchMock = renderChat(() => ({ reply: 'нет', tool_calls: [], usage: null }))
    const big = new File([new Uint8Array(5 * 1024 * 1024 + 1)], 'big.jpg', { type: 'image/jpeg' })
    await user.upload(await screen.findByLabelText('Фото от клиента'), big)
    expect(await screen.findByRole('alert')).toHaveTextContent('Фото больше 5 МБ')
    expect(callsTo(fetchMock, 'POST', '/api/test-chat')).toHaveLength(0)
  })

  it('a voice message carries what the client said', async () => {
    const user = userEvent.setup()
    const fetchMock = renderChat(() => ({ reply: 'Иә, ертең 18:00 бос.', tool_calls: [], usage: null }))
    await user.type(await screen.findByLabelText('Сообщение боту'), 'ертең кешке бола ма')
    await user.click(screen.getByRole('button', { name: 'голосовое с этим текстом' }))
    await screen.findByText('Иә, ертең 18:00 бос.')
    const body = JSON.parse(String((callsTo(fetchMock, 'POST', '/api/test-chat')[0][1] as RequestInit).body))
    expect(body.messages[0]).toEqual({ role: 'user', content: 'ертең кешке бола ма', media: 'audio' })
  })

  it('a failed message stays on screen but not in the history, so the chat keeps working', async () => {
    const user = userEvent.setup()
    let n = 0
    const fetchMock = renderChat(() => (n++ === 0
      ? jsonResponse({ error: { code: 'llm_error', message: 'Модель не ответила' } }, 503)
      : { reply: 'Мы на Ауэзова, 12.', tool_calls: [], usage: null }))
    const box = await screen.findByLabelText('Сообщение боту')
    await user.type(box, 'первый{Enter}')
    expect(await screen.findByText(/Это сообщение не попадёт в историю/)).toBeInTheDocument()
    await user.type(box, 'где вы?{Enter}')
    await screen.findByText('Мы на Ауэзова, 12.')
    const body = JSON.parse(String((callsTo(fetchMock, 'POST', '/api/test-chat')[1][1] as RequestInit).body))
    expect(body.messages).toEqual([{ role: 'user', content: 'где вы?' }])
    expect(screen.getByText('первый')).toBeInTheDocument()
  })

  it('the box is capped at 4000 characters and shows a counter near the limit', async () => {
    renderChat(() => ({ reply: 'ok', tool_calls: [], usage: null }))
    const box = await screen.findByLabelText('Сообщение боту')
    expect(box).toHaveAttribute('maxLength', String(MAX_MESSAGE))
    fireEvent.change(box, { target: { value: 'а'.repeat(3500) } })
    expect(document.getElementById('test-input-count')?.textContent?.replace(/\s/g, ' ')).toBe('3 500 / 4 000')
  })

  it('asks to set the bot up first when the prompt is empty', async () => {
    renderChat(() => ({}), { ...BOT, prompt: '' })
    expect(await screen.findByText('Сначала настройте бота')).toBeInTheDocument()
    expect(screen.queryByLabelText('Примеры вопросов')).not.toBeInTheDocument()
  })
})
