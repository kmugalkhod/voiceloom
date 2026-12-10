// "Clone a voice" (DESIGN.md "CloneVoiceDialog", mockup clone frames): drop zone or file chip, a length meter
// on a 0–100 s scale, Name, an optional transcript, consent, the licence line, Cancel and Clone voice.
// The client checks size and length first (the server stays authoritative); a 422/413 from
// POST /api/voices is rendered as the red notice. Clone voice stays disabled until consent is ticked,
// the file is acceptable and there is a name.

import { useId, useRef, useState, type DragEvent, type KeyboardEvent } from 'react'
import { ApiError, createVoice } from '../api/client'
import type { Voice } from '../api/types'
import { Icon } from './Icon'
import { Modal } from './Modal'

export const SAMPLE_MIN_S = 10
export const SAMPLE_MAX_S = 90
export const SAMPLE_REC_MIN_S = 30
export const SAMPLE_REC_MAX_S = 60
export const MAX_UPLOAD_MB = 20

const ACCEPT = 'audio/*,.wav,.mp3,.m4a,.flac,.ogg,.webm'

/** Reads a file's duration in the browser. Resolves null when the browser can't decode it. */
export function measureDurationInBrowser(file: File): Promise<number | null> {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file)
    const audio = document.createElement('audio')
    const done = (value: number | null) => {
      URL.revokeObjectURL(url)
      resolve(value)
    }
    audio.preload = 'metadata'
    audio.onloadedmetadata = () => done(Number.isFinite(audio.duration) ? audio.duration : null)
    audio.onerror = () => done(null)
    audio.src = url
  })
}

export function formatLength(seconds: number): string {
  const s = Math.round(seconds)
  // The meter runs 0–100 s, so lengths on it read in seconds ("71 s"); longer ones read "2 min 4 s".
  if (s < 100) return `${s} s`
  return `${Math.floor(s / 60)} min ${s % 60} s`
}

function formatSize(bytes: number): string {
  return `${(bytes / 1e6).toFixed(1)} MB`
}

interface Rejection {
  title: string
  sub: string
}

/** Copy per upload error code (mockup components sheet and the 422 frame). */
export function rejectionCopy(code: string, durationS?: number | null, fallback?: string): Rejection {
  const len = durationS != null ? formatLength(durationS) : null
  switch (code) {
    case 'not_audio':
      return { title: 'This file isn’t audio we can read.', sub: 'Use WAV, MP3, M4A, FLAC, OGG or WebM.' }
    case 'too_short':
      return {
        title: len ? `Too short: this sample is ${len}.` : 'This sample is too short.',
        sub: 'Use 10–90 s of clear speech; 30–60 s works best.',
      }
    case 'too_long':
      return {
        title: len ? `Too long: this sample is ${len}.` : 'This sample is too long.',
        sub: 'Trim it to 90 s or less; 30–60 s works best.',
      }
    case 'silent':
      return {
        title: 'Voiceloom couldn’t use this sample: it is mostly silence.',
        sub: 'Pick a recording where you speak for at least 10 s, with little background noise.',
      }
    case 'clipped':
      return { title: 'The sample is clipped (too loud).', sub: 'Record at a lower input level and upload it again.' }
    case 'too_large':
      return {
        title: `This file is over ${MAX_UPLOAD_MB} MB.`,
        sub: 'Export a shorter clip or a compressed format such as M4A.',
      }
    default:
      return { title: fallback ?? 'Voiceloom couldn’t use this sample.', sub: 'Choose another file to try again.' }
  }
}

type LengthBand = 'none' | 'unknown' | 'bad' | 'ok' | 'good'

function lengthBand(durationS: number | null | undefined): LengthBand {
  if (durationS === undefined) return 'none'
  if (durationS === null) return 'unknown'
  if (durationS < SAMPLE_MIN_S || durationS > SAMPLE_MAX_S) return 'bad'
  if (durationS >= SAMPLE_REC_MIN_S && durationS <= SAMPLE_REC_MAX_S) return 'good'
  return 'ok'
}

