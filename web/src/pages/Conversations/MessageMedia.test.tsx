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
  it('only messages with a file are shown', () => {
    expect(hasFile(msg({ type: 'image', file: true }))).toBe(true)
    expect(hasFile(msg({ type: 'audio', file: true }))).toBe(true)
    expect(hasFile(msg({ type: 'image' }))).toBe(false)
    expect(hasFile(msg({ type: 'video', file: true }))).toBe(true)
    expect(hasFile(msg({ type: 'location', file: true }))).toBe(false)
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

  it('plays a video on click and offers to download it', async () => {
    URL.createObjectURL = vi.fn(() => 'blob:video')
    URL.revokeObjectURL = vi.fn()
    mockApi({ [`GET ${URL_7}`]: () => new Response('mp4', { status: 200 }) })
    render(<MessageMedia m={msg({ type: 'video', file: true })} />)
    await userEvent.click(screen.getByRole('button', { name: 'Смотреть видео' }))
    const video = await screen.findByLabelText('Видео из чата')
    expect(video).toHaveAttribute('src', 'blob:video')
    fireEvent.error(video)
    expect(screen.getByText(/Браузер не умеет/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Скачать' })).toHaveAttribute('href', 'blob:video')
  })

  it('says when the file is too big', async () => {
    mockApi({ [`GET ${URL_7}`]: () => new Response('{}', { status: 413 }) })
    render(<MessageMedia m={msg({ type: 'video', file: true })} />)
    await userEvent.click(screen.getByRole('button', { name: 'Смотреть видео' }))
    expect(await screen.findByText(/больше 50/)).toBeInTheDocument()
  })

  it('shows a sticker and names a document', () => {
    render(<MessageMedia m={msg({ type: 'sticker', file: true })} />)
    expect(screen.getByRole('img', { name: 'Стикер' })).toHaveAttribute('src', URL_7)
    render(<MessageMedia m={msg({ type: 'document', file: true, fileName: 'счёт.pdf' })} />)
    expect(screen.getByRole('button', { name: 'счёт.pdf' })).toBeInTheDocument()
  })

  it('a voice message that cannot be loaded', async () => {
    mockApi({})
    render(<MessageMedia m={msg({ type: 'audio', file: true })} />)
    await userEvent.click(screen.getByRole('button', { name: 'Прослушать' }))
    expect(await screen.findByText(/Файл не открылся/)).toBeInTheDocument()
  })
})
