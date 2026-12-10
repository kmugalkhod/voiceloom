// The clone reference of a ready cloned voice (DESIGN.md "ReferencePanel", mockup "Voices – reference panel open",
// "Voices – choosing a start sentence"; FR-5 to FR-8).
// - Collapsed: a disclosure row "Reference" with the mono summary "15.8 s · 1:10.3–1:26.1" once it has been fetched.
// - Open: GET /api/voices/{id}/reference on first open; play/stop for the reference clip (one clip at a time across
//   the page, shared with the voice previews), the quoted ref_text and where it sits in the sample.
// - "Choose start sentence" opens a listbox of the sample's sentences (roving focus). Picking one asks inline
//   "Use this reference?"; confirming calls setReferenceStart and hands the returned (preparing) voice to the card.
// - "Prepare again" calls prepareVoice.

import { useEffect, useId, useRef, useState, type KeyboardEvent } from 'react'
import { ApiError, getReference, prepareVoice, referenceAudioUrl, setReferenceStart } from '../api/client'
import type { Reference, Voice } from '../api/types'
import { Icon } from './Icon'

/** 70.3 -> "1:10.3", 0.4 -> "0:00.4" (m:ss.s). */
export function clock(seconds: number): string {
  const tenths = Math.max(0, Math.round(seconds * 10))
  const m = Math.floor(tenths / 600)
  const s = (tenths % 600) / 10
  return `${m}:${s < 10 ? '0' : ''}${s.toFixed(1)}`
}

/** 15.8 -> "15.8 s". */
export function lengthLabel(seconds: number): string {
  return `${(Math.round(seconds * 10) / 10).toFixed(1)} s`
}

/** Shared one-clip-at-a-time rule (the same one the voice previews use). */
export interface Playback {
  claim: (stop: () => void) => void
  release: (stop: () => void) => void
}

const noPlayback: Playback = { claim: () => {}, release: () => {} }

function errorText(err: unknown): string {
  return err instanceof ApiError ? err.message : 'unknown error'
}

export interface ReferencePanelProps {
  voice: Voice
  /** The voice after a re-pick or Prepare again (status `preparing`). */
  onVoiceChange?: (voice: Voice) => void
  /** A failed re-pick or Prepare again (shown as the card's error line). */
  onError?: (message: string | null) => void
  playback?: Playback
}

