import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { callsTo, mockApi } from '../test/utils'
import type { WebhookSettings } from '../api/types'
import { CrmWebhook } from './CrmWebhook'

afterEach(() => vi.restoreAllMocks())

describe('CRM webhook', () => {
  it('saves the address, a new secret and the chosen events, then checks the link', async () => {
    const user = userEvent.setup()
    const fetchMock = mockApi({
      'GET /api/settings/webhook': { url: '', secret: null, events: ['booking.created', 'booking.updated', 'handover.created'] },
      'GET /api/settings/webhook/deliveries': {
        items: [{ id: 1, event: 'booking.created', status: 'failed', attempts: 1, last_status: 422, last_error: 'HTTP 422: no phone',
                  created_at: '2026-12-18T08:00:00Z', sent_at: null, next_at: '2026-12-18T08:00:00Z' }],
      },
      'PUT /api/settings/webhook': (init: RequestInit) => ({ ...JSON.parse(String(init.body)), secret: '••••' }),
      'POST /api/settings/webhook/test': { ok: true, status: 200, error: null },
      'POST /api/settings/webhook/retry': { requeued: 1 },
    })
    render(<CrmWebhook />)
    await user.type(await screen.findByLabelText('Адрес приёма в CRM'), 'https://crm.example.kz/api/bot-event')
    await user.type(screen.getByLabelText('Секрет для подписи'), 'crm-secret-value')
    await user.click(screen.getByRole('switch', { name: 'Передачи человеку' }))
    await user.click(screen.getByRole('button', { name: 'Сохранить' }))
    await waitFor(() => expect(callsTo(fetchMock, 'PUT', '/api/settings/webhook')).toHaveLength(1))
    const put = JSON.parse(String((callsTo(fetchMock, 'PUT', '/api/settings/webhook')[0][1] as RequestInit).body)) as WebhookSettings
    expect(put).toEqual({ url: 'https://crm.example.kz/api/bot-event', secret: 'crm-secret-value', events: ['booking.created', 'booking.updated'] })

    expect(screen.getByText('не доставлено')).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: 'Отправить недоставленные ещё раз' }))
    await waitFor(() => expect(callsTo(fetchMock, 'POST', '/api/settings/webhook/retry')).toHaveLength(1))
  })

  it('refuses an address that is not http(s)', async () => {
    const user = userEvent.setup()
    mockApi({
      'GET /api/settings/webhook': { url: '', secret: null, events: [] },
      'GET /api/settings/webhook/deliveries': { items: [] },
    })
    render(<CrmWebhook />)
    await user.type(await screen.findByLabelText('Адрес приёма в CRM'), 'crm.example.kz')
    expect(screen.getByText('Адрес должен начинаться с https://')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Сохранить' })).toBeDisabled()
  })
})
