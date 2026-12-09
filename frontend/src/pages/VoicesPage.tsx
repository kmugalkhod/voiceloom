// Voices page, first cut: the page head and the clone dialog, so the dialog can be used in the browser.
// T-10 builds the full page (My voices from /api/voices with polling, stock voices by language, licence).

import { useState } from 'react'
import type { Voice } from '../api/types'
import { CloneVoiceDialog } from '../components/CloneVoiceDialog'
import { Icon } from '../components/Icon'
import { VoiceCard } from '../components/VoiceCard'

export function VoicesPage() {
  const [cloneOpen, setCloneOpen] = useState(false)
  const [mine, setMine] = useState<Voice[]>([])

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Voices</h1>
          <p className="lede">Stock voices and the voices you’ve cloned. Everything here stays on this Mac.</p>
        </div>
        <button type="button" className="btn btn-primary" onClick={() => setCloneOpen(true)}>
          <Icon name="plus" />
          <span>Clone a voice</span>
        </button>
      </div>
      {mine.length > 0 && (
        <section className="vsection" aria-labelledby="h-mine">
          <div className="section-head">
            <h2 id="h-mine">My voices</h2>
            <span className="count">{mine.length}</span>
          </div>
          <ul className="vgrid vgrid-cloned">
            {mine.map((v) => (
              <VoiceCard
                key={v.id}
                voice={v}
                onRenamed={(nv) => setMine((list) => list.map((x) => (x.id === nv.id ? nv : x)))}
                onDeleted={(id) => setMine((list) => list.filter((x) => x.id !== id))}
              />
            ))}
          </ul>
        </section>
      )}
      <CloneVoiceDialog
        open={cloneOpen}
        onClose={() => setCloneOpen(false)}
        onCreated={(v) => setMine((list) => [v, ...list])}
      />
    </>
  )
}
