import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import type { Health } from '../api/types'
import { ConfirmDialog } from './ConfirmDialog'
import { EmptyState } from './EmptyState'
import { StatusChip, type ChipStatus } from './StatusChip'
import { WorkerBanner } from './WorkerBanner'

describe('StatusChip', () => {
  const cases: [ChipStatus, string][] = [
    ['queued', 'Queued'],
    ['generating', 'Generating'],
    ['preparing', 'Preparing'],
    ['done', 'Done'],
    ['ready', 'Ready'],
    ['failed', 'Failed'],
    ['partial', 'Partial'],
    ['cancelled', 'Cancelled'],
  ]

  it.each(cases)('renders %s with a word and an icon mark, not colour alone', (status, word) => {
    const { container } = render(<StatusChip status={status} />)
    const chip = container.querySelector('.chip')
    expect(chip).toHaveTextContent(word)
    expect(chip?.querySelector('[aria-hidden="true"]')).not.toBeNull()
  })

  it('shows the duration in mono for done', () => {
    const { container } = render(<StatusChip status="done" durationS={4.2} />)
    expect(container.querySelector('.chip-extra')).toHaveTextContent('4.2 s')
  })
})

describe('EmptyState', () => {
  it('renders the title, sentence and action', () => {
    render(
      <EmptyState icon="history" title="No narrations yet" action={<button type="button">Go to Studio</button>}>
        Your generations land here.
      </EmptyState>,
    )
    expect(screen.getByRole('heading', { name: 'No narrations yet' })).toBeInTheDocument()
    expect(screen.getByText('Your generations land here.')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Go to Studio' })).toBeInTheDocument()
  })

  it('has an inline dashed variant', () => {
    const { container } = render(<EmptyState icon="voices" title="No voices of your own yet" inline />)
    expect(container.firstChild).toHaveClass('empty', 'empty-inline')
  })
})

function health(worker: Partial<Health['worker']>, rest: Partial<Health> = {}): Health {
  return {
    api: 'ok',
    version: '0.1.0',
    worker: { alive: true, status: 'online', last_seen: null, state: 'idle', current_job_id: null, ...worker },
    loaded_engine: null,
    queue_depth: 0,
    disk_free_gb: 100,
    disk_low: false,
    ...rest,
  }
}

describe('WorkerBanner', () => {
  it('shows the offline copy when the worker is not alive', () => {
    render(<WorkerBanner health={health({ alive: false, state: null })} unreachable={false} checked />)
    expect(screen.getByRole('alert')).toHaveTextContent(
      'The worker isn’t running. New jobs wait in the queue and start when it’s back. Stop Voiceloom with Ctrl+C and run ./start.sh again.',
    )
  })

  it('shows the offline copy when the API is unreachable', () => {
    render(<WorkerBanner health={null} unreachable checked />)
    expect(screen.getByRole('alert')).toHaveTextContent('The worker isn’t running.')
  })

  it('shows the downloading copy and a meter', () => {
    render(<WorkerBanner health={health({ state: 'downloading' })} unreachable={false} checked model="Qwen3-TTS" progress={62} />)
    expect(screen.getByRole('status')).toHaveTextContent('Downloading Qwen3-TTS… this happens once.')
    expect(screen.getByRole('progressbar', { name: 'Model download' })).toHaveAttribute('aria-valuenow', '62')
  })

  it('shows the low-disk copy', () => {
    render(<WorkerBanner health={health({}, { disk_low: true, disk_free_gb: 1.4 })} unreachable={false} checked />)
    expect(screen.getByRole('status')).toHaveTextContent('1.4 GB free on this disk. Voiceloom needs at least 2 GB')
  })

  it('renders nothing when the worker is ready, or before the first health check', () => {
    const { container, rerender } = render(<WorkerBanner health={health({})} unreachable={false} checked />)
    expect(container).toBeEmptyDOMElement()
    rerender(<WorkerBanner health={null} unreachable={false} checked={false} />)
    expect(container).toBeEmptyDOMElement()
  })
})

function DialogHarness({ onConfirm }: { onConfirm: () => void }) {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        Delete voice…
      </button>
      <button type="button">Outside</button>
      <ConfirmDialog
        open={open}
        title="Delete “Kunal – studio mic”?"
        confirmLabel="Delete voice"
        onConfirm={() => {
          onConfirm()
          setOpen(false)
        }}
        onCancel={() => setOpen(false)}
      >
        This removes the sample and its prepared files from this Mac.
      </ConfirmDialog>
    </>
  )
}

describe('ConfirmDialog', () => {
  it('is an accessible alertdialog with initial focus on Cancel', async () => {
    const user = userEvent.setup()
    render(<DialogHarness onConfirm={vi.fn()} />)
    await user.click(screen.getByRole('button', { name: 'Delete voice…' }))
    const dialog = screen.getByRole('alertdialog', { name: 'Delete “Kunal – studio mic”?' })
    expect(dialog).toHaveAttribute('aria-modal', 'true')
    expect(dialog).toHaveAccessibleDescription('This removes the sample and its prepared files from this Mac.')
    expect(screen.getByRole('button', { name: 'Cancel' })).toHaveFocus()
  })

  it('traps focus: Tab and Shift+Tab stay inside the dialog', async () => {
    const user = userEvent.setup()
    render(<DialogHarness onConfirm={vi.fn()} />)
    await user.click(screen.getByRole('button', { name: 'Delete voice…' }))
    const cancel = screen.getByRole('button', { name: 'Cancel' })
    const confirm = screen.getByRole('button', { name: 'Delete voice' })
    await user.tab()
    expect(confirm).toHaveFocus()
    await user.tab()
    expect(cancel).toHaveFocus()
    await user.tab({ shift: true })
    expect(confirm).toHaveFocus()
    expect(screen.getByRole('button', { name: 'Outside' })).not.toHaveFocus()
  })

  it('closes on Esc without confirming, and returns focus to the opener', async () => {
    const user = userEvent.setup()
    const onConfirm = vi.fn()
    render(<DialogHarness onConfirm={onConfirm} />)
    const opener = screen.getByRole('button', { name: 'Delete voice…' })
    await user.click(opener)
    await user.keyboard('{Escape}')
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
    expect(onConfirm).not.toHaveBeenCalled()
    expect(opener).toHaveFocus()
  })

  it('calls onConfirm only from the danger button', async () => {
    const user = userEvent.setup()
    const onConfirm = vi.fn()
    render(<DialogHarness onConfirm={onConfirm} />)
    await user.click(screen.getByRole('button', { name: 'Delete voice…' }))
    await user.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(onConfirm).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Delete voice…' }))
    await user.click(screen.getByRole('button', { name: 'Delete voice' }))
    expect(onConfirm).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('alertdialog')).not.toBeInTheDocument()
  })
})
