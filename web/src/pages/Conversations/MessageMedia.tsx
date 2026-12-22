import { useEffect, useRef, useState } from 'react'
import { Play } from 'lucide-react'
import type { Message } from '../../api/types'
import { Button } from '../../components/ui'

const GONE = 'Файл не открылся: WhatsApp хранит его ограниченное время. Посмотрите в телефоне.'

/** The core marks a photo or a voice message with `file` when it can still be asked for. */
export function hasFile(m: Message): boolean {
  return !!m.media && !Array.isArray(m.media) && m.media.file === true && (m.media.type === 'image' || m.media.type === 'audio')
}

const mediaUrl = (m: Message) => `/api/conversations/${m.conversation_id}/messages/${m.id}/media`

/** The photo (loads when scrolled to, opens full size) or a voice player (loads on click). */
export function MessageMedia({ m }: { m: Message }) {
  const type = Array.isArray(m.media) ? '' : m.media?.type
  return type === 'image' ? <Photo url={mediaUrl(m)} /> : <Voice url={mediaUrl(m)} />
}

function Photo({ url }: { url: string }) {
  const [failed, setFailed] = useState(false)
  if (failed) return <Gone />
  return (
    <a href={url} target="_blank" rel="noreferrer" className="my-1 block" title="Открыть в полном размере">
      <img
        src={url}
        alt="Фото из чата"
        loading="lazy"
        onError={() => setFailed(true)}
        className="h-56 max-w-full rounded-lg bg-sunken object-contain"
      />
    </a>
  )
}

function Voice({ url }: { url: string }) {
  const [state, setState] = useState<'idle' | 'loading' | 'failed'>('idle')
  const [src, setSrc] = useState<string | null>(null)
  const alive = useRef(true)

  useEffect(() => {
    alive.current = true
    return () => {
      alive.current = false
    }
  }, [])
  useEffect(() => () => {
    if (src) URL.revokeObjectURL(src)
  }, [src])

  async function load() {
    setState('loading')
    try {
      const r = await fetch(url, { credentials: 'include' })
      if (!r.ok) throw new Error(String(r.status))
      const blob = await r.blob()
      if (alive.current) setSrc(URL.createObjectURL(blob))
    } catch {
      if (alive.current) setState('failed')
    }
  }

  if (state === 'failed') return <Gone />
  if (src) return <audio src={src} controls autoPlay aria-label="Голосовое сообщение" className="my-1 block w-72 max-w-full" onError={() => setState('failed')} />
  return (
    <span className="my-1 block">
      <Button type="button" size="sm" loading={state === 'loading'} onClick={() => void load()} icon={<Play className="size-3.5" aria-hidden />}>
        Прослушать
      </Button>
    </span>
  )
}

function Gone() {
  return <span className="block text-[12px] text-ink-3">{GONE}</span>
}