export function ReferencePanel({ voice, onVoiceChange, onError, playback = noPlayback }: ReferencePanelProps) {
  const uid = useId().replace(/:/g, '')
  const bodyId = `refp-${uid}`
  const listId = `rs-${uid}`
  const headId = `rsh-${uid}`
  const askId = `rsq-${uid}`

  const [open, setOpen] = useState(false)
  const [ref, setRef] = useState<Reference | null>(null)
  const [loading, setLoading] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [picking, setPicking] = useState(false)
  const [picked, setPicked] = useState<number | null>(null)
  const [focusIndex, setFocusIndex] = useState(0)
  const [busy, setBusy] = useState(false)
  const [playing, setPlaying] = useState(false)
  const [position, setPosition] = useState(0)

  const audioRef = useRef<HTMLAudioElement | null>(null)
  const listRef = useRef<HTMLUListElement>(null)
  const chooseRef = useRef<HTMLButtonElement>(null)
  const confirmRef = useRef<HTMLButtonElement>(null)
  const abortRef = useRef<AbortController | null>(null)

  const load = () => {
    abortRef.current?.abort()
    const ctrl = new AbortController()
    abortRef.current = ctrl
    setLoading(true)
    setLoadError(null)
    getReference(voice.id, ctrl.signal)
      .then((r) => {
        if (ctrl.signal.aborted) return
        setRef(r)
        setFocusIndex(r.start_sentence ?? 0)
      })
      .catch((err: unknown) => {
        if (ctrl.signal.aborted || (err instanceof DOMException && err.name === 'AbortError')) return
        setLoadError(errorText(err))
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setLoading(false)
      })
  }

  const toggleOpen = () => {
    const next = !open
    setOpen(next)
    if (next && !ref && !loading) load()
  }

  // --- the reference clip ---
  const stopClip = () => {
    const a = audioRef.current
    if (a) {
      a.pause()
      a.ontimeupdate = null
      a.onended = null
    }
    audioRef.current = null
    playback.release(stopClip)
    setPlaying(false)
    setPosition(0)
  }
  const stopRef = useRef(stopClip)
  useEffect(() => {
    stopRef.current = stopClip
  })
  useEffect(
    () => () => {
      stopRef.current()
      abortRef.current?.abort()
    },
    [],
  )

  const playClip = () => {
    playback.claim(stopClip)
    const audio = new Audio(referenceAudioUrl(voice.id))
    audioRef.current = audio
    audio.ontimeupdate = () => setPosition(audio.currentTime || 0)
    audio.onended = () => {
      if (audioRef.current === audio) stopClip()
    }
    setPosition(0)
    setPlaying(true)
    audio.play().catch(() => {
      if (audioRef.current === audio) stopClip()
    })
  }

  // --- the sentence picker ---
  const sentences = ref?.sentences ?? null
  const startIndex = ref?.start_sentence ?? null
  const endIndex = ref?.end_sentence ?? startIndex

  const optionEl = (i: number) => listRef.current?.querySelector<HTMLElement>(`[data-index="${i}"]`) ?? null

  useEffect(() => {
    if (!picking) return
    const list = listRef.current
    const el = optionEl(focusIndex)
    if (list && el) {
      // centre the current start in the scroll box, then give it focus without another jump
      list.scrollTop = Math.max(0, el.offsetTop - list.clientHeight / 2 + el.offsetHeight / 2)
      el.focus({ preventScroll: true })
    }
    // only when the picker opens
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [picking])

  useEffect(() => {
    if (picked !== null) confirmRef.current?.focus()
  }, [picked])

  const togglePicker = () => {
    if (picking) return closePicker()
    setFocusIndex(startIndex ?? 0)
    setPicking(true)
  }

  const closePicker = () => {
    setPicking(false)
    setPicked(null)
    chooseRef.current?.focus()
  }

  const moveFocus = (i: number) => {
    if (!sentences?.length) return
    const next = Math.min(sentences.length - 1, Math.max(0, i))
    setFocusIndex(next)
    const el = optionEl(next)
    el?.focus()
    el?.scrollIntoView?.({ block: 'nearest' })
  }

  const pick = (i: number) => {
    setFocusIndex(i)
    if (i === startIndex) return // the current start: nothing to do
    setPicked(i)
  }

  const cancelPick = () => {
    const i = picked
    setPicked(null)
    if (i !== null) {
      setFocusIndex(i)
      optionEl(i)?.focus()
    }
  }

  const onListKey = (e: KeyboardEvent<HTMLUListElement>) => {
    if (!sentences?.length) return
    switch (e.key) {
      case 'ArrowDown':
        e.preventDefault()
        moveFocus(focusIndex + 1)
        break
      case 'ArrowUp':
        e.preventDefault()
        moveFocus(focusIndex - 1)
        break
      case 'Home':
        e.preventDefault()
        moveFocus(0)
        break
      case 'End':
        e.preventDefault()
        moveFocus(sentences.length - 1)
        break
      case 'Enter':
      case ' ':
        e.preventDefault()
        pick(focusIndex)
        break
      case 'Escape':
        e.preventDefault()
        if (picked !== null) cancelPick()
        else closePicker()
        break
    }
  }

  const run = async (call: () => Promise<Voice>, what: string) => {
    setBusy(true)
    onError?.(null)
    try {
      const updated = await call()
      stopClip()
      onVoiceChange?.({ ...voice, ...updated })
    } catch (err) {
      onError?.(`${what}: ${errorText(err)}`)
    } finally {
      setBusy(false)
    }
  }

  const confirmPick = () => {
    if (picked === null) return
    const i = picked
    void run(() => setReferenceStart(voice.id, i), 'Couldn’t use this reference')
  }

  const prepare = () => void run(() => prepareVoice(voice.id), 'Couldn’t prepare the voice again')

  // --- labels ---
  const summary = ref ? `${lengthLabel(ref.end_s - ref.start_s)} · ${clock(ref.start_s)}–${clock(ref.end_s)}` : null
  const range = ref ? `${lengthLabel(ref.end_s - ref.start_s)} · from ${clock(ref.start_s)} to ${clock(ref.end_s)}` : ''
  let where: string | null = null
  if (ref?.method === 'segments') where = 'Cut on speech pauses (no sentence timings were found)'
  else if (ref && sentences && startIndex !== null && endIndex !== null)
    where =
      startIndex === endIndex
        ? `sentence ${startIndex + 1} of ${sentences.length}`
        : `sentences ${startIndex + 1}–${endIndex + 1} of ${sentences.length}`
  const pickedSentence = picked !== null ? sentences?.[picked] : undefined

  return (
    <div className="refp">
      <button type="button" className="refp-toggle" aria-expanded={open} aria-controls={bodyId} onClick={toggleOpen}>
        <Icon name="file" className="ic ic-s" />
        <span>Reference</span>
        {summary && <span className="refp-sum">{summary}</span>}
        <svg className="ic ic-s chev" aria-hidden="true">
          <use href="#i-chev" />
        </svg>
      </button>
      {open && (
        <div className="refp-body" id={bodyId}>
          {loading && !ref && (
            <div className="refp-skel" aria-busy="true">
              <span className="sr">Loading the reference…</span>
              <span className="skel" style={{ width: '92%' }} />
              <span className="skel" style={{ width: '78%' }} />
              <span className="skel" style={{ width: '40%' }} />
            </div>
          )}
          {loadError && (
            <p className="refp-err" role="alert">
              <Icon name="alert" className="ic ic-s" />
              <span>Couldn’t load the reference: {loadError}</span>
              <button type="button" className="btn btn-ghost btn-s" onClick={load}>
                <span>Try again</span>
              </button>
            </p>
          )}
          {ref && (
            <>
              <div className="refp-clip">
                <button
                  type="button"
                  className={playing ? 'ibtn ibtn-on' : 'ibtn'}
                  aria-label={playing ? 'Stop the reference clip' : 'Play the reference clip'}
                  title={playing ? 'Stop the reference clip' : 'Play the reference clip'}
                  onClick={playing ? stopClip : playClip}
                >
                  <Icon name={playing ? 'pause' : 'play'} />
                </button>
                <div>
                  <blockquote className="refp-quote">“{ref.ref_text}”</blockquote>
                  <p className="refp-meta">
                    <span>{range}</span>
                    {where && (
                      <>
                        <span aria-hidden="true">·</span>
                        <span>{where}</span>
                      </>
                    )}
                    {playing && (
                      <>
                        <span className="eq" aria-hidden="true">
                          <i />
                          <i />
                          <i />
                          <i />
                        </span>
                        <span>
                          Playing · {clock(position)} / {clock(ref.end_s - ref.start_s)}
                        </span>
                      </>
                    )}
                  </p>
                </div>
              </div>
              <div className="refp-actions">
                {sentences && (
                  <button
                    ref={chooseRef}
                    type="button"
                    className="btn btn-secondary btn-s"
                    aria-expanded={picking}
                    aria-controls={listId}
                    disabled={busy}
                    onClick={togglePicker}
                  >
                    <Icon name="list" />
                    <span>Choose start sentence</span>
                  </button>
                )}
                <button type="button" className="btn btn-ghost btn-s" disabled={busy} onClick={prepare}>
                  <Icon name="regen" />
                  <span>Prepare again</span>
                </button>
              </div>
              {picking && sentences && (
                <div className="refp-pick">
                  <p className="refp-pick-head" id={headId}>
                    Pick the sentence the reference starts on. It runs over whole sentences, up to 20 s. Shaded rows
                    are in the reference now.
                  </p>
                  <ul ref={listRef} className="rs-list" id={listId} role="listbox" aria-labelledby={headId} onKeyDown={onListKey}>
                    {sentences.map((s, i) => {
                      const inRef = startIndex !== null && endIndex !== null && i >= startIndex && i <= endIndex
                      const isPicked = picked === i
                      return (
                        <li
                          key={s.index}
                          role="option"
                          data-index={i}
                          className={inRef ? 'rs rs-in' : 'rs'}
                          aria-selected={isPicked}
                          tabIndex={i === focusIndex ? 0 : -1}
                          onClick={() => pick(i)}
                          onFocus={() => setFocusIndex(i)}
                        >
                          <span className="tc">{clock(s.start_s)}</span>
                          <span className="rs-text">{s.text}</span>
                          {isPicked ? (
                            <span className="rs-tag">
                              <Icon name="check" />
                              New start
                            </span>
                          ) : (
                            i === startIndex && <span className="rs-tag">Current start</span>
                          )}
                        </li>
                      )
                    })}
                  </ul>
                  {pickedSentence && (
                    <div
                      className="refp-confirm"
                      role="group"
                      aria-labelledby={askId}
                      onKeyDown={(e) => {
                        if (e.key === 'Escape') {
                          e.preventDefault()
                          cancelPick()
                        }
                      }}
                    >
                      <p id={askId}>
                        <strong>Use this reference?</strong> The voice is prepared again (a few seconds). It will start
                        at {clock(pickedSentence.start_s)}.
                      </p>
                      <div className="row-wrap">
                        <button ref={confirmRef} type="button" className="btn btn-primary btn-s" disabled={busy} onClick={confirmPick}>
                          <span>Use this reference</span>
                        </button>
                        <button type="button" className="btn btn-ghost btn-s" disabled={busy} onClick={cancelPick}>
                          <span>Cancel</span>
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      )}
    </div>
  )
}
