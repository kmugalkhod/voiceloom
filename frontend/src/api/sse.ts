// A reconnecting EventSource. The browser retries on its own while the connection is CONNECTING; when it
// gives up (readyState CLOSED, e.g. the API restarted or answered with an error), we open a new one with
// exponential backoff. The server sends a full snapshot on every connect, so a fresh connection is enough
// to resync.

export interface StreamMessage {
  type: string
  /** The SSE `id:` field as a number (the event seq), or null if absent. */
  seq: number | null
  data: unknown
}

export interface StreamHandlers {
  onMessage: (msg: StreamMessage) => void
  onOpen?: () => void
  /** Called when the connection drops; `willRetry` is false only after close(). */
  onDisconnect?: (willRetry: boolean) => void
}

export interface StreamOptions {
  /** Named SSE event types to listen for. */
  eventTypes: readonly string[]
  initialRetryMs?: number
  maxRetryMs?: number
  /** Injected in tests; defaults to the global EventSource. */
  EventSourceImpl?: typeof EventSource
}

export interface EventStream {
  close: () => void
  /** Drop the current connection (if any) and connect again now. */
  reconnect: () => void
}

function parseSeq(lastEventId: string): number | null {
  if (!lastEventId) return null
  const n = Number(lastEventId)
  return Number.isFinite(n) ? n : null
}

function parseData(raw: unknown): unknown {
  if (typeof raw !== 'string') return raw
  try {
    return JSON.parse(raw)
  } catch {
    return raw
  }
}

export function openEventStream(
  url: string,
  handlers: StreamHandlers,
  options: StreamOptions,
): EventStream {
  const Impl = options.EventSourceImpl ?? globalThis.EventSource
  const initialRetry = options.initialRetryMs ?? 1000
  const maxRetry = options.maxRetryMs ?? 15000
  let retryMs = initialRetry
  let source: EventSource | null = null
  let timer: ReturnType<typeof setTimeout> | null = null
  let closed = false

  const clearTimer = () => {
    if (timer !== null) {
      clearTimeout(timer)
      timer = null
    }
  }

  const teardown = () => {
    if (source) {
      source.onopen = null
      source.onerror = null
      source.close()
      source = null
    }
  }

  const connect = () => {
    clearTimer()
    teardown()
    if (closed) return
    const es = new Impl(url)
    source = es
    es.onopen = () => {
      retryMs = initialRetry
      handlers.onOpen?.()
    }
    es.onerror = () => {
      if (source !== es) return
      if (es.readyState === Impl.CLOSED) {
        teardown()
        handlers.onDisconnect?.(true)
        timer = setTimeout(connect, retryMs)
        retryMs = Math.min(retryMs * 2, maxRetry)
      } else {
        handlers.onDisconnect?.(true) // the browser is retrying by itself
      }
    }
    for (const type of options.eventTypes) {
      es.addEventListener(type, (ev) => {
        if (source !== es) return
        const msg = ev as MessageEvent
        handlers.onMessage({ type, seq: parseSeq(msg.lastEventId), data: parseData(msg.data) })
      })
    }
  }

  connect()

  return {
    close: () => {
      if (closed) return
      closed = true
      clearTimer()
      teardown()
      handlers.onDisconnect?.(false)
    },
    reconnect: () => {
      if (closed) return
      retryMs = initialRetry
      connect()
    },
  }
}
