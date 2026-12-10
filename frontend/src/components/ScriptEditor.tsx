// The Studio's document column (DESIGN.md "ScriptEditor", mockup "Studio – new" frames): an optional title,
// the ruled script textarea and its "n / 20,000" counter, which turns red over the limit.
// `generateBlock` decides whether Generate is available and which reason line shows under it.

import { useId } from 'react'
import type { Voice } from '../api/types'

/** The API's `max_script_chars` (VOICELOOM_MAX_SCRIPT_CHARS, 20,000 by default). */
export const SCRIPT_LIMIT = 20000

const NUM = new Intl.NumberFormat('en-US')

/** Characters as the API counts them (code points, so an emoji is one). */
export function scriptLength(text: string): number {
  return Array.from(text).length
}

export interface GenerateBlock {
  disabled: boolean
  reason: string
  /** The reason is an error (red), not a hint. */
  error: boolean
}

export const GENERATE_HINT = 'The script is split into sentences. Each one appears below as it finishes.'

/** Why Generate is disabled, in the order the user can fix it; or the hint when it is available. */
export function generateBlock({
  text,
  voice,
  workerOffline,
  limit = SCRIPT_LIMIT,
}: {
  text: string
  voice: Voice | null
  workerOffline: boolean
  limit?: number
}): GenerateBlock {
  const length = scriptLength(text)
  if (text.trim().length === 0) return { disabled: true, reason: 'Paste or write a script to generate.', error: false }
  if (length > limit) {
    return {
      disabled: true,
      reason: `The script is ${NUM.format(length - limit)} characters over the ${NUM.format(limit)} limit. Shorten it or split it into two narrations.`,
      error: true,
    }
  }
  if (!voice || voice.status !== 'ready') return { disabled: true, reason: 'Pick a voice.', error: false }
  if (workerOffline) {
    return { disabled: true, reason: 'The worker isn’t running. Generate is back when it is.', error: false }
  }
  return { disabled: false, reason: GENERATE_HINT, error: false }
}

export interface ScriptEditorProps {
  title: string
  text: string
  onTitleChange: (title: string) => void
  onTextChange: (text: string) => void
  limit?: number
}

export function ScriptEditor({ title, text, onTitleChange, onTextChange, limit = SCRIPT_LIMIT }: ScriptEditorProps) {
  const titleId = useId()
  const scriptId = useId()
  const counterId = useId()
  const length = scriptLength(text)
  const over = length > limit

  return (
    <div className="studio-doc">
      <label className="sr" htmlFor={titleId}>
        Title
      </label>
      <input
        id={titleId}
        className="title-input"
        placeholder="Untitled narration"
        value={title}
        maxLength={200}
        onChange={(e) => onTitleChange(e.target.value)}
      />
      <div className={over ? 'editor-wrap is-over' : 'editor-wrap'}>
        <label className="sr" htmlFor={scriptId}>
          Script
        </label>
        <textarea
          id={scriptId}
          className="script"
          placeholder="Paste your script here. Each sentence becomes its own take, so you can fix one line later without redoing the rest."
          aria-describedby={counterId}
          aria-invalid={over || undefined}
          value={text}
          onChange={(e) => onTextChange(e.target.value)}
        />
        <div className="editor-foot">
          <span className="hint">Line breaks always start a new sentence.</span>
          <span className={over ? 'counter counter-over' : 'counter'} id={counterId} aria-live="polite">
            <strong>{NUM.format(length)}</strong> / {NUM.format(limit)}
          </span>
        </div>
      </div>
    </div>
  )
}
