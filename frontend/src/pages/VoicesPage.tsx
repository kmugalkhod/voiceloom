// Voices page (DESIGN.md "Voices", mockup "Voices – populated", "Voices – no cloned voices", "Mobile – Voices").
// - Page head with "Clone a voice" (opens CloneVoiceDialog).
// - My voices: the cloned voices, newest first, or the inline empty state when there are none.
// - Stock voices from GET /api/voices, grouped by language, with the licence line built from the API's
//   `licence` field.
// - While the list loads: skeleton tiles. While any voice is `preparing`, GET /api/voices is polled every
//   VOICES_POLL_MS so its chip turns Ready or Failed without a reload.

import { useCallback, useEffect, useState } from 'react'
import { ApiError, listVoices } from '../api/client'
import type { Voice } from '../api/types'
import { CloneVoiceDialog } from '../components/CloneVoiceDialog'
import { EmptyState } from '../components/EmptyState'
import { Icon } from '../components/Icon'
import { VoiceCard, languageLabel } from '../components/VoiceCard'

export const VOICES_POLL_MS = 2000

/** Display names of the stock models, by engine (the API gives the engine and the licence). */
const STOCK_MODELS: Record<string, string> = { kokoro: 'Kokoro-82M' }

/** The clone dialog's licence line: cloning and transcription engines (mockup clone frames). */
export const CLONE_LICENCE =
  'Cloning runs Qwen3-TTS 1.7B Base (Apache-2.0); transcription runs Whisper large-v3-turbo (MIT). Both run locally.'

/** "Stock voices: Kokoro-82M, Apache-2.0. Previews are made once and kept." from the stock voices' fields. */
export function stockLicenceLine(stock: Voice[]): string | null {
  const parts: string[] = []
  for (const v of stock) {
    if (!v.licence) continue
    const part = `${STOCK_MODELS[v.engine] ?? v.engine}, ${v.licence}`
    if (!parts.includes(part)) parts.push(part)
  }
  if (parts.length === 0) return null
  return `Stock voices: ${parts.join('; ')}. Previews are made once and kept.`
}

/** Stock voices grouped by language label, in the API's order. */
function groupByLanguage(stock: Voice[]): [string, Voice[]][] {
  const groups = new Map<string, Voice[]>()
  for (const v of stock) {
    const label = languageLabel(v.language)
    const list = groups.get(label)
    if (list) list.push(v)
    else groups.set(label, [v])
  }
  return Array.from(groups.entries())
}

function errorText(err: unknown): string {
  return err instanceof ApiError ? err.message : 'Unknown error.'
}

