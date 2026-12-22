import { useEffect, useState } from 'react'
import { api } from '../../api/client'
import type { Presence } from '../../api/types'
import { useEvent } from '../../hooks/useEvents'
import { formatShort, formatTime } from '../../i18n/ru'

const BEAT_MS = 30_000
/** WhatsApp repeats "typing" while it lasts; without a repeat it is over even if the end got lost. */
const TYPING_MS = 25_000

/** Online / typing of the client whose chat is open. While the tab is visible, core stays subscribed to it. */
export function usePresence(conversationId: number): Presence | null {
  const [presence, setPresence] = useState<Presence | null>(null)

  useEffect(() => {
    let alive = true
    const beat = () => {
      if (document.visibilityState !== 'visible') return
      api
        .post<Presence>(`/api/conversations/${conversationId}/presence`, undefined, { silent: true })
        .then((p) => {
          if (alive) setPresence(p)
        })
        .catch(() => undefined)
    }
    setPresence(null)
    beat()
    const timer = setInterval(beat, BEAT_MS)
    document.addEventListener('visibilitychange', beat)
    return () => {
      alive = false
      clearInterval(timer)
      document.removeEventListener('visibilitychange', beat)
    }
  }, [conversationId])

  useEvent('presence', (p) => {
    if (p.conversation_id === conversationId) setPresence({ state: p.state, last_seen_at: p.last_seen_at })
  })
  useEvent('message.new', ({ message }) => {
    // the message arrived: they are not typing it any more
    if (message.conversation_id === conversationId && message.direction === 'in')
      setPresence((p) => (p && (p.state === 'typing' || p.state === 'recording') ? { ...p, state: 'online' } : p))
  })

  useEffect(() => {
    if (presence?.state !== 'typing' && presence?.state !== 'recording') return
    const t = setTimeout(() => setPresence((p) => p && { ...p, state: 'online' }), TYPING_MS)
    return () => clearTimeout(t)
  }, [presence])

  return presence
}

/** "в сети", "печатает…", "был(а) в 14:05"; null when WhatsApp tells nothing (hidden by the client). */
export function presenceText(p: Presence | null): string | null {
  if (!p) return null
  if (p.state === 'typing') return 'печатает…'
  if (p.state === 'recording') return 'записывает голосовое…'
  if (p.state === 'online') return 'в сети'
  if (!p.last_seen_at) return null
  const day = formatShort(p.last_seen_at)
  const time = formatTime(p.last_seen_at)
  return day === time ? `был(а) в сети в ${time}` : `был(а) в сети ${day} в ${time}`
}
