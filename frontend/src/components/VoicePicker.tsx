// The Studio's voice picker (DESIGN.md "VoicePicker", mockup "Studio – new, filled, voice picker open"):
// a button showing the chosen voice (or "Choose a voice" with the counts), opening a searchable listbox
// grouped My voices, then Stock by language. Cloned voices that are still preparing are listed but
// disabled; failed ones are left out. Every ready voice has a preview button.

import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type MouseEvent } from 'react'
import type { Voice } from '../api/types'
import { engineName } from '../api/useHealth'
import { Icon } from './Icon'
import { StatusChip } from './StatusChip'
import { PreviewButton, VoiceOrb, languageLabel, usePreview, voiceGender } from './VoiceCard'

/** "Stock · Kokoro · American English" / "Cloned · Qwen3-TTS · English" (the picker button's line). */
export function voiceSummary(voice: Voice): string {
  const kind = voice.kind === 'stock' ? 'Stock' : 'Cloned'
  return [kind, engineName(voice.engine), languageLabel(voice.language)].filter(Boolean).join(' · ')
}

function optionMeta(voice: Voice): string {
  if (voice.kind === 'stock') return [engineName(voice.engine), voiceGender(voice)].filter(Boolean).join(' · ')
  if (voice.status === 'preparing') return 'Cloned · preparing'
  return voiceSummary(voice)
}

interface Group {
  label: string
  voices: Voice[]
}

function groupVoices(voices: Voice[], query: string): Group[] {
  const q = query.trim().toLowerCase()
  const match = (v: Voice) =>
    !q || v.name.toLowerCase().includes(q) || optionMeta(v).toLowerCase().includes(q) || languageLabel(v.language).toLowerCase().includes(q)
  const groups: Group[] = []
  const mine = voices.filter((v) => v.kind === 'cloned' && !v.deleted_at && v.status !== 'failed' && match(v))
  if (mine.length) groups.push({ label: 'My voices', voices: mine })
  const byLang = new Map<string, Voice[]>()
  for (const v of voices) {
    if (v.kind !== 'stock' || !match(v)) continue
    const label = `Stock · ${languageLabel(v.language)}`
    byLang.set(label, [...(byLang.get(label) ?? []), v])
  }
  for (const [label, list] of byLang) groups.push({ label, voices: list })
  return groups
}

export interface VoicePickerProps {
  voices: Voice[] | null
  value: string | null
  onChange: (voiceId: string) => void
}

export function VoicePicker({ voices, value, onChange }: VoicePickerProps) {
  const [open, setOpen] = useState(false)
  const labelId = useId()
  const btnRef = useRef<HTMLButtonElement>(null)
  const wrapRef = useRef<HTMLDivElement>(null)
  const all = voices ?? []
  const selected = all.find((v) => v.id === value) ?? null
  const stockCount = all.filter((v) => v.kind === 'stock').length
  const mineCount = all.filter((v) => v.kind === 'cloned' && !v.deleted_at && v.status === 'ready').length

  useEffect(() => {
    if (!open) return
    const onDown = (e: globalThis.MouseEvent) => {
      if (!wrapRef.current?.contains(e.target as Node)) setOpen(false)
    }
    document.addEventListener('mousedown', onDown)
    return () => document.removeEventListener('mousedown', onDown)
  }, [open])

  const close = (focusButton: boolean) => {
    setOpen(false)
    if (focusButton) btnRef.current?.focus()
  }

  return (
    <div className="field picker" ref={wrapRef}>
      <span className="label" id={labelId}>
        Voice
      </span>
      <button
        ref={btnRef}
        type="button"
        className={selected ? 'picker-btn' : 'picker-btn picker-empty'}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-labelledby={`${labelId} ${labelId}-n ${labelId}-m`}
        onClick={() => setOpen((o) => !o)}
        disabled={voices === null}
      >
        {selected ? (
          <>
            <VoiceOrb voiceId={selected.id} />
            <span className="picker-text">
              <span className="picker-name" id={`${labelId}-n`}>
                {selected.name}
              </span>
              <span className="picker-meta" id={`${labelId}-m`}>
                {voiceSummary(selected)}
              </span>
            </span>
          </>
        ) : (
          <>
            <span className="picker-name" id={`${labelId}-n`}>
              {voices === null ? 'Loading voices…' : 'Choose a voice'}
            </span>
            {voices !== null && (
              <span className="picker-meta" id={`${labelId}-m`}>
                {stockCount} stock · {mineCount} of yours
              </span>
            )}
          </>
        )}
        <Icon name="chev" />
      </button>
      {open && (
        <PickerPopover
          voices={all}
          value={value}
          onPick={(id) => {
            onChange(id)
            close(true)
          }}
          onClose={() => close(true)}
        />
      )}
    </div>
  )
}

