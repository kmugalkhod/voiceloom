// History (design "History – populated / empty / search, no results / delete confirmation"): every
// narration, newest first, 50 a page. Search is debounced and sent as `q`; "Load 50 more" appends the next
// page. Play opens the narration in the player from sentence 1, Open goes to the Studio, delete asks first.

import { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { deleteGeneration, getGeneration, isApiError, listGenerations } from '../api/client'
import type { Generation, Page, Segment } from '../api/types'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { EmptyState } from '../components/EmptyState'
import { HistoryTable } from '../components/HistoryTable'
import { Icon } from '../components/Icon'
import { NarrationPlayer } from '../components/NarrationPlayer'

export const SEARCH_DEBOUNCE_MS = 300

interface Playing {
  id: string
  segments: Segment[]
  pauseMs?: number
}

/** A page's items, tolerating a body that is not a page (an old API, a proxy). */
function pageItems(res: Page<Generation> | undefined): Generation[] {
  return Array.isArray(res?.items) ? res.items : []
}

function errorText(err: unknown): string {
  return isApiError(err) ? err.message : 'Something went wrong. Try again.'
}

export function HistoryPage() {
  const navigate = useNavigate()
  const [query, setQuery] = useState('')
  const [q, setQ] = useState('')
  const [items, setItems] = useState<Generation[]>([])
  const [page, setPage] = useState(1)
  const [total, setTotal] = useState(0)
  /** The search the listed items belong to; null until the first page arrives. */
  const [loadedQ, setLoadedQ] = useState<string | null>(null)
  /** The search whose first page failed to load, so it stops showing as loading. */
  const [failedQ, setFailedQ] = useState<string | null>(null)
  const [loadingMore, setLoadingMore] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [toDelete, setToDelete] = useState<Generation | null>(null)
  const [deleting, setDeleting] = useState(false)
  const [playing, setPlaying] = useState<Playing | null>(null)
  const searchRef = useRef<HTMLInputElement>(null)

  // Debounce the search box into `q`.
  useEffect(() => {
    const trimmed = query.trim()
    if (trimmed === q) return
    const t = window.setTimeout(() => setQ(trimmed), SEARCH_DEBOUNCE_MS)
    return () => window.clearTimeout(t)
  }, [query, q])

  // First page for the current search.
  useEffect(() => {
    const ctrl = new AbortController()
    listGenerations({ page: 1, q: q || undefined }, ctrl.signal)
      .then((res) => {
        const got = pageItems(res)
        setItems(got)
        setPage(res?.page ?? 1)
        setTotal(res?.total ?? got.length)
        setLoadedQ(q)
        setError(null)
      })
      .catch((err: unknown) => {
        if (ctrl.signal.aborted) return
        setError(errorText(err))
        setFailedQ(q)
      })
    return () => ctrl.abort()
  }, [q])

  const loadMore = async () => {
    setLoadingMore(true)
    setError(null)
    try {
      const res = await listGenerations({ page: page + 1, q: q || undefined })
      setItems((prev) => {
        const seen = new Set(prev.map((g) => g.id))
        return [...prev, ...pageItems(res).filter((g) => !seen.has(g.id))]
      })
      setPage(res?.page ?? page + 1)
      setTotal(res?.total ?? total)
    } catch (err) {
      setError(errorText(err))
    } finally {
      setLoadingMore(false)
    }
  }

  const onPlay = useCallback(async (g: Generation) => {
    setError(null)
    try {
      const full = await getGeneration(g.id)
      setPlaying({ id: g.id, segments: full.segments ?? [], pauseMs: full.settings?.pause_ms })
    } catch (err) {
      setError(errorText(err))
    }
  }, [])

  const confirmDelete = async () => {
    if (!toDelete) return
    setDeleting(true)
    try {
      await deleteGeneration(toDelete.id)
      const id = toDelete.id
      setItems((prev) => prev.filter((g) => g.id !== id))
      setTotal((t) => Math.max(0, t - 1))
      setPlaying((p) => (p?.id === id ? null : p))
      setToDelete(null)
    } catch (err) {
      setError(errorText(err))
      setToDelete(null)
    } finally {
      setDeleting(false)
    }
  }

  const clearSearch = () => {
    setQuery('')
    setQ('')
    searchRef.current?.focus()
  }

  // States follow the search the data was loaded for, so clearing a search never flashes "No narrations yet".
  const loading = loadedQ !== q && failedQ !== q
  const libraryEmpty = !loading && loadedQ === '' && total === 0 && query === ''
  const noResults = !loading && loadedQ !== null && loadedQ !== '' && items.length === 0

  return (
    <>
      <div className="page-head">
        <div>
          <h1>History</h1>
          <p className="lede">Every narration, newest first. Made here or by Claude through MCP.</p>
        </div>
        {!libraryEmpty && (
          <label className="search search-l">
            <Icon name="search" />
            <span className="sr">Search history</span>
            <input
              ref={searchRef}
              type="search"
              placeholder="Search titles and scripts"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </label>
        )}
      </div>

      {error && (
        <div className="notice notice-err" role="alert">
          <Icon name="alert" />
          <div>
            <p>
              <strong>{error}</strong>
            </p>
          </div>
          <button type="button" className="ibtn" aria-label="Dismiss" title="Dismiss" onClick={() => setError(null)}>
            <Icon name="close" />
          </button>
        </div>
      )}

      {loading ? (
        <HistorySkeleton />
      ) : libraryEmpty ? (
        <EmptyState
          icon="history"
          title="No narrations yet"
          action={
            <button type="button" className="btn btn-primary" onClick={() => navigate('/studio')}>
              <Icon name="studio" />
              <span>Go to Studio</span>
            </button>
          }
        >
          Your generations land here, ready to replay, download or reopen in the Studio.
        </EmptyState>
      ) : noResults ? (
        <EmptyState
          icon="search"
          title={`Nothing matches “${q}”`}
          action={
            <button type="button" className="btn btn-secondary" onClick={clearSearch}>
              <span>Clear search</span>
            </button>
          }
        >
          Search looks at titles and script text. Try a shorter phrase.
        </EmptyState>
      ) : items.length > 0 ? (
        <>
          <HistoryTable
            items={items}
            onPlay={(g) => void onPlay(g)}
            onDelete={setToDelete}
            playingId={playing?.id ?? null}
          />
          <div className="pager">
            <span>
              Showing 1–{items.length} of {total}
            </span>
            <button
              type="button"
              className="btn btn-secondary"
              disabled={items.length >= total || loadingMore}
              aria-disabled={items.length >= total || loadingMore}
              onClick={() => void loadMore()}
            >
              <span>{loadingMore ? 'Loading…' : 'Load 50 more'}</span>
            </button>
          </div>
        </>
      ) : null}

      {playing && (
        <NarrationPlayer key={playing.id} segments={playing.segments} pauseMs={playing.pauseMs} autoPlay />
      )}

      <ConfirmDialog
        open={toDelete !== null}
        title={`Delete “${toDelete?.title ?? ''}”?`}
        confirmLabel="Delete narration"
        busy={deleting}
        onConfirm={() => void confirmDelete()}
        onCancel={() => setToDelete(null)}
      >
        This removes its {toDelete?.segment_count ?? 0} sentences and all their audio and exports from this Mac. It
        can’t be undone.
      </ConfirmDialog>
    </>
  )
}

function HistorySkeleton() {
  return (
    <div className="table-wrap" aria-busy="true" aria-label="Loading history">
      <table className="htable">
        <tbody>
          {Array.from({ length: 5 }, (_, i) => (
            <tr key={i}>
              <th scope="row">
                <span className="skel" style={{ width: '70%' }} />
              </th>
              <td className="c-voice">
                <span className="skel" style={{ width: 110 }} />
              </td>
              <td className="c-date">
                <span className="skel" style={{ width: 120 }} />
              </td>
              <td className="num">
                <span className="skel" style={{ width: 24 }} />
              </td>
              <td className="num">
                <span className="skel" style={{ width: 36 }} />
              </td>
              <td>
                <span className="skel" style={{ width: 72 }} />
              </td>
              <td className="c-acts">
                <span className="skel" style={{ width: 150 }} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
