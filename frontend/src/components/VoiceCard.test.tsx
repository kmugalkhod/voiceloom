import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { Voice } from '../api/types'
import appCss from '../styles/app.css?raw'
import { VoiceCard, orbStyle } from './VoiceCard'

const stock: Voice = {
  id: 'kokoro:af_bella',
  name: 'Bella',
  kind: 'stock',
  engine: 'kokoro',
  engine_voice_id: 'af_bella',
  language: 'en-us',
  status: 'ready',
  licence: 'Apache-2.0',
}

const cloned: Voice = {
  id: '01JF00000000000000000VOICE',
  name: 'Kunal – studio mic',
  kind: 'cloned',
  engine: 'qwen3tts',
  language: 'en',
  status: 'ready',
  created_at: '2026-12-08T10:00:00Z',
}

class FakeAudio {
  static instances: FakeAudio[] = []
  src: string
  onended: (() => void) | null = null
  play = vi.fn(() => Promise.resolve())
  pause = vi.fn()
  constructor(src: string) {
    this.src = src
    FakeAudio.instances.push(this)
  }
}

function wav() {
  return new Response(new Blob([new Uint8Array(44)], { type: 'audio/wav' }), { status: 200 })
}

function renderCard(voice: Voice, props: Partial<Parameters<typeof VoiceCard>[0]> = {}) {
  return render(
    <ul>
      <VoiceCard voice={voice} {...props} />
    </ul>,
  )
}