function lengthMessage(band: LengthBand, durationS: number | null | undefined): string {
  const len = durationS != null ? formatLength(durationS) : ''
  switch (band) {
    case 'none':
      return 'Length is checked as soon as you pick a file.'
    case 'unknown':
      return 'This browser can’t read the length; Voiceloom checks it on upload.'
    case 'bad':
      return durationS != null && durationS < SAMPLE_MIN_S
        ? `${len} is too short. Accepted: 10–90 s.`
        : `${len} is too long. Accepted: 10–90 s.`
    case 'good':
      return `${len}, in the recommended range.`
    case 'ok':
      return `${len} works. 30–60 s gives the best likeness.`
  }
}

export interface CloneVoiceDialogProps {
  open: boolean
  onClose: () => void
  onCreated: (voice: Voice) => void
  /** Licence line for the clone and transcription engines, read from the API by the page. */
  licence?: string | null
  /** Injected in tests; defaults to reading the file with an <audio> element. */
  measureDuration?: (file: File) => Promise<number | null>
}

export function CloneVoiceDialog(props: CloneVoiceDialogProps) {
  if (!props.open) return null
  return <CloneVoiceBody {...props} />
}

interface Picked {
  file: File
  /** undefined while measuring, null when unreadable. */
  durationS?: number | null
}

