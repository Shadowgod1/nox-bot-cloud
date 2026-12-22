import { useEffect, useRef, useState } from 'react'
import { Undo2, X } from 'lucide-react'
import { api } from '../../api/client'
import type { BotChangePreview, BotChangeResult, BotUndo } from '../../api/types'
import { ChangeCard } from '../../components/ChangeCard'
import { Button, Textarea } from '../../components/ui'

const LABELS = { before: 'Так бот ответил', after: 'Так ответил бы теперь' }

/**
 * «Ответить иначе» under a bot reply: the owner says what was wrong, sees how the bot would have answered this client,
 * and the correction becomes a rule for everyone. Nothing goes to the client.
 */
export function CorrectReply({ messageId, onClose }: { messageId: number; onClose: () => void }) {
  const [text, setText] = useState('')
  const [preview, setPreview] = useState<BotChangePreview | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [done, setDone] = useState<{ undo: BotUndo | null; undone: boolean } | null>(null)
  const input = useRef<HTMLTextAreaElement>(null)

  useEffect(() => input.current?.focus(), [])

  async function show() {
    const t = text.trim()
    if (busy) return
    if (t.length < 3) {
      setError('Напишите, что не так или как надо было ответить')
      input.current?.focus()
      return
    }
    setError(null)
    setPreview(null)
    setBusy(true)
    try {
      setPreview(await api.post<BotChangePreview>('/api/bot-changes/preview', { text: t, message_id: messageId }, { silent: true }))
    } catch (e) {
      setError((e as Error).message || 'Не получилось. Попробуйте ещё раз')
    } finally {
      setBusy(false)
    }
  }

  async function undo() {
    setBusy(true)
    setError(null)
    try {
      await api.post<BotChangeResult>('/api/bot-changes/undo', {}, { silent: true })
      setDone({ undo: null, undone: true })
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section
      aria-label="Ответить иначе"
      onKeyDown={(e) => e.key === 'Escape' && onClose()}
      className="my-2 w-full max-w-[680px] self-end rounded-[var(--radius-panel)] border border-line-strong bg-surface p-4"
    >
      {done ? (
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p role="status" className="min-w-0 flex-1 basis-60 text-sm text-ink">
            {done.undone ? 'Отменено, бот отвечает как раньше.' : 'Применено. Дальше бот будет отвечать так всем клиентам.'}
          </p>
          <div className="flex gap-2">
            {done.undo && (
              <Button size="sm" variant="ghost" loading={busy} onClick={() => void undo()} icon={<Undo2 className="size-3.5" aria-hidden />}>
                Отменить
              </Button>
            )}
            <Button size="sm" onClick={onClose}>
              Закрыть
            </Button>
          </div>
          {error && (
            <p role="alert" className="basis-full text-[13px] text-danger">
              {error}
            </p>
          )}
        </div>
      ) : (
        <>
          <div className="mb-2 flex items-start justify-between gap-3">
            <div>
              <h3 className="text-sm font-semibold text-ink">Как надо было ответить?</h3>
              <p className="mt-0.5 text-[13px] text-ink-2">Клиенту это не отправится. Бот запомнит и дальше будет отвечать так всем.</p>
            </div>
            <Button size="sm" variant="ghost" aria-label="Закрыть" onClick={onClose} icon={<X className="size-4" aria-hidden />} />
          </div>
          <form
            className="flex flex-col gap-3"
            onSubmit={(e) => {
              e.preventDefault()
              void show()
            }}
          >
            <Textarea
              ref={input}
              rows={2}
              aria-label="Как надо было ответить"
              aria-invalid={error ? true : undefined}
              maxLength={1000}
              value={text}
              placeholder="Не обещай скидку. Или напишите готовый ответ"
              onChange={(e) => {
                setText(e.target.value)
                setError(null)
                setPreview(null)
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault()
                  void show()
                }
              }}
            />
            <div className="flex flex-wrap items-center gap-3">
              <Button type="submit" variant={preview?.actions.length ? 'secondary' : 'primary'} loading={busy}>
                Показать, как ответит
              </Button>
              {busy && (
                <span role="status" className="text-[13px] text-ink-2">
                  Бот разбирается. Обычно до 15 секунд.
                </span>
              )}
            </div>
            {error && (
              <p role="alert" className="text-[13px] text-danger">
                {error}
              </p>
            )}
          </form>
          {preview && (
            <div className="mt-4 border-t border-line pt-4">
              <ChangeCard
                preview={preview}
                labels={LABELS}
                onApplied={(r) => setDone({ undo: r.undo, undone: false })}
                onRefine={() => {
                  setPreview(null)
                  input.current?.focus()
                }}
              />
            </div>
          )}
        </>
      )}
    </section>
  )
}
