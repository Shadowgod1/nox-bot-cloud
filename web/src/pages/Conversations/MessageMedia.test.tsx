import { describe, it, expect, vi, afterEach } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import type { Message } from '../../api/types'
import { callsTo, mockApi } from '../../test/utils'
import { MessageMedia, hasFile } from './MessageMedia'

const msg = (media: Message['media']): Message => ({
  id: 7, conversation_id: 3, direction: 'in', author: 'client', text: '', media, created_at: '2026-12-22T05:52:00Z',
})
const URL_7 = '/api/conversations/3/messages/7/media'

afterEach(() => vi.restoreAllMocks())

describe('MessageMedia', () => {
  it('only photos and voice messages with a file are shown', () => {
    expect(hasFile(msg({ type: 'image', file: true }))).toBe(true)
    expect(hasFile(msg({ type: 'audio', file: true }))).toBe(true)
    expect(hasFile(msg({ type: 'image' }))).toBe(false)
    expect(hasFile(msg({ type: 'document', file: true }))).toBe(false)
    expect(hasFile(msg(null))).toBe(false)
  })

  it('shows the photo, and says so when WhatsApp no longer has it', () => {
    render(<MessageMedia m={msg({ type: 'image', file: true })} />)
    const img = screen.getByRole('img', { name: 'Фото из чата' })
    expect(img).toHaveAttribute('src', URL_7)
    expect(screen.getByRole('link')).toHaveAttribute('href', URL_7)
    fireEvent.error(img)
    expect(screen.getByText(/Файл не открылся/)).toBeInTheDocument()
  })

  it('loads a voice message only on click', async () => {
    URL.createObjectURL = vi.fn(() => 'blob:voice')
    URL.revokeObjectURL = vi.fn()
    const fetchMock = mockApi({ [`GET ${URL_7}`]: () => new Response('ogg', { status: 200 }) })
    const { unmount } = render(<MessageMedia m={msg({ type: 'audio', file: true })} />)
    expect(callsTo(fetchMock, 'GET', URL_7)).toHaveLength(0)
    await userEvent.click(screen.getByRole('button', { name: 'Прослушать' }))
    expect(await screen.findByLabelText('Голосовое сообщение')).toHaveAttribute('src', 'blob:voice')
    unmount()
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:voice')
  })

  it('a voice message that cannot be loaded', async () => {
    mockApi({})
    render(<MessageMedia m={msg({ type: 'audio', file: true })} />)
    await userEvent.click(screen.getByRole('button', { name: 'Прослушать' }))
    expect(await screen.findByText(/Файл не открылся/)).toBeInTheDocument()
  })
})