function PickerPopover({
  voices,
  value,
  onPick,
  onClose,
}: {
  voices: Voice[]
  value: string | null
  onPick: (id: string) => void
  onClose: () => void
}) {
  const [query, setQuery] = useState('')
  const groups = useMemo(() => groupVoices(voices, query), [voices, query])
  const selectable = useMemo(() => groups.flatMap((g) => g.voices).filter((v) => v.status === 'ready'), [groups])
  const [active, setActive] = useState<string | null>(value)
  const idBase = useId()
  const optionId = (id: string) => `${idBase}-${id.replace(/[^A-Za-z0-9_-]/g, '_')}`
  const searchRef = useRef<HTMLInputElement>(null)
  const total = voices.filter((v) => v.kind === 'stock' || (!v.deleted_at && v.status !== 'failed')).length

  useEffect(() => {
    searchRef.current?.focus()
  }, [])

  const activeId = active && selectable.some((v) => v.id === active) ? active : (selectable[0]?.id ?? null)

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    const i = selectable.findIndex((v) => v.id === activeId)
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      const next = selectable[Math.min(i + 1, selectable.length - 1)]
      if (next) setActive(next.id)
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      const prev = selectable[Math.max(i - 1, 0)]
      if (prev) setActive(prev.id)
    } else if (e.key === 'Enter') {
      e.preventDefault()
      if (activeId) onPick(activeId)
    } else if (e.key === 'Escape') {
      e.preventDefault()
      onClose()
    }
  }

  useEffect(() => {
    if (activeId) document.getElementById(optionId(activeId))?.scrollIntoView?.({ block: 'nearest' })
    // optionId is derived from idBase, which is stable.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeId])

  return (
    <div className="popover picker-pop">
      <label className="search">
        <Icon name="search" />
        <span className="sr">Search voices</span>
        <input
          ref={searchRef}
          type="search"
          placeholder={`Search ${total} voices`}
          value={query}
          role="combobox"
          aria-expanded="true"
          aria-controls={`${idBase}-list`}
          aria-activedescendant={activeId ? optionId(activeId) : undefined}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={onKeyDown}
        />
      </label>
      <ul role="listbox" aria-label="Voices" id={`${idBase}-list`}>
        {groups.length === 0 && (
          <li className="opt-group" role="presentation">
            No voices match “{query.trim()}”
          </li>
        )}
        {groups.map((g) => (
          <GroupItems
            key={g.label}
            group={g}
            value={value}
            activeId={activeId}
            optionId={optionId}
            onPick={onPick}
          />
        ))}
      </ul>
    </div>
  )
}

function GroupItems({
  group,
  value,
  activeId,
  optionId,
  onPick,
}: {
  group: Group
  value: string | null
  activeId: string | null
  optionId: (id: string) => string
  onPick: (id: string) => void
}) {
  return (
    <>
      <li className="opt-group" role="presentation">
        {group.label}
      </li>
      {group.voices.map((v) => (
        <VoiceOption
          key={v.id}
          voice={v}
          id={optionId(v.id)}
          selected={v.id === value}
          active={v.id === activeId}
          onPick={onPick}
        />
      ))}
    </>
  )
}

function VoiceOption({
  voice,
  id,
  selected,
  active,
  onPick,
}: {
  voice: Voice
  id: string
  selected: boolean
  active: boolean
  onPick: (id: string) => void
}) {
  const preview = usePreview(voice.id)
  const ready = voice.status === 'ready'
  const onClick = (e: MouseEvent<HTMLLIElement>) => {
    if ((e.target as HTMLElement).closest('button')) return // the preview button
    if (ready) onPick(voice.id)
  }
  const cls = ['opt', selected && 'opt-sel', active && !selected && 'opt-active'].filter(Boolean).join(' ')
  return (
    <li id={id} role="option" aria-selected={selected} aria-disabled={!ready || undefined} className={cls} onClick={onClick}>
      <VoiceOrb voiceId={voice.id} />
      <span className="opt-text">
        <span className="opt-name">{voice.name}</span>
        <span className="opt-meta">{optionMeta(voice)}</span>
      </span>
      {ready ? (
        <PreviewButton voice={voice} state={preview.state} onToggle={preview.toggle} small error={preview.error} />
      ) : (
        <span className="opt-status">
          <StatusChip status={voice.status} />
        </span>
      )}
    </li>
  )
}
