// Studio (DESIGN.md "Studio", mockup "Studio – …" frames).
// - /studio: the new-narration layout. The doc column (ScriptEditor) beside the side column (VoicePicker,
//   Settings with speed and the sentence pause, Generate and its reason line). Generate posts /api/generations
//   and routes to /studio/:id. `pause_ms` is sent only once the slider was moved (FR-15, FR-20).
// - /studio/:id: the narration. Header (title, status chip, voice, settings, "n / N sentences" + cells,
//   New script, Cancel, Export), the cancelled / export-refused notices, the SegmentList fed live by
//   useGenerationEvents, and the NarrationPlayer once every sentence is done. Loading shows skeleton rows,
//   an unknown id the not-found empty state.
// The worker banner is the shell's (App.tsx); here an offline worker only disables Generate.

import { useEffect, useRef, useState } from 'react'
import { useLocation, useNavigate, useParams } from 'react-router-dom'
import { ApiError, cancelGeneration, createGeneration, getGeneration, listVoices } from '../api/client'
import type { Generation, GenerationStatus, Segment, Voice } from '../api/types'
import { TERMINAL_GENERATION_STATUSES } from '../api/types'
import { useGenerationEvents } from '../api/useGenerationEvents'
import { engineName, useHealth } from '../api/useHealth'
import { EmptyState } from '../components/EmptyState'
import { ExportMenu, ExportNotReadyNotice, type NotReadyItem } from '../components/ExportMenu'
import { Icon } from '../components/Icon'
import { NarrationPlayer, type NarrationPlayerHandle } from '../components/NarrationPlayer'
import { ScriptEditor, generateBlock } from '../components/ScriptEditor'
import { SegmentList } from '../components/SegmentList'
import { StatusChip } from '../components/StatusChip'
import { VoicePicker } from '../components/VoicePicker'

export const DEFAULT_SPEED = 1
/** The "Sentence pause" a new narration starts with (FR-15's sentence pause). */
export const DEFAULT_PAUSE_MS = 350
/** The uniform pause of narrations made before script pacing that stored no pause_ms. */
export const LEGACY_PAUSE_MS = 300

const NUM = new Intl.NumberFormat('en-US')

/** 1 -> "1.0×", 1.05 -> "1.05×" */
export function formatSpeed(speed: number): string {
  const fixed = speed.toFixed(2)
  return `${fixed.endsWith('0') ? fixed.slice(0, -1) : fixed}×`
}

export function formatPause(ms: number): string {
  return `${NUM.format(ms)} ms`
}

function useVoices(): Voice[] | null {
  const [voices, setVoices] = useState<Voice[] | null>(null)
  useEffect(() => {
    const ctrl = new AbortController()
    listVoices(ctrl.signal)
      .then((list) => setVoices(Array.isArray(list) ? list : []))
      .catch(() => {
        if (!ctrl.signal.aborted) setVoices([])
      })
    return () => ctrl.abort()
  }, [])
  return voices
}

export function StudioPage() {
  const { id } = useParams()
  return id ? <NarrationView key={id} id={id} /> : <NewNarration />
}

// --- /studio ---

function NewNarration() {
  const navigate = useNavigate()
  const voices = useVoices()
  const { health, unreachable, checked } = useHealth()
  const workerOffline = checked && (unreachable || !health || !health.worker.alive)

  const [title, setTitle] = useState('')
  const [text, setText] = useState('')
  const [voiceId, setVoiceId] = useState<string | null>(null)
  const [speed, setSpeed] = useState(DEFAULT_SPEED)
  const [pauseMs, setPauseMs] = useState(DEFAULT_PAUSE_MS)
  const [pauseMoved, setPauseMoved] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const voice = voices?.find((v) => v.id === voiceId) ?? null
  const block = generateBlock({ text, voice, workerOffline })
  const disabled = block.disabled || busy
  const reasonId = 'gen-why'

  const generate = async () => {
    if (disabled || !voice) return
    setBusy(true)
    setError(null)
    try {
      const gen = await createGeneration({
        title: title.trim() || undefined,
        text,
        voice_id: voice.id,
        // Untouched, the server's pause settings apply (sentence 350, question 450, …).
        settings: pauseMoved ? { speed, pause_ms: pauseMs } : { speed },
      })
      navigate(`/studio/${gen.id}`, { state: { generation: gen } })
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Couldn’t start the narration.')
      setBusy(false)
    }
  }

  return (
    <div className="studio-new">
      <h1 className="sr">New narration</h1>
      <ScriptEditor title={title} text={text} onTitleChange={setTitle} onTextChange={setText} />
      <div className="studio-side">
        <VoicePicker voices={voices} value={voiceId} onChange={setVoiceId} />
        <details className="settings">
          <summary>
            <Icon name="sliders" />
            <span>Settings</span>
            <span className="summary-val">
              Speed {formatSpeed(speed)} · Sentence pause {formatPause(pauseMs)}
            </span>
            <Icon name="chev" className="ic chev" />
          </summary>
          <div className="settings-body">
            <label className="range">
              <span className="range-top">
                <span>Speed</span>
                <output>{formatSpeed(speed)}</output>
              </span>
              <input
                type="range"
                min="0.7"
                max="1.3"
                step="0.05"
                value={speed}
                aria-valuetext={`${formatSpeed(speed).slice(0, -1)} times`}
                onChange={(e) => setSpeed(Number(e.target.value))}
              />
              <span className="range-ends">
                <span>0.7×</span>
                <span>1.3×</span>
              </span>
            </label>
            <label className="range">
              <span className="range-top">
                <span>Sentence pause</span>
                <output>{formatPause(pauseMs)}</output>
              </span>
              <input
                type="range"
                min="0"
                max="2000"
                step="50"
                value={pauseMs}
                aria-valuetext={`${pauseMs} milliseconds`}
                onChange={(e) => {
                  setPauseMs(Number(e.target.value))
                  setPauseMoved(true)
                }}
              />
              <span className="range-ends">
                <span>0 ms</span>
                <span>2,000 ms</span>
              </span>
            </label>
          </div>
        </details>
        <div className="gen-block">
          <button
            type="button"
            className="btn btn-primary btn-l"
            disabled={disabled}
            aria-disabled={disabled || undefined}
            aria-describedby={reasonId}
            onClick={() => void generate()}
          >
            <span>{busy ? 'Starting…' : 'Generate'}</span>
          </button>
          {error ? (
            <p className="gen-reason gen-err" id={reasonId} role="alert">
              {error}
            </p>
          ) : (
            <p className={block.error ? 'gen-reason gen-err' : 'gen-reason'} id={reasonId}>
              {block.reason}
            </p>
          )}
        </div>
      </div>
    </div>
  )
}