beforeEach(() => {
  FakeAudio.instances = []
  vi.stubGlobal('Audio', FakeAudio)
  URL.createObjectURL = vi.fn(() => 'blob:preview')
  URL.revokeObjectURL = vi.fn()
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

describe('VoiceCard (stock)', () => {
  it('shows the name, language and gender', () => {
    renderCard(stock)
    expect(screen.getByRole('heading', { name: 'Bella' })).toBeInTheDocument()
    expect(screen.getByText('American English · female')).toBeInTheDocument()
  })

  it('preview calls the preview endpoint, plays, and toggles to stop', async () => {
    const fetchFn = vi.fn((_url: string) => {
      void _url
      return Promise.resolve(wav())
    })
    vi.stubGlobal('fetch', fetchFn)
    const user = userEvent.setup()
    const { container } = renderCard(stock)
    await user.click(screen.getByRole('button', { name: 'Preview Bella' }))
    expect(fetchFn.mock.calls[0][0]).toBe('/api/voices/kokoro%3Aaf_bella/preview')
    const stop = await screen.findByRole('button', { name: 'Stop preview of Bella' })
    expect(FakeAudio.instances[0].src).toBe('blob:preview')
    expect(FakeAudio.instances[0].play).toHaveBeenCalled()
    expect(container.querySelector('.vcard')).toHaveClass('vcard-playing')
    await user.click(stop)
    expect(FakeAudio.instances[0].pause).toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Preview Bella' })).toBeInTheDocument()
  })

  it('shows a spinner while the preview is rendered (202) and polls until it is ready', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const fetchFn = vi
      .fn<(url: string) => Promise<Response>>()
      .mockResolvedValueOnce(new Response(null, { status: 202 }))
      .mockResolvedValue(wav())
    vi.stubGlobal('fetch', fetchFn)
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    renderCard(stock)
    await user.click(screen.getByRole('button', { name: 'Preview Bella' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Preview Bella' })).toHaveAttribute('aria-busy', 'true'))
    await vi.advanceTimersByTimeAsync(1500)
    expect(await screen.findByRole('button', { name: 'Stop preview of Bella' })).toBeInTheDocument()
    expect(fetchFn).toHaveBeenCalledTimes(2)
  })

  it('stops polling and shows the reason when the preview failed (non-202 error)', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const failed = () =>
      new Response(
        JSON.stringify({
          error: {
            code: 'preview_failed',
            message: 'The preview could not be made. Try again in a few minutes.',
            details: { retry_after_s: 300 },
          },
        }),
        { status: 409, headers: { 'Content-Type': 'application/json' } },
      )
    const fetchFn = vi
      .fn<(url: string) => Promise<Response>>()
      .mockResolvedValueOnce(new Response(null, { status: 202 }))
      .mockImplementation(() => Promise.resolve(failed()))
    vi.stubGlobal('fetch', fetchFn)
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    renderCard(stock)
    await user.click(screen.getByRole('button', { name: 'Preview Bella' }))
    await vi.advanceTimersByTimeAsync(1500)
    expect(await screen.findByRole('alert')).toHaveTextContent('The preview could not be made. Try again in a few minutes.')
    await vi.advanceTimersByTimeAsync(15_000)
    expect(fetchFn).toHaveBeenCalledTimes(2) // no more polls after the error
    const button = screen.getByRole('button', { name: 'Preview Bella' })
    expect(button).not.toHaveAttribute('aria-busy')
  })

  it('gives each voice a stable orb', () => {
    expect(orbStyle('kokoro:af_bella')).toEqual(orbStyle('kokoro:af_bella'))
    expect(orbStyle('kokoro:af_bella')).not.toEqual(orbStyle('kokoro:bm_lewis'))
  })
})

describe('VoiceCard (cloned)', () => {
  it('shows meta, the added date and the status chip', () => {
    renderCard(cloned)
    expect(screen.getByText('Cloned · Qwen3-TTS · English')).toBeInTheDocument()
    expect(screen.getByText('Added 8 Dec 2026')).toBeInTheDocument()
    expect(screen.getByText('Ready')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Preview Kunal – studio mic' })).toBeInTheDocument()
  })

  it('shows the preparing note and no preview while preparing; the failure reason when failed', () => {
    const { unmount } = renderCard({ ...cloned, status: 'preparing' })
    expect(screen.getByText('Preparing')).toBeInTheDocument()
    expect(screen.getByText('Transcribing the sample on this Mac…')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Preview/ })).not.toBeInTheDocument()
    unmount()
    renderCard({ ...cloned, status: 'failed', error: 'The sample is clipped.' })
    expect(screen.getByText('Failed')).toBeInTheDocument()
    expect(screen.getByText('The sample is clipped.')).toBeInTheDocument()
  })

  it('delete asks for confirmation through ConfirmDialog before calling the API', async () => {
    const fetchFn = vi.fn((_url: string, _init?: RequestInit) => {
      void _url
      void _init
      return Promise.resolve(new Response(null, { status: 204 }))
    })
    vi.stubGlobal('fetch', fetchFn)
    const onDeleted = vi.fn()
    const user = userEvent.setup()
    renderCard(cloned, { onDeleted })

    await user.click(screen.getByRole('button', { name: 'More actions for Kunal – studio mic' }))
    const menu = screen.getByRole('menu', { name: 'Kunal – studio mic' })
    await user.click(within(menu).getByRole('menuitem', { name: 'Delete voice' }))

    const dialog = screen.getByRole('alertdialog', { name: 'Delete “Kunal – studio mic”?' })
    expect(dialog).toHaveTextContent('Narrations already made with it keep their audio and show the voice as deleted.')
    expect(fetchFn).not.toHaveBeenCalled()

    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(fetchFn).not.toHaveBeenCalled()

    await user.click(screen.getByRole('button', { name: 'More actions for Kunal – studio mic' }))
    await user.click(screen.getByRole('menuitem', { name: 'Delete voice' }))
    await user.click(screen.getByRole('button', { name: 'Delete voice' }))
    await waitFor(() => expect(onDeleted).toHaveBeenCalledWith(cloned.id))
    expect(fetchFn.mock.calls[0][0]).toBe(`/api/voices/${cloned.id}`)
    expect(fetchFn.mock.calls[0][1]?.method).toBe('DELETE')
  })

  it('renames inline with PATCH', async () => {
    const fetchFn = vi.fn((_url: string, _init?: RequestInit) => {
      void _url
      void _init
      return Promise.resolve(new Response(JSON.stringify({ ...cloned, name: 'Kunal – desk' }), { status: 200 }))
    })
    vi.stubGlobal('fetch', fetchFn)
    const onRenamed = vi.fn()
    const user = userEvent.setup()
    renderCard(cloned, { onRenamed })
    await user.click(screen.getByRole('button', { name: 'More actions for Kunal – studio mic' }))
    await user.click(screen.getByRole('menuitem', { name: 'Rename' }))
    const input = screen.getByRole('textbox', { name: 'New name for Kunal – studio mic' })
    await user.clear(input)
    await user.type(input, 'Kunal – desk{Enter}')
    await waitFor(() => expect(onRenamed).toHaveBeenCalledWith(expect.objectContaining({ name: 'Kunal – desk' })))
    expect(fetchFn.mock.calls[0][1]?.method).toBe('PATCH')
    expect(JSON.parse(fetchFn.mock.calls[0][1]?.body as string)).toEqual({ name: 'Kunal – desk' })
  })

  it('menu supports arrow keys and Esc', async () => {
    const user = userEvent.setup()
    renderCard(cloned)
    const more = screen.getByRole('button', { name: 'More actions for Kunal – studio mic' })
    await user.click(more)
    expect(screen.getByRole('menuitem', { name: 'Rename' })).toHaveFocus()
    await user.keyboard('{ArrowDown}')
    expect(screen.getByRole('menuitem', { name: 'Delete voice' })).toHaveFocus()
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('menu')).not.toBeInTheDocument()
    expect(more).toHaveFocus()
  })

  // QA T-10: a hovered .vcard has a transform, so each card is its own stacking context and the open
  // ⋯ menu (z-index 8 inside its card) was painted under the next card, which took the clicks.
  it('lifts the card above its neighbours while its menu is open', async () => {
    const user = userEvent.setup()
    render(
      <ul>
        <VoiceCard voice={cloned} />
        <VoiceCard voice={{ ...cloned, id: '01JF00000000000000000OTHER', name: 'Other' }} />
      </ul>,
    )
    const [first, second] = screen.getAllByRole('listitem')
    expect(first).not.toHaveClass('vcard-menu-open')

    await user.click(within(first).getByRole('button', { name: `More actions for ${cloned.name}` }))
    expect(first).toHaveClass('vcard-menu-open')
    expect(second).not.toHaveClass('vcard-menu-open')

    await user.keyboard('{Escape}')
    expect(first).not.toHaveClass('vcard-menu-open')
  })

  it('stacks a card with an open menu above the other cards (CSS)', () => {
    const rule = /\.vcard-menu-open\{([^}]*)\}/.exec(appCss)
    expect(rule, '.vcard-menu-open rule in app.css').not.toBeNull()
    const z = /z-index:(\d+)/.exec(rule![1])
    expect(Number(z?.[1])).toBeGreaterThan(8)
  })
})

