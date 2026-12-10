import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it } from 'vitest'
import type { Voice } from '../api/types'
import { GENERATE_HINT, ScriptEditor, generateBlock, scriptLength } from './ScriptEditor'

const heart: Voice = {
  id: 'kokoro:af_heart',
  name: 'Heart',
  kind: 'stock',
  engine: 'kokoro',
  language: 'en-us',
  status: 'ready',
}

function Harness({ initial = '', limit }: { initial?: string; limit?: number }) {
  const [title, setTitle] = useState('')
  const [text, setText] = useState(initial)
  return <ScriptEditor title={title} text={text} onTitleChange={setTitle} onTextChange={setText} limit={limit} />
}

describe('ScriptEditor', () => {
  it('counts characters as you type', async () => {
    render(<Harness />)
    const counter = screen.getByText('/ 20,000', { exact: false })
    expect(counter).toHaveTextContent('0 / 20,000')
    await userEvent.type(screen.getByRole('textbox', { name: 'Script' }), 'Hello there.')
    expect(counter).toHaveTextContent('12 / 20,000')
    expect(screen.getByRole('textbox', { name: 'Script' })).toHaveAccessibleDescription('12 / 20,000')
  })

  it('marks the editor and counter when over the limit', async () => {
    render(<Harness initial="abcd" limit={5} />)
    const script = screen.getByRole('textbox', { name: 'Script' })
    expect(script).not.toHaveAttribute('aria-invalid')
    await userEvent.type(script, 'ef')
    expect(script).toHaveAttribute('aria-invalid', 'true')
    expect(screen.getByText('/ 5', { exact: false })).toHaveClass('counter-over')
    expect(script.closest('.editor-wrap')).toHaveClass('is-over')
  })

  it('has a labelled, optional title', async () => {
    render(<Harness />)
    const title = screen.getByRole('textbox', { name: 'Title' })
    expect(title).toHaveAttribute('placeholder', 'Untitled narration')
    await userEvent.type(title, 'Episode 1')
    expect(title).toHaveValue('Episode 1')
  })

  it('counts code points like the API', () => {
    expect(scriptLength('a😀b')).toBe(3)
  })
})

describe('generateBlock (the Generate button states)', () => {
  it('is disabled for an empty or blank script', () => {
    expect(generateBlock({ text: '   ', voice: heart, workerOffline: false })).toEqual({
      disabled: true,
      reason: 'Paste or write a script to generate.',
      error: false,
    })
  })

  it('is disabled over the limit, with the red reason', () => {
    const b = generateBlock({ text: 'x'.repeat(21420), voice: heart, workerOffline: true })
    expect(b.disabled).toBe(true)
    expect(b.error).toBe(true)
    expect(b.reason).toBe(
      'The script is 1,420 characters over the 20,000 limit. Shorten it or split it into two narrations.',
    )
  })

  it('allows exactly the limit', () => {
    expect(generateBlock({ text: 'x'.repeat(20000), voice: heart, workerOffline: false }).disabled).toBe(false)
  })

  it('is disabled without a ready voice', () => {
    expect(generateBlock({ text: 'Hi.', voice: null, workerOffline: false }).reason).toBe('Pick a voice.')
    const preparing: Voice = { ...heart, kind: 'cloned', status: 'preparing' }
    expect(generateBlock({ text: 'Hi.', voice: preparing, workerOffline: false }).disabled).toBe(true)
  })

  it('is disabled while the worker is offline', () => {
    const b = generateBlock({ text: 'Hi.', voice: heart, workerOffline: true })
    expect(b.disabled).toBe(true)
    expect(b.reason).toMatch(/worker isn’t running/)
  })

  it('is enabled with a script, a ready voice and a worker', () => {
    expect(generateBlock({ text: 'Hi.', voice: heart, workerOffline: false })).toEqual({
      disabled: false,
      reason: GENERATE_HINT,
      error: false,
    })
  })
})
