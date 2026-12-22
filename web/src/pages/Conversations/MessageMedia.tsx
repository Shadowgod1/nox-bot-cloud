import { useEffect, useRef, useState } from 'react'
import { Download, Play } from 'lucide-react'
import type { Message } from '../../api/types'
import { Button } from '../../components/ui'
import { formatBytes } from '../../i18n/ru'

const GONE = 'Файл не открылся: WhatsApp хранит его ограниченное время. Посмотрите в телефоне.'
const TOO_BIG = `Файл больше ${formatBytes(50 * 1024 ** 2)}. Посмотрите в телефоне.`
const NO_CODEC = 'Браузер не умеет показывать это видео. Скачайте его.'
const TYPES = ['image', 'audio', 'video', 'sticker', 'document']

/** The core marks a message with `file` when its file can still be asked for. */
export function hasFile(m: Message): boolean {
  return !!m.media && !Array.isArray(m.media) && m.media.file === true && TYPES.includes(String(m.media.type))
}

const mediaUrl = (m: Message) => `/api/conversations/${m.conversation_id}/messages/${m.id}/media`

/** Photos and stickers load when scrolled to; voice, video and documents load on click. */
export function MessageMedia({ m }: { m: Message }) {
  const media = Array.isArray(m.media) ? null : m.media
  const url = mediaUrl(m)
  switch (media?.type) {
    case 'image':
      return <Photo url={url} />
    case 'sticker':
      return <Sticker url={url} />
    case 'document':
      return <Document url={url} name={typeof media.fileName === 'string' && media.fileName ? media.fileName : 'document'} />
    case 'video':
      return <Playable url={url} kind="video" fileName={`video-${m.id}.mp4`} />
    default:
      return <Playable url={url} kind="audio" />
  }
}

function Photo({ url }: { url: string }) {
  const [failed, setFailed] = useState(false)
  if (failed) return <Note>{GONE}</Note>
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

function Sticker({ url }: { url: string }) {
  const [failed, setFailed] = useState(false)
  if (failed) return <Note>Стикер не открылся. Посмотрите в телефоне.</Note>
  return <img src={url} alt="Стикер" loading="lazy" onError={() => setFailed(true)} className="my-1 block size-32 object-contain" />
}

/** The file as an object URL, asked for by `load`; revoked when replaced or unmounted. */
function useBlob(url: string) {
  const [state, setState] = useState<'idle' | 'loading' | 'gone' | 'too_big'>('idle')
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

  async function load(): Promise<string | null> {
    setState('loading')
    try {
      const r = await fetch(url, { credentials: 'include' })
      if (!r.ok) {
        if (alive.current) setState(r.status === 413 ? 'too_big' : 'gone')
        return null
      }
      const blob = await r.blob()
      if (!alive.current) return null
      const next = URL.createObjectURL(blob)
      setSrc(next)
      setState('idle')
      return next
    } catch {
      if (alive.current) setState('gone')
      return null
    }
  }
  return { state, src, load }
}

function Playable({ url, kind, fileName }: { url: string; kind: 'audio' | 'video'; fileName?: string }) {
  const { state, src, load } = useBlob(url)
  const [broken, setBroken] = useState(false)

  if (state === 'gone' || state === 'too_big') return <Note>{state === 'gone' ? GONE : TOO_BIG}</Note>
  if (src && kind === 'audio') {
    if (broken) return <Note>{GONE}</Note>
    return <audio src={src} controls autoPlay aria-label="Голосовое сообщение" className="my-1 block w-72 max-w-full" onError={() => setBroken(true)} />
  }
  if (src) {
    return (
      <span className="my-1 block">
        {broken ? (
          <Note>{NO_CODEC}</Note>
        ) : (
          <video src={src} controls autoPlay playsInline aria-label="Видео из чата" className="block max-h-80 max-w-full rounded-lg bg-black" onError={() => setBroken(true)} />
        )}
        <a href={src} download={fileName} className="mt-1 inline-flex items-center gap-1 text-[12px] text-accent hover:underline">
          <Download className="size-3.5" aria-hidden />
          Скачать
        </a>
      </span>
    )
  }
  return (
    <span className="my-1 block">
      <Button type="button" size="sm" loading={state === 'loading'} onClick={() => void load()} icon={<Play className="size-3.5" aria-hidden />}>
        {kind === 'audio' ? 'Прослушать' : 'Смотреть видео'}
      </Button>
    </span>
  )
}

function Document({ url, name }: { url: string; name: string }) {
  const { state, load } = useBlob(url)
  if (state === 'gone' || state === 'too_big') return <Note>{state === 'gone' ? GONE : TOO_BIG}</Note>

  async function save() {
    const src = await load()
    if (!src) return
    const a = document.createElement('a')
    a.href = src
    a.download = name
    a.click()
  }
  return (
    <span className="my-1 block">
      <Button type="button" size="sm" loading={state === 'loading'} onClick={() => void save()} icon={<Download className="size-3.5" aria-hidden />} title={name}>
        <span className="max-w-56 truncate">{name}</span>
      </Button>
    </span>
  )
}

function Note({ children }: { children: string }) {
  return <span className="block text-[12px] text-ink-3">{children}</span>
}
