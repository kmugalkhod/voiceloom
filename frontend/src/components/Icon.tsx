// An icon from the sprite in index.html (lifted from design/mockup.html).

export type IconName =
  | 'studio' | 'voices' | 'history' | 'play' | 'pause' | 'prev' | 'next' | 'edit' | 'regen' | 'more'
  | 'download' | 'search' | 'plus' | 'trash' | 'close' | 'check' | 'chev' | 'alert' | 'upload' | 'open'
  | 'clock' | 'cloud-off' | 'sliders' | 'rename' | 'sun' | 'moon' | 'lock' | 'file' | 'info' | 'list'

export function Icon({ name, className = 'ic' }: { name: IconName; className?: string }) {
  return (
    <svg className={className} aria-hidden="true">
      <use href={`#i-${name}`} />
    </svg>
  )
}
