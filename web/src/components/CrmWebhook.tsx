import { useEffect, useState } from 'react'
import { api } from '../api/client'
import type { WebhookDelivery, WebhookEvent, WebhookSettings, WebhookTestResult } from '../api/types'
import { useLoad } from '../hooks/useLoad'
import { SecretInput, secretPayload, secretState, type SecretState } from './SecretInput'
import { Badge, Button, ErrorState, Field, Input, Spinner, Switch } from './ui'
import { toast } from './toast'
import { formatShort, ru } from '../i18n/ru'

const EVENTS: { id: WebhookEvent; label: string; description: string }[] = [
  { id: 'booking.created', label: 'Новые заявки', description: 'Как только бот оформил заявку клиента.' },
  { id: 'booking.updated', label: 'Решения по заявкам', description: 'Администратор подтвердил или отклонил заявку.' },
  { id: 'handover.created', label: 'Передачи человеку', description: 'Бот позвал оператора: сводка обращения.' },
]

const EVENT_NAMES: Record<string, string> = {
  'booking.created': 'Новая заявка',
  'booking.updated': 'Решение по заявке',
  'handover.created': 'Передача человеку',
}

interface Form {
  url: string
  secret: SecretState
  events: WebhookEvent[]
}

function toForm(w: WebhookSettings): Form {
  return { url: w.url, secret: secretState(w.secret), events: w.events }
}

function DeliveryBadge({ d }: { d: WebhookDelivery }) {
  if (d.status === 'sent') return <Badge tone="ok" dot>доставлено</Badge>
  if (d.status === 'failed') return <Badge tone="danger" dot>не доставлено</Badge>
  return <Badge tone="warn" dot>{d.attempts ? `повтор (${d.attempts})` : 'в очереди'}</Badge>
}

/** Outgoing webhook to the owner's CRM: requests and handovers become leads there. */
export function CrmWebhook() {
  const settings = useLoad(() => api.get<WebhookSettings>('/api/settings/webhook', { silent: true }))
  const deliveries = useLoad(() => api.get<{ items: WebhookDelivery[] }>('/api/settings/webhook/deliveries', { silent: true }))
  const [form, setForm] = useState<Form | null>(null)
  const [saving, setSaving] = useState(false)
  const [testing, setTesting] = useState(false)
  const [retrying, setRetrying] = useState(false)

  useEffect(() => {
    if (settings.data) setForm(toForm(settings.data))
  }, [settings.data])

  if (settings.loading && !form) return <Spinner />
  if (settings.error && !form) return <ErrorState message={settings.error.message} onRetry={settings.reload} />
  if (!form) return null

  const url = form.url.trim()
  const urlInvalid = url !== '' && !/^https?:\/\/[^\s/?#]+/i.test(url)
  const items = deliveries.data?.items ?? []
  const failed = items.filter((d) => d.status === 'failed').length

  async function save() {
    if (!form || urlInvalid) return
    setSaving(true)
    try {
      const payload: WebhookSettings = { url, secret: secretPayload(form.secret), events: form.events }
      const saved = await api.put<WebhookSettings>('/api/settings/webhook', payload)
      setForm(toForm(saved ?? payload))
      toast.success(ru.common.saved)
    } catch {
      /* toast */
    } finally {
      setSaving(false)
    }
  }

  async function test() {
    setTesting(true)
    try {
      const r = await api.post<WebhookTestResult>('/api/settings/webhook/test')
      if (r?.ok) toast.success(`CRM ответила ${r.status}: связь работает`)
      else toast.error(`Не получилось: ${r?.error ?? 'нет ответа'}`)
    } catch {
      /* toast */
    } finally {
      setTesting(false)
    }
  }

  async function retry() {
    setRetrying(true)
    try {
      const r = await api.post<{ requeued: number }>('/api/settings/webhook/retry')
      toast.success(`Отправим ещё раз: ${r?.requeued ?? 0}`)
      deliveries.reload()
    } catch {
      /* toast */
    } finally {
      setRetrying(false)
    }
  }

  const toggle = (id: WebhookEvent, on: boolean) =>
    setForm({ ...form, events: on ? [...form.events.filter((e) => e !== id), id] : form.events.filter((e) => e !== id) })

  return (
    <div className="grid gap-5">
      <form
        className="grid gap-5"
        onSubmit={(e) => {
          e.preventDefault()
          void save()
        }}
      >
        <Field
          label="Адрес приёма в CRM"
          hint="Пусто — вебхук выключен. Нужен публичный адрес https://."
          error={urlInvalid ? 'Адрес должен начинаться с https://' : null}
        >
          <Input
            value={form.url}
            placeholder="https://crm.example.kz/api/bot-event"
            onChange={(e) => setForm({ ...form, url: e.target.value })}
            inputMode="url"
            autoComplete="off"
          />
        </Field>
        <SecretInput
          label="Секрет для подписи"
          hint="Его выдаёт CRM. Каждое событие подписывается HMAC-SHA256 в заголовке X-ILER-Signature."
          value={form.secret}
          onChange={(secret) => setForm({ ...form, secret })}
        />
        <div className="grid gap-4">
          {EVENTS.map((ev) => (
            <Switch
              key={ev.id}
              label={ev.label}
              description={ev.description}
              checked={form.events.includes(ev.id)}
              onChange={(on) => toggle(ev.id, on)}
            />
          ))}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button type="submit" variant="primary" loading={saving} disabled={urlInvalid}>
            {ru.common.save}
          </Button>
          <Button type="button" loading={testing} disabled={!settings.data?.url} onClick={() => void test()}>
            Проверить связь
          </Button>
        </div>
      </form>

      {items.length > 0 && (
        <div className="grid gap-2">
          <div className="flex items-center justify-between gap-3">
            <h3 className="text-sm font-medium text-ink">Последние отправки</h3>
            {failed > 0 && (
              <Button type="button" size="sm" loading={retrying} onClick={() => void retry()}>
                Отправить недоставленные ещё раз
              </Button>
            )}
          </div>
          <ul className="divide-y divide-line rounded-lg border border-line">
            {items.slice(0, 10).map((d) => (
              <li key={d.id} className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 px-3 py-2 text-[13px]">
                <span className="min-w-0 text-ink">
                  {EVENT_NAMES[d.event] ?? d.event}
                  <span className="text-ink-3"> · {formatShort(d.created_at)}</span>
                  {d.status !== 'sent' && d.last_error && <span className="block truncate text-ink-3">{d.last_error}</span>}
                </span>
                <DeliveryBadge d={d} />
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