describe('VoiceCard (reference, T-16)', () => {
  const referenceBody = {
    ref_text: 'It is who controls the water in a dry year.',
    start_s: 70.3,
    end_s: 86.1,
    method: 'sentences',
    start_sentence: 0,
    end_sentence: 0,
    sentences: [{ index: 0, start_s: 70.3, end_s: 86.0, text: 'It is who controls the water in a dry year.' }],
  }

  function stubVoiceApi(post: () => Response = () => new Response(JSON.stringify({ ...cloned, status: 'preparing' }), { status: 202 })) {
    const fetchFn = vi.fn((url: string, init?: RequestInit) => {
      if ((init?.method ?? 'GET') === 'POST') return Promise.resolve(post())
      if (url.endsWith('/reference')) return Promise.resolve(new Response(JSON.stringify(referenceBody), { status: 200 }))
      return Promise.resolve(wav())
    })
    vi.stubGlobal('fetch', fetchFn)
    return fetchFn
  }

  it('a ready cloned voice hosts the Reference panel; stock, preparing and failed voices have none', () => {
    const { container, rerender } = renderCard(cloned)
    expect(screen.getByRole('button', { name: /^Reference/ })).toHaveAttribute('aria-expanded', 'false')
    expect(container.querySelector('.vcard')).toHaveClass('has-ref')
    for (const voice of [stock, { ...cloned, status: 'preparing' as const }, { ...cloned, status: 'failed' as const, error: 'No speech.' }]) {
      rerender(
        <ul>
          <VoiceCard voice={voice} />
        </ul>,
      )
      expect(screen.queryByRole('button', { name: /^Reference/ })).not.toBeInTheDocument()
      expect(container.querySelector('.refp')).toBeNull()
      expect(container.querySelector('.vcard')).not.toHaveClass('has-ref')
    }
  })

  it('a preparing voice shows the existing preparing state', () => {
    renderCard({ ...cloned, status: 'preparing', reference_outdated: true })
    expect(screen.getByText('Transcribing the sample on this Mac…')).toBeInTheDocument()
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
  })

  it('shows the outdated hint only when reference_outdated is set', () => {
    const { rerender } = renderCard({ ...cloned, reference_outdated: false })
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
    rerender(
      <ul>
        <VoiceCard voice={cloned} />
      </ul>,
    )
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
    rerender(
      <ul>
        <VoiceCard voice={{ ...cloned, reference_outdated: true }} />
      </ul>,
    )
    const note = screen.getByRole('note')
    expect(note).toHaveTextContent(
      'Prepared with an older version. Prepare again for better quality. It takes about half a minute; your sample isn’t uploaded again.',
    )
    expect(within(note).getByRole('button', { name: 'Prepare again' })).toHaveClass('btn-secondary')
    rerender(
      <ul>
        <VoiceCard voice={stock} />
      </ul>,
    )
    expect(screen.queryByRole('note')).not.toBeInTheDocument()
  })

  it('the hint’s Prepare again posts /prepare and hands the preparing voice to the page', async () => {
    const fetchFn = stubVoiceApi()
    const onRenamed = vi.fn()
    const user = userEvent.setup()
    renderCard({ ...cloned, reference_outdated: true }, { onRenamed })
    await user.click(within(screen.getByRole('note')).getByRole('button', { name: 'Prepare again' }))
    await waitFor(() => expect(onRenamed).toHaveBeenCalledWith(expect.objectContaining({ id: cloned.id, status: 'preparing' })))
    expect(fetchFn.mock.calls.some(([url, init]) => url === `/api/voices/${cloned.id}/prepare` && init?.method === 'POST')).toBe(true)
  })

  it('a re-pick the API refuses shows the card’s error line', async () => {
    stubVoiceApi(
      () =>
        new Response(JSON.stringify({ error: { code: 'voice_busy', message: 'The voice is being prepared.' } }), {
          status: 409,
          headers: { 'Content-Type': 'application/json' },
        }),
    )
    const user = userEvent.setup()
    const { container } = renderCard(cloned)
    await user.click(screen.getByRole('button', { name: /^Reference/ }))
    await user.click(await screen.findByRole('button', { name: 'Prepare again' }))
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Couldn’t prepare the voice again: The voice is being prepared.')
    expect(alert).toHaveClass('vc-note', 'vc-err')
    expect(container.querySelector('.vc-text')).toContainElement(alert)
  })

  it('the reference clip stops a playing preview (one clip at a time)', async () => {
    stubVoiceApi()
    const user = userEvent.setup()
    renderCard(cloned)
    await user.click(screen.getByRole('button', { name: `Preview ${cloned.name}` }))
    await screen.findByRole('button', { name: `Stop preview of ${cloned.name}` })
    const preview = FakeAudio.instances[0]
    await user.click(screen.getByRole('button', { name: /^Reference/ }))
    await user.click(await screen.findByRole('button', { name: 'Play the reference clip' }))
    expect(preview.pause).toHaveBeenCalled()
    expect(screen.getByRole('button', { name: `Preview ${cloned.name}` })).toBeInTheDocument()
    await user.click(screen.getByRole('button', { name: `Preview ${cloned.name}` }))
    await screen.findByRole('button', { name: `Stop preview of ${cloned.name}` })
    expect(screen.getByRole('button', { name: 'Play the reference clip' })).toBeInTheDocument()
    expect(FakeAudio.instances[1].pause).toHaveBeenCalled()
  })

  it('styles the panel with existing tokens only, and stacks it on mobile', () => {
    const start = appCss.indexOf('/* ReferencePanel (T-16)')
    expect(start).toBeGreaterThan(-1)
    const block = appCss.slice(start, appCss.indexOf('@media (prefers-reduced-motion: reduce){.refp-toggle', start))
    const used = new Set([...block.matchAll(/var\((--[a-z0-9-]+)\)/g)].map((m) => m[1]))
    // design-notes "Tokens": the new classes use only these existing tokens
    const allowed = new Set([
      '--surface', '--surface-2', '--surface-3', '--bg', '--hover', '--border', '--border-strong', '--text', '--text-2',
      '--text-3', '--text-4', '--accent', '--accent-soft', '--accent-line', '--accent-ink', '--fail', '--font-data',
      '--fs-xs', '--fs-s', '--fs-m', '--r2', '--r3', '--r-pill', '--ring', '--t-fast',
    ])
    expect(used.size).toBeGreaterThan(10)
    for (const token of used) expect(allowed, token).toContain(token)
    expect(block).toContain('@media (max-width: 640px)')
    expect(block).not.toContain('@container')
  })
})
