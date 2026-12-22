import { useRef, useState } from 'react'
import { Undo2, X } from 'lucide-react'
import { api } from '../../api/client'
import type { BotChangePreview, BotChangeResult, BotRule, BotSettings, BotUndo } from '../../api/types'
import { useLoad } from '../../hooks/useLoad'
import { ChangeCard } from '../../components/ChangeCard'
import { Button, Panel, Textarea } from '../../components/ui'
import { toast } from '../../components/toast'

const TEXT_MAX = 1000
const EXAMPLES = ['Отвечай короче', 'В субботу работаем до 14:00', 'На жалобы сразу зови человека']

/**
 * The main block of the bot settings: the owner says what to change in one phrase, sees how the bot understood it and
 * what it answers now, and only then applies it. Nothing is saved before «Применить».
 */
export function BotChange({ bot, onBot }: { bot: BotSettings; onBot: (bot: BotSettings) => void }) {
  const state = useLoad(() => api.get<{ undo: BotUndo | null }>('/api/bot-changes', { silent: true }))
  const [text, setText] = useState('')
  const [preview, setPreview] = useState<BotChangePreview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const input = useRef<HTMLTextAreaElement>(null)

  async function show(phrase: string) {
    const t = phrase.trim()
    if (busy) return
    if (t.length < 3) {
      setError('Напишите, что поменять')
      input.current?.focus()
      return
    }
    setError(null)
    setPreview(null)
    setBusy('preview')
    try {
      setPreview(await api.post<BotChangePreview>('/api/bot-changes/preview', { text: t }, { silent: true }))
    } catch (e) {
      setError((e as Error).message || 'Не получилось. Попробуйте ещё раз')
    } finally {
      setBusy(null)
    }
  }

  function accept(r: BotChangeResult) {
    onBot(r.bot)
    state.setData({ undo: r.undo })
  }

  async function removeRule(rule: BotRule) {
    setBusy(rule.id)
    try {
      const action = { type: 'rule_remove', id: rule.id }
      accept(await api.post<BotChangeResult>('/api/bot-changes/apply', { actions: [action], summary: `Убрано правило: ${rule.text}` }))
      setPreview(null) // it may refer to the removed rule
    } catch {
      /* toast */
    } finally {
      setBusy(null)
    }
  }

  async function undo() {
    setBusy('undo')
    try {
      accept(await api.post<BotChangeResult>('/api/bot-changes/undo', {}))
      setPreview(null)
      toast.success('Последнее изменение отменено.')
    } catch {
      state.reload()
    } finally {
      setBusy(null)
    }
  }

  const undoInfo = state.data?.undo ?? null

  return (
    <>
      <Panel
        id="change"
        title="Что поменять в работе бота?"
        description="Напишите одной фразой, как сказали бы новому сотруднику. Сначала увидите, как бот теперь ответит, и только потом примените."
      >
        <form
          className="flex flex-col gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            void show(text)
          }}
        >
          <Textarea
            ref={input}
            rows={2}
            aria-label="Что поменять"
            aria-invalid={error ? true : undefined}
            maxLength={TEXT_MAX}
            value={text}
            placeholder="Мы не ремонтируем мониторы"
            onChange={(e) => {
              setText(e.target.value)
              setError(null)
              setPreview(null) // the shown answer belongs to the previous phrase
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                void show(text)
              }
            }}
          />
          <div className="flex flex-wrap items-center gap-2">
            <Button type="submit" variant={preview?.actions.length ? 'secondary' : 'primary'} loading={busy === 'preview'} disabled={busy !== null}>
              Показать, как ответит
            </Button>
            {!text &&
              EXAMPLES.map((x) => (
                <button
                  key={x}
                  type="button"
                  onClick={() => {
                    setText(x)
                    input.current?.focus()
                  }}
                  className="h-8 rounded-full border border-line px-3 text-[13px] text-ink-2 transition-colors duration-150 hover:border-line-strong hover:text-ink"
                >
                  {x}
                </button>
              ))}
          </div>
          {busy === 'preview' && (
            <p role="status" className="text-[13px] text-ink-2">
              Бот разбирается и пробует ответить. Обычно до 15 секунд.
            </p>
          )}
          {error && (
            <p role="alert" className="text-[13px] text-danger">
              {error}
            </p>
          )}
        </form>

        {preview && (
          <div aria-live="polite" className="mt-4 border-t border-line pt-4">
            <ChangeCard
              preview={preview}
              onApplied={(r) => {
                accept(r)
                setPreview(null)
                setText('')
                toast.success('Применено. Бот уже отвечает по-новому.')
              }}
              onRefine={() => {
                setPreview(null)
                input.current?.focus()
              }}
            />
          </div>
        )}

        {undoInfo && !preview && (
          <div className="mt-4 flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-t border-line pt-3">
            <p className="min-w-0 flex-1 basis-60 text-[13px] break-words text-ink-2">Последнее изменение: {undoInfo.summary || 'без описания'}</p>
            <Button size="sm" variant="ghost" icon={<Undo2 className="size-3.5" aria-hidden />} loading={busy === 'undo'} disabled={busy !== null} onClick={undo}>
              Отменить
            </Button>
          </div>
        )}
      </Panel>

      <Panel
        id="rules"
        title="Правила бота"
        description="То, что вы сказали боту. Правила важнее всего, что записано в нём раньше."
        bodyClassName="px-4 sm:px-5"
      >
        {bot.rules.length === 0 ? (
          <p className="py-4 text-sm text-ink-2">Пока пусто. Напишите выше, что поменять, и правило появится здесь.</p>
        ) : (
          <ul className="divide-y divide-line">
            {bot.rules.map((r) => (
              <li key={r.id} className="flex items-start justify-between gap-3 py-2.5">
                <span className="min-w-0 flex-1 pt-1 text-sm break-words text-ink">{r.text}</span>
                <Button
                  size="sm"
                  variant="ghost"
                  aria-label={`Убрать правило: ${r.text}`}
                  title="Убрать правило"
                  loading={busy === r.id}
                  disabled={busy !== null}
                  onClick={() => removeRule(r)}
                  icon={<X className="size-4" aria-hidden />}
                />
              </li>
            ))}
          </ul>
        )}
      </Panel>
    </>
  )
}
