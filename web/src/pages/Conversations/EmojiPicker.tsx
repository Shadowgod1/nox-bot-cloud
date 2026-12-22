import { useEffect, useRef, useState } from 'react'
import { Smile } from 'lucide-react'
import { Button } from '../../components/ui'

export const EMOJIS = (
  '😀 😁 😂 🤣 😊 🙂 😉 😍 😘 😎 🤗 🤔 😅 😇 🙃 😋 😴 😢 😭 😔 😡 😱 🤯 🥳 ' +
  '👍 👎 👌 🙏 👏 🤝 💪 👋 ✌️ 🤞 👉 👇 ☝️ ✍️ ' +
  '❤️ 💚 💙 🧡 💔 🔥 ✨ ⭐ 🎉 🎁 🌹 ☀️ ' +
  '✅ ❌ ❗ ❓ ⚠️ ⏰ 📅 📍 📞 💬 📷 📎 💰 💳 🚗 🏠 💻 🖥️ 🖨️ 🔧 🛠️ 🔋 💾 📦'
).split(' ')

/** Emoji button of the composer (the panel opens above the nearest `relative` parent): a click inserts one and keeps the panel open for the next. */
export function EmojiPicker({ onPick }: { onPick: (emoji: string) => void }) {
  const [open, setOpen] = useState(false)
  const box = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    const outside = (e: PointerEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false)
    }
    // Typing on or sending the message ends the picking; Tab, Enter and Space work inside the panel.
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape' || (e.key !== 'Tab' && !box.current?.contains(e.target as Node))) setOpen(false)
    }
    document.addEventListener('pointerdown', outside)
    document.addEventListener('keydown', key)
    return () => {
      document.removeEventListener('pointerdown', outside)
      document.removeEventListener('keydown', key)
    }
  }, [open])

  return (
    <div ref={box}>
      <Button type="button" variant="ghost" className="px-2" aria-label="Смайлы" title="Смайлы" aria-expanded={open} onClick={() => setOpen((v) => !v)} icon={<Smile className="size-5" aria-hidden />} />
      {open && (
        <div role="group" aria-label="Выбор смайла" className="absolute bottom-full left-0 z-20 mb-2 grid max-h-64 w-[296px] grid-cols-8 gap-0.5 overflow-y-auto rounded-xl border border-line bg-surface p-2 shadow-lg">
          {EMOJIS.map((e) => (
            <button key={e} type="button" onClick={() => onPick(e)} className="grid size-8 place-items-center rounded-md text-xl hover:bg-sunken">
              {e}
            </button>
          ))}
        </div>
      )}
    </div>
  )
}
