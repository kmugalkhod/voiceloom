import { afterEach, describe, expect, it, vi } from 'vitest'
import {
  ApiError,
  createGeneration,
  createVoice,
  deleteSegment,
  editSegment,
  fetchVoicePreview,
  getHealth,
  getReference,
  insertSegment,
  listGenerations,
  prepareVoice,
  referenceAudioUrl,
  segmentAudioUrl,
  setReferenceStart,
} from './client'

function jsonResponse(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

function mockFetch(res: Response | (() => Promise<Response>)) {
  const fn = vi.fn(typeof res === 'function' ? res : () => Promise.resolve(res))
  vi.stubGlobal('fetch', fn)
  return fn
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('api client errors', () => {
  it('throws a typed ApiError with code and message on a non-2xx response', async () => {
    mockFetch(
      jsonResponse(409, {
        error: { code: 'export_not_ready', message: 'Segments 2 and 4 are not ready.', details: { not_ready: [2, 4] } },
      }),
    )
    const err = await getHealth().catch((e: unknown) => e)
    expect(err).toBeInstanceOf(ApiError)
    expect(err).toMatchObject({
      status: 409,
      code: 'export_not_ready',
      message: 'Segments 2 and 4 are not ready.',
      details: { not_ready: [2, 4] },
    })
  })

  it('falls back to http_error when the error body is not the shared shape', async () => {
    mockFetch(new Response('Bad Gateway', { status: 502, statusText: 'Bad Gateway' }))
    await expect(getHealth()).rejects.toMatchObject({ status: 502, code: 'http_error', message: 'Bad Gateway' })
  })

  it('turns a network failure into a network_error ApiError', async () => {
    mockFetch(() => Promise.reject(new TypeError('Failed to fetch')))
    await expect(getHealth()).rejects.toMatchObject({ status: 0, code: 'network_error' })
  })
})

describe('api client requests', () => {
  it('posts JSON to create a generation and returns the parsed body', async () => {
    const fetchFn = mockFetch(jsonResponse(201, { id: 'G1', segments: [] }))
    const out = await createGeneration({ text: 'Hi.', voice_id: 'kokoro:af_heart', settings: { speed: 1.1 } })
    expect(out).toEqual({ id: 'G1', segments: [] })
    const [url, init] = fetchFn.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('/api/generations')
    expect(init.method).toBe('POST')
    expect((init.headers as Record<string, string>)['Content-Type']).toBe('application/json')
    expect(JSON.parse(init.body as string)).toEqual({
      text: 'Hi.',
      voice_id: 'kokoro:af_heart',
      settings: { speed: 1.1 },
    })
  })

  it('sends PATCH, insert and DELETE to the segment endpoints', async () => {
    const fetchFn = mockFetch(() => Promise.resolve(jsonResponse(200, {})))
    await editSegment('G1', 'S1', 'New text.')
    await insertSegment('G1', 'Inserted.', 'S1')
    fetchFn.mockResolvedValueOnce(new Response(null, { status: 204 }))
    await expect(deleteSegment('G1', 'S1')).resolves.toBeUndefined()
    const calls = fetchFn.mock.calls as unknown as [string, RequestInit][]
    expect(calls.map(([u, i]) => `${i.method} ${u}`)).toEqual([
      'PATCH /api/generations/G1/segments/S1',
      'POST /api/generations/G1/segments',
      'DELETE /api/generations/G1/segments/S1',
    ])
    expect(JSON.parse(calls[1][1].body as string)).toEqual({ text: 'Inserted.', after_id: 'S1' })
  })

  it('builds the history query string', async () => {
    const fetchFn = mockFetch(jsonResponse(200, { items: [], page: 2, page_size: 50, total: 0 }))
    await listGenerations({ page: 2, q: 'night sky' })
    expect((fetchFn.mock.calls[0] as unknown as [string])[0]).toBe('/api/generations?page=2&q=night+sky')
  })

  it('uploads a voice as multipart without forcing a content type', async () => {
    const fetchFn = mockFetch(jsonResponse(202, { id: 'V1', status: 'preparing' }))
    await createVoice({ file: new Blob(['x']), name: 'Me', consent: true, filename: 'me.wav' })
    const init = (fetchFn.mock.calls[0] as unknown as [string, RequestInit])[1]
    expect(init.body).toBeInstanceOf(FormData)
    const form = init.body as FormData
    expect(form.get('name')).toBe('Me')
    expect(form.get('consent')).toBe('true')
    expect((init.headers as Record<string, string>)['Content-Type']).toBeUndefined()
  })

  it('reports a pending voice preview on 202', async () => {
    mockFetch(new Response(null, { status: 202 }))
    await expect(fetchVoicePreview('V1')).resolves.toEqual({ state: 'pending' })
  })

  it('adds the take to the segment audio URL', () => {
    expect(segmentAudioUrl('S1', 3)).toBe('/api/segments/S1/audio?take=3')
  })
  it('calls the reference endpoints with the right method, path and body', async () => {
    const reference = {
      ref_text: 'Hi.',
      start_s: 1,
      end_s: 14,
      method: 'sentences',
      start_sentence: 0,
      end_sentence: 2,
      sentences: [],
    }
    const fetchFn = mockFetch(() => Promise.resolve(jsonResponse(202, { id: 'V/1', status: 'preparing' })))
    await expect(prepareVoice('V/1')).resolves.toEqual({ id: 'V/1', status: 'preparing' })
    await setReferenceStart('V/1', 3)
    fetchFn.mockResolvedValueOnce(jsonResponse(200, reference))
    await expect(getReference('V/1')).resolves.toEqual(reference)
    const calls = fetchFn.mock.calls as unknown as [string, RequestInit][]
    expect(calls.map(([u, i]) => `${i.method} ${u}`)).toEqual([
      'POST /api/voices/V%2F1/prepare',
      'POST /api/voices/V%2F1/reference',
      'GET /api/voices/V%2F1/reference',
    ])
    expect(calls[0][1].body).toBeUndefined()
    expect(JSON.parse(calls[1][1].body as string)).toEqual({ start_sentence: 3 })
    expect(referenceAudioUrl('V1')).toBe('/api/voices/V1/reference/audio')
  })
})
