// An empty state: an icon tile, a title, one sentence and one action (DESIGN.md "EmptyState").
// `inline` is the dashed card variant used inside a page section.

import type { ReactNode } from 'react'
import { Icon, type IconName } from './Icon'

export interface EmptyStateProps {
  icon: IconName
  title: string
  children?: ReactNode
  action?: ReactNode
  inline?: boolean
  /** Heading level for the title; defaults to h2. */
  as?: 'h2' | 'h3'
}

export function EmptyState({ icon, title, children, action, inline = false, as: Heading = 'h2' }: EmptyStateProps) {
  return (
    <div className={inline ? 'empty empty-inline' : 'empty'}>
      <span className="empty-ic">
        <Icon name={icon} />
      </span>
      <Heading>{title}</Heading>
      {children && <p>{children}</p>}
      {action}
    </div>
  )
}