export function VoicesPage() {
  const [voices, setVoices] = useState<Voice[] | null>(null)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [cloneOpen, setCloneOpen] = useState(false)
  const [attempt, setAttempt] = useState(0)

  // First load (and Retry).
  useEffect(() => {
    const ctrl = new AbortController()
    listVoices(ctrl.signal)
      .then((list) => {
        if (!Array.isArray(list)) throw new ApiError(0, 'bad_response', 'The API sent an unexpected response.')
        setVoices(list)
        setLoadError(null)
      })
      .catch((err: unknown) => {
        if (ctrl.signal.aborted) return
        setLoadError(errorText(err))
      })
    return () => ctrl.abort()
  }, [attempt])

  const preparing = voices?.some((v) => v.kind === 'cloned' && v.status === 'preparing') ?? false

  // Live status refresh while a voice is preparing. A failed poll keeps the list and tries again.
  useEffect(() => {
    if (!preparing) return
    const ctrl = new AbortController()
    const timer = setInterval(() => {
      listVoices(ctrl.signal)
        .then((list) => {
          if (!ctrl.signal.aborted && Array.isArray(list)) setVoices(list)
        })
        .catch(() => {})
    }, VOICES_POLL_MS)
    return () => {
      clearInterval(timer)
      ctrl.abort()
    }
  }, [preparing])

  const onCreated = useCallback((v: Voice) => {
    setVoices((list) => [v, ...(list ?? []).filter((x) => x.id !== v.id)])
  }, [])
  const onRenamed = useCallback((v: Voice) => {
    setVoices((list) => (list ?? []).map((x) => (x.id === v.id ? v : x)))
  }, [])
  const onDeleted = useCallback((id: string) => {
    setVoices((list) => (list ?? []).filter((x) => x.id !== id))
  }, [])

  const stock = voices?.filter((v) => v.kind === 'stock') ?? []
  const mine = voices?.filter((v) => v.kind === 'cloned' && !v.deleted_at) ?? []
  const licence = stockLicenceLine(stock)
  const openClone = () => setCloneOpen(true)

  const cloneButton = (
    <button type="button" className="btn btn-primary" onClick={openClone}>
      <Icon name="plus" />
      <span>Clone a voice</span>
    </button>
  )

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Voices</h1>
          <p className="lede">
            {voices ? `${stock.length} stock voices` : 'Stock voices'} and the voices you’ve cloned. Everything here
            stays on this Mac.
          </p>
        </div>
        {cloneButton}
      </div>

      {loadError && !voices ? (
        <div className="notice notice-err" role="alert">
          <Icon name="alert" />
          <div>
            <p>
              <strong>Couldn’t load the voices.</strong> {loadError}
            </p>
            <p className="notice-sub">
              <button type="button" className="btn btn-secondary btn-s" onClick={() => setAttempt((n) => n + 1)}>
                <span>Try again</span>
              </button>
            </p>
          </div>
        </div>
      ) : !voices ? (
        <VoicesLoading />
      ) : (
        <>
          <section className="vsection" aria-labelledby="h-mine">
            <div className="section-head">
              <h2 id="h-mine">My voices</h2>
              <span className="count">{mine.length}</span>
            </div>
            {mine.length === 0 ? (
              <EmptyState
                inline
                icon="voices"
                title="No voices of your own yet"
                action={
                  <button type="button" className="btn btn-primary" onClick={openClone}>
                    <Icon name="plus" />
                    <span>Clone a voice</span>
                  </button>
                }
              >
                Upload 30–60 seconds of clear speech and Voiceloom builds a voice from it, on this Mac. The sample
                never leaves it.
              </EmptyState>
            ) : (
              <ul className="vgrid vgrid-cloned">
                {mine.map((v) => (
                  <VoiceCard key={v.id} voice={v} onRenamed={onRenamed} onDeleted={onDeleted} />
                ))}
              </ul>
            )}
          </section>

          <section className="vsection" aria-labelledby="h-stock">
            <div className="section-head">
              <h2 id="h-stock">Stock voices</h2>
              <span className="count">{stock.length}</span>
            </div>
            {groupByLanguage(stock).map(([label, list]) => (
              <div key={label}>
                <h3 className="subhead">{label}</h3>
                <ul className="vgrid" aria-label={`${label} stock voices`}>
                  {list.map((v) => (
                    <VoiceCard key={v.id} voice={v} />
                  ))}
                </ul>
              </div>
            ))}
            {licence && <p className="licence">{licence}</p>}
          </section>
        </>
      )}

      <CloneVoiceDialog open={cloneOpen} onClose={() => setCloneOpen(false)} onCreated={onCreated} licence={CLONE_LICENCE} />
    </>
  )
}

function VoicesLoading() {
  const tiles = (n: number, cls: string) => (
    <ul className={cls} aria-hidden="true">
      {Array.from({ length: n }, (_, i) => (
        <li key={i} className="vcard">
          <span className="skel" style={{ width: `${55 + ((i * 17) % 35)}%` }} />
        </li>
      ))}
    </ul>
  )
  return (
    <div aria-busy="true">
      <p className="sr" role="status">
        Loading voices…
      </p>
      <section className="vsection">
        <div className="section-head">
          <h2>My voices</h2>
        </div>
        {tiles(2, 'vgrid vgrid-cloned')}
      </section>
      <section className="vsection">
        <div className="section-head">
          <h2>Stock voices</h2>
        </div>
        {tiles(8, 'vgrid')}
      </section>
    </div>
  )
}
