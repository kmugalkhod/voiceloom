// Polls GET /api/health and shares the result with the shell (Sidebar dot, mobile dot, WorkerBanner).

import { createContext, createElement, useContext, useEffect, useState, type ReactNode } from 'react'
import { getHealth } from './client'
import type { Health } from './types'

export interface HealthState {
  health: Health | null
  /** True when the last poll failed (the API itself is unreachable). */
  unreachable: boolean
  /** False until the first poll has finished. */
  checked: boolean
}

export const HEALTH_POLL_MS = 5000

const HealthContext = createContext<HealthState>({ health: null, unreachable: false, checked: false })

export function HealthProvider({ children, intervalMs = HEALTH_POLL_MS }: { children: ReactNode; intervalMs?: number }) {
  const [state, setState] = useState<HealthState>({ health: null, unreachable: false, checked: false })

  useEffect(() => {
    let active = true
    let ctrl: AbortController | null = null
    const poll = async () => {
      ctrl?.abort()
      ctrl = new AbortController()
      try {
        const health = await getHealth(ctrl.signal)
        if (active) setState({ health, unreachable: false, checked: true })
      } catch (err) {
        if (err instanceof DOMException && err.name === 'AbortError') return
        if (active) setState({ health: null, unreachable: true, checked: true })
      }
    }
    void poll()
    const timer = setInterval(() => void poll(), intervalMs)
    return () => {
      active = false
      clearInterval(timer)
      ctrl?.abort()
    }
  }, [intervalMs])

  return createElement(HealthContext.Provider, { value: state }, children)
}

export function useHealth(): HealthState {
  return useContext(HealthContext)
}

export type WorkerKind = 'idle' | 'busy' | 'offline' | 'unknown'

export interface WorkerView {
  kind: WorkerKind
  label: string
  sub: string
}

const ENGINE_NAMES: Record<string, string> = { kokoro: 'Kokoro', qwen3tts: 'Qwen3-TTS', whisper: 'Whisper', fake: 'Fake engine' }

export function engineName(engine: string | null | undefined): string | null {
  if (!engine) return null
  return ENGINE_NAMES[engine] ?? engine
}

/** The worker status card's dot, label and sub-line (DESIGN.md "Worker status"). */
export function workerView({ health, unreachable, checked }: HealthState): WorkerView {
  if (!checked) return { kind: 'unknown', label: 'Checking worker', sub: 'Asking /api/health' }
  if (unreachable || !health || !health.worker.alive) {
    return { kind: 'offline', label: 'Worker offline', sub: 'Jobs wait in the queue' }
  }
  const engine = engineName(health.loaded_engine)
  const queued = health.queue_depth
  switch (health.worker.state) {
    case 'generating': {
      const parts = [engine, queued > 0 ? `${queued} ${queued === 1 ? 'job' : 'jobs'} queued` : null]
      return { kind: 'busy', label: 'Generating', sub: parts.filter(Boolean).join(' · ') || 'Working' }
    }
    case 'loading':
      return { kind: 'busy', label: 'Loading model', sub: engine ?? 'Model' }
    case 'downloading':
      return { kind: 'busy', label: 'Downloading model', sub: `${engine ?? 'Model'} · once` }
    default:
      return { kind: 'idle', label: 'Worker ready', sub: engine ? `${engine} loaded` : 'No model loaded' }
  }
}