// --- /studio/:id ---

type Load = { state: 'loading' } | { state: 'ready'; generation: Generation } | { state: 'missing' } | { state: 'error'; message: string }

function NarrationView({ id }: { id: string }) {
  const location = useLocation()
  const navigate = useNavigate()
  const fromCreate = (location.state as { generation?: Generation } | null)?.generation
  const [load, setLoad] = useState<Load>(
    fromCreate && fromCreate.id === id ? { state: 'ready', generation: fromCreate } : { state: 'loading' },
  )
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const ctrl = new AbortController()
    getGeneration(id, ctrl.signal)
      .then((generation) => setLoad({ state: 'ready', generation }))
      .catch((err: unknown) => {
        if (ctrl.signal.aborted) return
        // A malformed id (422) can never load either, so it gets the same not-found state as an unknown one.
        if (err instanceof ApiError && (err.status === 404 || err.status === 422)) setLoad({ state: 'missing' })
        else setLoad((prev) => (prev.state === 'ready' ? prev : { state: 'error', message: err instanceof ApiError ? err.message : 'Unknown error.' }))
      })
    return () => ctrl.abort()
  }, [id, attempt])

  if (load.state === 'missing') {
    return (
      <EmptyState
        icon="file"
        title="This narration doesn’t exist"
        action={
          <button type="button" className="btn btn-primary" onClick={() => navigate('/studio')}>
            <span>Back to Studio</span>
          </button>
        }
      >
        It may have been deleted from History, or the link is from another Mac.
      </EmptyState>
    )
  }
  if (load.state === 'error') {
    return (
      <div className="notice notice-err" role="alert">
        <Icon name="alert" />
        <div>
          <p>
            <strong>Couldn’t load this narration.</strong> {load.message}
          </p>
          <p className="notice-sub">
            <button type="button" className="btn btn-secondary btn-s" onClick={() => setAttempt((n) => n + 1)}>
              <span>Try again</span>
            </button>
          </p>
        </div>
      </div>
    )
  }
  if (load.state === 'loading') return <NarrationLoading />
  return <Narration generation={load.generation} />
}

function NarrationLoading() {
  const widths = ['78%', '64%', '88%', '52%', '70%', '81%']
  return (
    <>
      <div className="gen-head" aria-busy="true">
        <div className="gen-title">
          <span className="skel skel-h" />
          <span className="skel" style={{ width: 260 }} />
        </div>
        <div className="gen-tools">
          <span className="skel" style={{ width: 220, height: 28 }} />
        </div>
      </div>
      <p className="sr" role="status">
        Loading narration…
      </p>
      <ol className="segs" aria-hidden="true">
        {widths.map((w, i) => (
          <li key={i} className="seg seg-skel">
            <span className="skel" style={{ width: 22 }} />
            <span className="skel" style={{ width: 96 }} />
            <span className="skel" style={{ width: w }} />
            <span className="skel" style={{ width: 72 }} />
            <span />
          </li>
        ))}
      </ol>
    </>
  )
}

const isTerminal = (s: GenerationStatus) => TERMINAL_GENERATION_STATUSES.includes(s)

