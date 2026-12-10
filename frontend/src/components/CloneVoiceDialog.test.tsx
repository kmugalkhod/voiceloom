import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { CloneVoiceDialog } from './CloneVoiceDialog'

function audioFile(name = 'kunal-desk-sample.m4a', bytes = 3_100_000) {
  return new File([new Uint8Array(bytes)], name, { type: 'audio/mp4' })
}

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function setup(durationS: number | null = 42, props: Partial<Parameters<typeof CloneVoiceDialog>[0]> = {}) {
  const onCreated = vi.fn()
  const onClose = vi.fn()
  const user = userEvent.setup()
  render(
    <CloneVoiceDialog
      open
      onClose={onClose}
      onCreated={onCreated}
      measureDuration={() => Promise.resolve(durationS)}
      licence="Cloning runs Qwen3-TTS 1.7B Base (Apache-2.0); transcription runs Whisper large-v3-turbo (MIT). Both run locally."
      {...props}
    />,
  )
  const submit = () => screen.getByRole('button', { name: 'Clone voice' })
  const upload = (file = audioFile()) => user.upload(screen.getByLabelText('Audio sample'), file)
  const consent = () => screen.getByRole('checkbox', { name: 'This is my voice or I have permission to use it.' })
  return { user, onCreated, onClose, submit, upload, consent }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('CloneVoiceDialog', () => {
  it('is a labelled dialog that shows the length hint before a file is chosen', () => {
    setup()
    expect(screen.getByRole('dialog', { name: 'Clone a voice' })).toBeInTheDocument()
    expect(screen.getByText('WAV, MP3, M4A, FLAC, OGG or WebM · up to 20 MB · 10–90 s')).toBeInTheDocument()
    expect(screen.getByText('Length is checked as soon as you pick a file.')).toBeInTheDocument()
    expect(screen.getByText(/Qwen3-TTS 1.7B Base \(Apache-2.0\)/)).toBeInTheDocument()
  })

  it('keeps Clone voice disabled without consent, even with a valid file and a name', async () => {
    const { submit, upload, consent, user } = setup(42)
    expect(submit()).toBeDisabled()
    await upload()
    expect(await screen.findByText('42 s, in the recommended range.')).toBeInTheDocument()
    expect(screen.getByRole('textbox', { name: 'Name' })).toHaveValue('kunal-desk-sample')
    expect(submit()).toBeDisabled()
    expect(screen.getByText('Tick this to clone the voice.')).toBeInTheDocument()
    await user.click(consent())
    expect(submit()).toBeEnabled()
    await user.click(consent())
    expect(submit()).toBeDisabled()
  })

  it('shows the length hint for an acceptable but not ideal sample', async () => {
    const { upload } = setup(71)
    await upload(audioFile('old-interview.ogg'))
    expect(await screen.findByText('71 s works. 30–60 s gives the best likeness.')).toBeInTheDocument()
  })

  it('blocks a sample that is too short on the client', async () => {
    const { upload, user, consent, submit } = setup(6)
    await upload(audioFile('voice-memo-0412.m4a', 400_000))
    expect(await screen.findByText('6 s is too short. Accepted: 10–90 s.')).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('Too short: this sample is 6 s. Use 10–90 s of clear speech; 30–60 s works best.')
    await user.click(consent())
    expect(submit()).toBeDisabled()
  })

  it('blocks a file over 20 MB on the client', async () => {
    const { upload } = setup(42)
    await upload(audioFile('huge.wav', 21_000_000))
    expect(await screen.findByRole('alert')).toHaveTextContent('This file is over 20 MB.')
  })

  it('posts the sample and reports the preparing voice', async () => {
    const fetchFn = vi.fn((_url: string, _init?: RequestInit) => {
      void _url
      void _init
      return Promise.resolve(json(202, { id: 'V1', name: 'Kunal – desk', kind: 'cloned', status: 'preparing' }))
    })
    vi.stubGlobal('fetch', fetchFn)
    const { upload, user, consent, submit, onCreated, onClose } = setup(42)
    await upload()
    await screen.findByText('42 s, in the recommended range.')
    await user.clear(screen.getByRole('textbox', { name: 'Name' }))
    await user.type(screen.getByRole('textbox', { name: 'Name' }), 'Kunal – desk')
    await user.click(consent())
    await user.click(submit())
    await waitFor(() => expect(onCreated).toHaveBeenCalledWith(expect.objectContaining({ id: 'V1', status: 'preparing' })))
    expect(onClose).toHaveBeenCalled()
    const [url, init] = fetchFn.mock.calls[0]
    expect(url).toBe('/api/voices')
    const form = init?.body as FormData
    expect(form.get('name')).toBe('Kunal – desk')
    expect(form.get('consent')).toBe('true')
    expect((form.get('file') as File).name).toBe('kunal-desk-sample.m4a')
    expect(form.get('transcript')).toBeNull()
  })

  it('renders the server 422 message inline and keeps the dialog open', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(json(422, { error: { code: 'silent', message: 'The sample is mostly silence.' } }))),
    )
    const { upload, user, consent, submit, onCreated } = setup(71)
    await upload(audioFile('old-interview.ogg'))
    await screen.findByText('71 s works. 30–60 s gives the best likeness.')
    await user.click(consent())
    await user.click(submit())
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('Voiceloom couldn’t use this sample: it is mostly silence.')
    expect(alert).toHaveTextContent('Pick a recording where you speak for at least 10 s, with little background noise.')
    expect(onCreated).not.toHaveBeenCalled()
    expect(screen.getByRole('dialog', { name: 'Clone a voice' })).toBeInTheDocument()
  })

  it('renders a not_audio rejection from the server', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(json(422, { error: { code: 'not_audio', message: 'Not audio.' } }))),
    )
    const { upload, user, consent, submit } = setup(null)
    // Text saved with an audio name: the browser can't measure it and only the server can reject it.
    await upload(new File(['hello'], 'notes.wav', { type: 'audio/wav' }))
    await screen.findByText('This browser can’t read the length; Voiceloom checks it on upload.')
    await user.click(consent())
    await user.click(submit())
    const alert = await screen.findByRole('alert')
    expect(alert).toHaveTextContent('This file isn’t audio we can read.')
    expect(alert).toHaveTextContent('Use WAV, MP3, M4A, FLAC, OGG or WebM.')
  })

  it('closes on Esc and from the Close button', async () => {
    const { user, onClose } = setup()
    await user.keyboard('{Escape}')
    expect(onClose).toHaveBeenCalledTimes(1)
    await user.click(screen.getByRole('button', { name: 'Close' }))
    expect(onClose).toHaveBeenCalledTimes(2)
  })
})
