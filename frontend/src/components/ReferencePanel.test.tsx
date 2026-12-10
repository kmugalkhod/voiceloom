import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Reference, Voice } from '../api/types'
import { ReferencePanel, clock, lengthLabel } from './ReferencePanel'

const voice: Voice = {
  id: '01JF00000000000000000VOICE',
  name: 'Kunal – studio mic',
  kind: 'cloned',
  engine: 'qwen3tts',
  language: 'en',
  status: 'ready',
  ref_text: 'So the question is no longer whether the dam exists.',
}

const TEXTS = [
  'Every great river has a story about who owns it.',
  'For centuries the Nile belonged to whoever held its mouth.',
  'Treaties were written downstream.',
  'Upstream, the others were never asked.',
  'That changed in 2011, when Ethiopia began building a dam on the Blue Nile.',
]
const STARTS = [0.4, 6.1, 12.2, 18.9, 24.8]

const reference: Reference = {
  ref_text: 'Treaties were written downstream. Upstream, the others were never asked.',
  start_s: 12.1,
  end_s: 23.9,
  method: 'sentences',
  start_sentence: 2,
  end_sentence: 3,
  sentences: TEXTS.map((text, index) => ({ index, start_s: STARTS[index], end_s: STARTS[index] + 5, text })),
}

class FakeAudio {
  static instances: FakeAudio[] = []
  src: string
  currentTime = 0
  onended: (() => void) | null = null
  ontimeupdate: (() => void) | null = null
  play = vi.fn(() => Promise.resolve())
  pause = vi.fn()
  constructor(src: string) {
    this.src = src
    FakeAudio.instances.push(this)
  }
}

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

type Call = { url: string; method: string; body: unknown }

function stubApi(overrides: Partial<Record<string, () => Response>> = {}) {
  const calls: Call[] = []
  const fetchFn = vi.fn((url: string, init?: RequestInit) => {
    const method = init?.method ?? 'GET'
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined })
    const key = `${method} ${url.replace(`/api/voices/${voice.id}`, '')}`
    const handler = overrides[key]
    if (handler) return Promise.resolve(handler())
    if (key === 'GET /reference') return Promise.resolve(json(reference))
    if (key === 'POST /reference' || key === 'POST /prepare') return Promise.resolve(json({ ...voice, status: 'preparing' }, 202))
    return Promise.resolve(json({ error: { code: 'not_found', message: 'nope' } }, 404))
  })
  vi.stubGlobal('fetch', fetchFn)
  return calls
}

function renderPanel(props: Partial<Parameters<typeof ReferencePanel>[0]> = {}) {
  const onVoiceChange = vi.fn()
  const onError = vi.fn()
  const utils = render(<ReferencePanel voice={voice} onVoiceChange={onVoiceChange} onError={onError} {...props} />)
  return { ...utils, onVoiceChange, onError }
}

async function openPanel(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole('button', { name: /Reference/ }))
  await screen.findByText(`“${reference.ref_text}”`)
}

