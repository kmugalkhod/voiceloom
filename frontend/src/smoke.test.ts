import { describe, expect, it } from 'vitest'

describe('test tooling', () => {
  it('runs in jsdom with jest-dom matchers', () => {
    const el = document.createElement('div')
    el.textContent = 'Voiceloom'
    document.body.append(el)
    expect(el).toBeInTheDocument()
    expect(el).toHaveTextContent('Voiceloom')
  })
})