function Narration({ generation }: { generation: Generation }) {
  const navigate = useNavigate()
  const voices = useVoices()
  const events = useGenerationEvents(generation.id, generation)
  const playerRef = useRef<NarrationPlayerHandle>(null)
  const [playingId, setPlayingId] = useState<string | null>(null)
  const [cancelledLocally, setCancelledLocally] = useState(false)
  const [cancelling, setCancelling] = useState(false)
  const [actionError, setActionError] = useState<string | null>(null)
  const [notReady, setNotReady] = useState<NotReadyItem[] | null>(null)

  const segments: Segment[] = events.segments
  const streamed = events.summary?.status ?? generation.status
  // The local flag only bridges the gap until the stream reports the cancel; after that the stream is the
  // truth again, so an edit or regenerate that resumes the run shows it running (and cancellable) again.
  if (cancelledLocally && events.summary?.status === 'cancelled') setCancelledLocally(false)
  const status: GenerationStatus = cancelledLocally && !isTerminal(streamed) ? 'cancelled' : streamed
  const total = segments.length
  const done = segments.filter((s) => s.status === 'done').length
  const scriptPaced = generation.settings?.pacing === 'script' || segments.some((s) => s.brk != null)
  const pauseMs = generation.settings?.pause_ms ?? (scriptPaced ? DEFAULT_PAUSE_MS : LEGACY_PAUSE_MS)
  const unitPlural = scriptPaced ? 'parts' : 'sentences'
  const speed = generation.settings?.speed ?? 1
  const voice = voices?.find((v) => v.id === generation.voice_id)
  const voiceName = voice?.name ?? generation.voice_name ?? null
  const voiceEngine = engineName(voice?.engine)
  const title = generation.title?.trim() || 'Untitled narration'
  const running = status === 'queued' || status === 'generating'

  const cancel = async () => {
    setCancelling(true)
    setActionError(null)
    try {
      await cancelGeneration(generation.id)
      setCancelledLocally(true)
    } catch (err) {
      setActionError(`Couldn’t cancel: ${err instanceof ApiError ? err.message : 'unknown error'}`)
    } finally {
      setCancelling(false)
    }
  }

  // After an edit, regenerate, insert or delete, reopen the stream if it had closed.
  const refresh = () => {
    setNotReady(null)
    setCancelledLocally(false) // editing a cancelled narration resumes it
    events.resume()
  }

  return (
    <>
      <div className="gen-head">
        <div className="gen-title">
          <h1>{title}</h1>
          <p className="gen-meta">
            <StatusChip status={status} />
            {voiceName && <span>{[voiceName, voiceEngine].filter(Boolean).join(' · ')}</span>}
            <span>Speed {formatSpeed(speed)}</span>
            <span>
              {scriptPaced ? 'Sentence pause' : 'Pause'} {formatPause(pauseMs)}
            </span>
          </p>
        </div>
        <div className="gen-tools">
          <div className="gen-progress">
            <p className="gen-count" aria-live="polite">
              <strong>{done}</strong> / {total} {unitPlural}
            </p>
            <div
              className="pbar"
              role="progressbar"
              aria-label={scriptPaced ? 'Parts done' : 'Sentences done'}
              aria-valuemin={0}
              aria-valuemax={total}
              aria-valuenow={done}
            >
              {segments.map((s) => (
                <span key={s.id} className={`pcell p-${s.status}`} />
              ))}
            </div>
          </div>
          <div className="gen-buttons">
            <button type="button" className="btn btn-ghost" onClick={() => navigate('/studio')}>
              <Icon name="plus" />
              <span>New script</span>
            </button>
            {running && (
              <button type="button" className="btn btn-secondary" onClick={() => void cancel()} disabled={cancelling}>
                <Icon name="close" />
                <span>Cancel</span>
              </button>
            )}
            <ExportMenu generationId={generation.id} title={title} segments={segments} onNotReady={setNotReady} />
          </div>
        </div>
      </div>

      {status === 'cancelled' && (
        <div className="notice" role="status">
          <Icon name="close" />
          <div>
            <p>
              <strong>Generation cancelled.</strong> {done} {done === 1 ? 'sentence is' : 'sentences are'} done; the
              other {total - done} {total - done === 1 ? 'was' : 'were'} dropped from the queue.
            </p>
            <p className="notice-sub">Regenerate any sentence to pick up where you left off.</p>
          </div>
        </div>
      )}
      {notReady && <ExportNotReadyNotice items={notReady} onDismiss={() => setNotReady(null)} />}
      {actionError && (
        <div className="notice notice-err" role="alert">
          <Icon name="alert" />
          <div>
            <p>{actionError}</p>
          </div>
        </div>
      )}

      <SegmentList
        generationId={generation.id}
        segments={segments}
        generationStatus={status}
        pauseMs={pauseMs}
        scriptPaced={scriptPaced}
        playingId={playingId}
        onPlay={(s) => playerRef.current?.playFrom(s.id)}
        onPause={() => playerRef.current?.pause()}
        onSegmentUpdated={refresh}
        onSegmentDeleted={refresh}
        onSegmentInserted={refresh}
      />

      {status === 'done' && total > 0 && (
        <NarrationPlayer
          ref={playerRef}
          segments={segments}
          pauseMs={pauseMs}
          scriptPaced={scriptPaced}
          onActiveChange={(segId, playing) => setPlayingId(playing ? segId : null)}
        />
      )}
    </>
  )
}