beforeEach(() => {
  FakeAudio.instances = []
  vi.stubGlobal('Audio', FakeAudio)
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('formatting', () => {
  it('formats clock times and lengths', () => {
    expect(clock(70.3)).toBe('1:10.3')
    expect(clock(0.4)).toBe('0:00.4')
    expect(clock(86.1)).toBe('1:26.1')
    expect(clock(59.96)).toBe('1:00.0')
    expect(lengthLabel(15.8)).toBe('15.8 s')
    expect(lengthLabel(12)).toBe('12.0 s')
  })
})

describe('ReferencePanel', () => {
  it('is collapsed and fetches nothing until opened', () => {
    const calls = stubApi()
    renderPanel()
    expect(screen.getByRole('button', { name: /Reference/ })).toHaveAttribute('aria-expanded', 'false')
    expect(calls).toEqual([])
  })

  it('renders the text, length and range once, on first open', async () => {
    const calls = stubApi()
    const user = userEvent.setup()
    renderPanel()
    await openPanel(user)
    const toggle = screen.getByRole('button', { name: /Reference/ })
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    expect(toggle).toHaveTextContent('11.8 s · 0:12.1–0:23.9')
    expect(screen.getByText('11.8 s · from 0:12.1 to 0:23.9')).toBeInTheDocument()
    expect(screen.getByText('sentences 3–4 of 5')).toBeInTheDocument()
    await user.click(toggle)
    await user.click(toggle)
    expect(calls.filter((c) => c.url.endsWith('/reference'))).toHaveLength(1)
  })

  it('says how a segments reference was cut and hides the picker without sentences', async () => {
    stubApi({ 'GET /reference': () => json({ ...reference, method: 'segments', start_sentence: null, end_sentence: null, sentences: null }) })
    const user = userEvent.setup()
    renderPanel()
    await openPanel(user)
    expect(screen.getByText('Cut on speech pauses (no sentence timings were found)')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Choose start sentence' })).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Prepare again' })).toBeInTheDocument()
  })

  it('shows a load error with Try again', async () => {
    let fail = true
    stubApi({
      'GET /reference': () =>
        fail ? json({ error: { code: 'voice_not_ready', message: 'The voice is not ready yet.' } }, 409) : json(reference),
    })
    const user = userEvent.setup()
    renderPanel()
    await user.click(screen.getByRole('button', { name: /Reference/ }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Couldn’t load the reference: The voice is not ready yet.')
    fail = false
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText(`“${reference.ref_text}”`)).toBeInTheDocument()
  })

  it('play toggles the reference clip and stops through the shared playback rule', async () => {
    stubApi()
    const claim = vi.fn()
    const release = vi.fn()
    const user = userEvent.setup()
    renderPanel({ playback: { claim, release } })
    await openPanel(user)
    await user.click(screen.getByRole('button', { name: 'Play the reference clip' }))
    const audio = FakeAudio.instances[0]
    expect(audio.src).toBe(`/api/voices/${voice.id}/reference/audio`)
    expect(audio.play).toHaveBeenCalled()
    expect(claim).toHaveBeenCalledTimes(1)
    const stop = screen.getByRole('button', { name: 'Stop the reference clip' })
    expect(stop).toHaveClass('ibtn-on')
    audio.currentTime = 6.2
    act(() => audio.ontimeupdate?.())
    expect(screen.getByText('Playing · 0:06.2 / 0:11.8')).toBeInTheDocument()
    await user.click(stop)
    expect(audio.pause).toHaveBeenCalled()
    expect(release).toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Play the reference clip' })).toBeInTheDocument()
    // another player taking over calls the stop function the panel registered
    await user.click(screen.getByRole('button', { name: 'Play the reference clip' }))
    act(() => claim.mock.calls[1][0]())
    expect(screen.getByRole('button', { name: 'Play the reference clip' })).toBeInTheDocument()
  })

  it('marks the reference rows and the current start in the sentence list', async () => {
    stubApi()
    const user = userEvent.setup()
    renderPanel()
    await openPanel(user)
    const choose = screen.getByRole('button', { name: 'Choose start sentence' })
    await user.click(choose)
    expect(choose).toHaveAttribute('aria-expanded', 'true')
    const options = within(screen.getByRole('listbox')).getAllByRole('option')
    expect(options).toHaveLength(5)
    expect(options.map((o) => o.classList.contains('rs-in'))).toEqual([false, false, true, true, false])
    expect(options[2]).toHaveTextContent('0:12.2')
    expect(options[2]).toHaveTextContent('Current start')
    expect(options[2]).toHaveFocus()
    expect(options.map((o) => o.tabIndex)).toEqual([-1, -1, 0, -1, -1])
  })

  it('picking a sentence and confirming calls setReferenceStart(id, i) and hands over the preparing voice', async () => {
    const calls = stubApi()
    const user = userEvent.setup()
    const { onVoiceChange } = renderPanel()
    await openPanel(user)
    await user.click(screen.getByRole('button', { name: 'Choose start sentence' }))
    await user.click(screen.getAllByRole('option')[4])
    expect(screen.getAllByRole('option')[4]).toHaveAttribute('aria-selected', 'true')
    expect(screen.getAllByRole('option')[4]).toHaveTextContent('New start')
    const group = screen.getByRole('group', { name: /Use this reference\?/ })
    expect(group).toHaveTextContent('The voice is prepared again (a few seconds). It will start at 0:24.8.')
    const use = screen.getByRole('button', { name: 'Use this reference' })
    expect(use).toHaveFocus()
    await user.click(use)
    await waitFor(() => expect(onVoiceChange).toHaveBeenCalledWith(expect.objectContaining({ id: voice.id, status: 'preparing' })))
    const post = calls.find((c) => c.method === 'POST')
    expect(post).toEqual({ url: `/api/voices/${voice.id}/reference`, method: 'POST', body: { start_sentence: 4 } })
  })

  it('cancelling sends nothing and returns focus to the option', async () => {
    const calls = stubApi()
    const user = userEvent.setup()
    const { onVoiceChange } = renderPanel()
    await openPanel(user)
    await user.click(screen.getByRole('button', { name: 'Choose start sentence' }))
    await user.click(screen.getAllByRole('option')[1])
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('group')).not.toBeInTheDocument()
    expect(screen.getAllByRole('option')[1]).toHaveAttribute('aria-selected', 'false')
    expect(screen.getAllByRole('option')[1]).toHaveFocus()
    expect(calls.filter((c) => c.method === 'POST')).toEqual([])
    expect(onVoiceChange).not.toHaveBeenCalled()
  })

  it('picking the current start does nothing', async () => {
    stubApi()
    const user = userEvent.setup()
    renderPanel()
    await openPanel(user)
    await user.click(screen.getByRole('button', { name: 'Choose start sentence' }))
    await user.click(screen.getAllByRole('option')[2])
    expect(screen.queryByRole('group')).not.toBeInTheDocument()
  })

  it('works with the keyboard: arrows, Home/End, Enter picks, Esc cancels then closes', async () => {
    const calls = stubApi()
    const user = userEvent.setup()
    renderPanel()
    await openPanel(user)
    await user.click(screen.getByRole('button', { name: 'Choose start sentence' }))
    const options = () => screen.getAllByRole('option')
    expect(options()[2]).toHaveFocus()
    await user.keyboard('{ArrowDown}')
    expect(options()[3]).toHaveFocus()
    await user.keyboard('{Home}')
    expect(options()[0]).toHaveFocus()
    await user.keyboard('{End}')
    expect(options()[4]).toHaveFocus()
    await user.keyboard('{ArrowUp}{ArrowUp}{ArrowUp}{ArrowUp}{ArrowUp}')
    expect(options()[0]).toHaveFocus()
    expect(options().map((o) => o.tabIndex)).toEqual([0, -1, -1, -1, -1])
    await user.keyboard('{Enter}')
    expect(screen.getByRole('button', { name: 'Use this reference' })).toHaveFocus()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('group')).not.toBeInTheDocument()
    expect(options()[0]).toHaveFocus()
    await user.keyboard('{ArrowDown}[Space]')
    expect(options()[1]).toHaveAttribute('aria-selected', 'true')
    await user.keyboard('{Escape}') // cancels the pick (focus is on the confirm)
    await user.keyboard('{Escape}') // closes the picker
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Choose start sentence' })).toHaveFocus()
    expect(calls.filter((c) => c.method === 'POST')).toEqual([])
  })

  it('Prepare again calls prepareVoice', async () => {
    const calls = stubApi()
    const user = userEvent.setup()
    const { onVoiceChange } = renderPanel()
    await openPanel(user)
    await user.click(screen.getByRole('button', { name: 'Prepare again' }))
    await waitFor(() => expect(onVoiceChange).toHaveBeenCalledWith(expect.objectContaining({ status: 'preparing' })))
    expect(calls.some((c) => c.method === 'POST' && c.url === `/api/voices/${voice.id}/prepare`)).toBe(true)
  })

  it('reports a refused re-pick to the card', async () => {
    stubApi({
      'POST /reference': () => json({ error: { code: 'voice_busy', message: 'The voice is being prepared.' } }, 409),
    })
    const user = userEvent.setup()
    const { onVoiceChange, onError } = renderPanel()
    await openPanel(user)
    await user.click(screen.getByRole('button', { name: 'Choose start sentence' }))
    await user.click(screen.getAllByRole('option')[0])
    await user.click(screen.getByRole('button', { name: 'Use this reference' }))
    await waitFor(() => expect(onError).toHaveBeenLastCalledWith('Couldn’t use this reference: The voice is being prepared.'))
    expect(onVoiceChange).not.toHaveBeenCalled()
  })
})
