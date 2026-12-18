import { describe, expect, it } from 'vitest'
import { mediaNote } from './ChatView'

describe('mediaNote', () => {
  it('shows what the bot heard in a voice message', () => {
    expect(mediaNote({ type: 'audio', seconds: 7, transcript: ' Сәлем, бағасы қанша? ' })).toEqual({
      type: 'audio', label: 'Голосовое', transcript: 'Сәлем, бағасы қанша?', note: 'расшифровка',
    })
  })

  it('says why a voice message was not transcribed', () => {
    expect(mediaNote({ type: 'audio', transcript_failed: 'too_long' })?.note).toBe('длиннее 3 минут, не расшифровано')
    expect(mediaNote({ type: 'audio' })?.note).toBe('')
  })

  it('labels photos and other attachments, ignores unknown shapes', () => {
    expect(mediaNote({ type: 'image' })?.label).toBe('Фото')
    expect(mediaNote({ type: 'document', fileName: 'a.pdf' })?.label).toBe('Документ')
    expect(mediaNote(null)).toBeNull()
    expect(mediaNote([])).toBeNull()
    expect(mediaNote({ type: 'reaction' })).toBeNull()
  })
})
