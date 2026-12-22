import { Check, CheckCheck, CircleAlert } from 'lucide-react'
import type { Message } from '../../api/types'

const LABEL = { sent: 'Отправлено', delivered: 'Доставлено', read: 'Прочитано', error: 'Не доставлено' }

/** Delivery ticks of our message, as in WhatsApp: one grey, two grey, two coloured. */
export function Ticks({ status }: { status: Message['status'] }) {
  if (!status) return null
  const label = LABEL[status]
  const Icon = status === 'error' ? CircleAlert : status === 'sent' ? Check : CheckCheck
  const color = status === 'read' ? 'text-sky-600' : status === 'error' ? 'text-danger' : 'text-ink-3'
  return (
    <span role="img" aria-label={label} title={label} className={`ml-1 inline-block align-text-bottom ${color}`}>
      <Icon className="size-3.5" aria-hidden />
    </span>
  )
}
