import { useEffect, useRef, useState } from 'react'
import { Check, TriangleAlert } from 'lucide-react'
import { api } from '../api/client'
import type { BotChangeAction, BotChangePreview, BotChangeResult } from '../api/types'
import { Button } from './ui'

/** One change in the owner's words: what it is, the new text and what it was. */
export function describeAction(a: BotChangeAction): { title: string; text: string; before: string } {
  switch (a.type) {
    case 'rule_add':
      return { title: 'Новое правило', text: a.text, before: '' }
    case 'rule_set':
      return { title: 'Правило изменится', text: a.text, before: a.before }
    case 'rule_remove':
      return { title: 'Правило уберём', text: '', before: a.before }
    case 'service_set':
      return { title: 'Прайс', text: `${a.name}: ${a.price || 'цену уточнит администратор'}`, before: a.before }
    case 'service_remove':
      return { title: 'Уберём из прайса', text: '', before: a.name }
  }
}

const jumpText = (jump: number) => (jump < 0 ? `ниже на ${-jump}%` : `выше на ${jump}%`)

/**
 * What the owner's phrase changes, the bot's answer before and after, and «Применить». Nothing is saved until then.
 * A big price change has to be confirmed first (core checks it again).
 */
export function ChangeCard({
  preview,
  labels = { before: 'Сейчас', after: 'После изменения' },
  onApplied,
  onRefine,
}: {
  preview: BotChangePreview
  labels?: { before: string; after: string }
  onApplied: (r: BotChangeResult) => void
  onRefine: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const jumps = preview.actions.filter((a) => a.jump)

  useEffect(() => {
    root.current?.scrollIntoView?.({ behavior: 'smooth', block: 'nearest' })
  }, [])

  async function apply() {
    if (jumps.length > 0 && !confirmed) {
      setError('Сначала отметьте, что цена верная')
      return
    }
    setBusy(true)
    setError(null)
    try {
      onApplied(
        await api.post<BotChangeResult>(
          '/api/bot-changes/apply',
          { actions: preview.actions, summary: preview.understood, prices_confirmed: confirmed },
          { silent: true },
        ),
      )
    } catch (e) {
      setError((e as Error).message || 'Не получилось. Попробуйте ещё раз')
      setBusy(false)
    }
  }

  if (preview.actions.length === 0) {
    return (
      <div ref={root}>
        <p className="max-w-[68ch] text-sm text-ink">{preview.clarify}</p>
        <p className="mt-1 text-[13px] text-ink-2">Ничего не изменилось. Фразу выше можно дополнить и показать ещё раз.</p>
      </div>
    )
  }

  return (
    <div ref={root} className="@container flex scroll-mb-5 flex-col gap-4">
      <div className="min-w-0">
        <h3 className="text-sm font-semibold text-ink">Бот понял так</h3>
        {preview.understood && <p className="mt-1 max-w-[68ch] text-sm text-ink-2">{preview.understood}</p>}
        <ul className="mt-3 flex flex-col gap-3">
          {preview.actions.map((a, i) => {
            const d = describeAction(a)
            return (
              <li key={i} className="text-sm break-words">
                <span className="block text-[13px] text-ink-2">{d.title}</span>
                {d.before && <del className="block text-ink-3">{d.before}</del>}
                {d.text && <span className="block text-ink">{d.text}</span>}
              </li>
            )
          })}
        </ul>
      </div>

      {preview.reply && (
        <div className="min-w-0">
          {preview.question && (
            <p className="mb-2 text-sm break-words text-ink-2">
              Клиент спрашивает: <span className="text-ink">«{preview.question}»</span>
            </p>
          )}
          <div className="grid gap-3 @lg:grid-cols-2">
            {preview.before && (
              <div className="min-w-0">
                <h4 className="text-[13px] text-ink-2">{labels.before}</h4>
                <p className="mt-1 rounded-[10px] border border-line bg-surface px-3.5 py-2 text-sm break-words whitespace-pre-wrap text-ink-2">{preview.before}</p>
              </div>
            )}
            <div className="min-w-0">
              <h4 className="text-[13px] font-medium text-ink">{labels.after}</h4>
              <p className="mt-1 rounded-[10px] bg-accent-soft px-3.5 py-2 text-sm break-words whitespace-pre-wrap text-ink">{preview.reply}</p>
              {preview.handed_over && <p className="mt-1 text-[13px] text-ink-2">и позовёт администратора</p>}
            </div>
          </div>
        </div>
      )}

      {jumps.length > 0 && (
        <div className="rounded-[10px] border border-warn/40 bg-warn-soft px-4 py-3 text-sm text-ink">
          <p className="flex items-start gap-2">
            <TriangleAlert className="mt-0.5 size-4 shrink-0 text-warn" aria-hidden />
            <span>
              {jumps.map((a) => (
                <span key={a.name} className="block break-words">
                  {a.name}: было {a.before}, станет {a.price}, {jumpText(a.jump)}.
                </span>
              ))}
            </span>
          </p>
          <label className="mt-2 flex cursor-pointer items-center gap-2">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(e) => {
                setConfirmed(e.target.checked)
                setError(null)
              }}
              className="size-4 accent-[var(--color-accent-solid)]"
            />
            Всё верно, цена такая
          </label>
        </div>
      )}

      {error && (
        <p role="alert" className="text-[13px] text-danger">
          {error}
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="primary" icon={<Check className="size-4" aria-hidden />} loading={busy} onClick={() => void apply()}>
          Применить
        </Button>
        <Button variant="ghost" disabled={busy} onClick={onRefine}>
          Не так, уточню
        </Button>
      </div>
    </div>
  )
}