function CloneVoiceBody({ onClose, onCreated, licence, measureDuration = measureDurationInBrowser }: CloneVoiceDialogProps) {
  const titleId = useId()
  const dropHintId = useId()
  const consentHintId = useId()
  const fileInputRef = useRef<HTMLInputElement>(null)
  const pickToken = useRef(0)

  const [picked, setPicked] = useState<Picked | null>(null)
  const [name, setName] = useState('')
  const [transcript, setTranscript] = useState('')
  const [consent, setConsent] = useState(false)
  const [busy, setBusy] = useState(false)
  const [serverError, setServerError] = useState<Rejection | null>(null)

  const pick = (file: File | undefined) => {
    if (!file) return
    const token = ++pickToken.current
    setServerError(null)
    setPicked({ file })
    if (!name.trim()) setName(file.name.replace(/\.[^.]+$/, ''))
    void measureDuration(file).then((durationS) => {
      if (pickToken.current === token) setPicked({ file, durationS })
    })
  }

  const openPicker = () => fileInputRef.current?.click()

  const tooLarge = picked ? picked.file.size > MAX_UPLOAD_MB * 1e6 : false
  const band = picked ? lengthBand(picked.durationS) : 'none'
  const measuring = picked !== null && picked.durationS === undefined
  const clientRejection: Rejection | null = tooLarge
    ? rejectionCopy('too_large')
    : band === 'bad' && picked?.durationS != null
      ? rejectionCopy(picked.durationS < SAMPLE_MIN_S ? 'too_short' : 'too_long', picked.durationS)
      : null
  const rejection = clientRejection
    ? { ...clientRejection, sub: 'Choose another file to try again.', lead: clientRejection.sub }
    : serverError
      ? { ...serverError, lead: null }
      : null
  const fileOk = picked !== null && !measuring && clientRejection === null
  const canSubmit = fileOk && consent && name.trim().length > 0 && !busy

  const submit = async () => {
    if (!canSubmit || !picked) return
    setBusy(true)
    setServerError(null)
    try {
      const voice = await createVoice({
        file: picked.file,
        filename: picked.file.name,
        name: name.trim(),
        consent: true,
        transcript: transcript.trim() || undefined,
      })
      onCreated(voice)
      onClose()
    } catch (err) {
      if (err instanceof ApiError) {
        const details = (err.details ?? {}) as { duration_s?: number }
        setServerError(rejectionCopy(err.code, details.duration_s ?? picked.durationS, err.message))
      } else {
        setServerError(rejectionCopy('unknown'))
      }
    } finally {
      setBusy(false)
    }
  }

  const onDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault()
    pick(e.dataTransfer.files?.[0])
  }
  const onDropKey = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault()
      openPicker()
    }
  }

  const lmClass = band === 'bad' ? 'lm lm-bad' : band === 'good' ? 'lm lm-good' : band === 'ok' ? 'lm lm-ok' : 'lm'
  const markLeft = picked?.durationS != null ? Math.min(Math.max(picked.durationS, 0), 100) : null

  return (
    <Modal role="dialog" className="dialog" labelledBy={titleId} onClose={onClose} locked={busy}>
      <div className="dialog-head">
        <h2 id={titleId}>Clone a voice</h2>
        <button type="button" className="ibtn" aria-label="Close" title="Close" onClick={onClose} disabled={busy}>
          <Icon name="close" />
        </button>
      </div>
      <div className="dialog-body">
        <input
          ref={fileInputRef}
          type="file"
          accept={ACCEPT}
          hidden
          aria-label="Audio sample"
          data-testid="sample-input"
          onChange={(e) => {
            pick(e.target.files?.[0])
            e.target.value = ''
          }}
        />
        {picked ? (
          <div className={rejection ? 'filechip filechip-bad' : 'filechip'}>
            <Icon name="file" />
            <span className="fc-name">{picked.file.name}</span>
            <span className="fc-meta">
              {formatSize(picked.file.size)}
              {picked.durationS != null && ` · ${formatLength(picked.durationS)}`}
            </span>
            <button type="button" className="btn btn-ghost btn-s" onClick={openPicker} disabled={busy}>
              <span>Replace</span>
            </button>
          </div>
        ) : (
          <div
            className="drop"
            tabIndex={0}
            role="button"
            aria-describedby={dropHintId}
            onClick={openPicker}
            onKeyDown={onDropKey}
            onDragOver={(e) => e.preventDefault()}
            onDrop={onDrop}
          >
            <Icon name="upload" className="ic ic-l" />
            <p>
              <strong>Drop an audio file</strong> or <span className="link">choose one</span>
            </p>
            <p className="drop-hint" id={dropHintId}>
              WAV, MP3, M4A, FLAC, OGG or WebM · up to {MAX_UPLOAD_MB} MB · 10–90 s
            </p>
          </div>
        )}

        <div className={lmClass}>
          <div className="lm-track" aria-hidden="true">
            <span className="lm-accept" />
            <span className="lm-rec" />
            {markLeft !== null && (
              <span className="lm-mark" style={{ left: `${markLeft}%` }}>
                <span className="lm-val">{formatLength(picked!.durationS!)}</span>
              </span>
            )}
          </div>
          <div className="lm-scale" aria-hidden="true">
            <span style={{ left: '10%' }}>10 s</span>
            <span style={{ left: '30%' }}>30</span>
            <span style={{ left: '60%' }}>60</span>
            <span style={{ left: '90%' }}>90 s</span>
          </div>
          <p className="lm-msg" aria-live="polite">
            {measuring ? 'Checking the length…' : lengthMessage(band, picked?.durationS)}
          </p>
        </div>

        {rejection && (
          <div className="notice notice-err" role="alert">
            <Icon name="alert" />
            <div>
              <p>
                <strong>{rejection.title}</strong>
                {rejection.lead && ` ${rejection.lead}`}
              </p>
              <p className="notice-sub">{rejection.sub}</p>
            </div>
          </div>
        )}

        <label className="field">
          <span className="label">Name</span>
          <input
            className="input"
            value={name}
            placeholder="e.g. My narration voice"
            maxLength={80}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        <label className="field">
          <span className="label">
            Words spoken in the sample <span className="optional">(optional)</span>
          </span>
          <textarea
            className="input"
            rows={2}
            value={transcript}
            placeholder="Type the exact words, or leave this empty and Voiceloom transcribes them on this Mac."
            onChange={(e) => setTranscript(e.target.value)}
          />
        </label>
        <label className="check">
          <input
            type="checkbox"
            checked={consent}
            aria-describedby={consent ? undefined : consentHintId}
            onChange={(e) => setConsent(e.target.checked)}
          />
          <span className="box" aria-hidden="true">
            <Icon name="check" className="ic ic-s" />
          </span>
          <span>This is my voice or I have permission to use it.</span>
        </label>
        {!consent && (
          <p className="field-hint" id={consentHintId}>
            Tick this to clone the voice.
          </p>
        )}
        {licence && <p className="licence">{licence}</p>}
      </div>
      <div className="dialog-foot">
        <button type="button" className="btn btn-ghost" onClick={onClose} disabled={busy}>
          <span>Cancel</span>
        </button>
        <button
          type="button"
          className="btn btn-primary"
          disabled={!canSubmit}
          aria-disabled={!canSubmit}
          onClick={() => void submit()}
        >
          <span>Clone voice</span>
        </button>
      </div>
    </Modal>
  )
}
