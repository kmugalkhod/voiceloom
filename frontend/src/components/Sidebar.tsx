// The app shell's navigation: the desktop sidebar, the mobile brand bar and the mobile tab bar
// (DESIGN.md "Layout", design/mockup.html shell). Links use NavLink, which sets aria-current="page".

import { NavLink, Link } from 'react-router-dom'
import { useHealth, workerView, type WorkerKind } from '../api/useHealth'
import { Icon, type IconName } from './Icon'
import { useTheme } from '../theme'

export const NAV_ITEMS: readonly { to: string; label: string; icon: IconName }[] = [
  { to: '/studio', label: 'Studio', icon: 'studio' },
  { to: '/voices', label: 'Voices', icon: 'voices' },
  { to: '/history', label: 'History', icon: 'history' },
]

export function LogoMark() {
  return (
    <svg className="logo-mark" viewBox="0 0 28 28" aria-hidden="true">
      <rect x="0.75" y="0.75" width="26.5" height="26.5" rx="6" fill="var(--logo-bg)" />
      <g stroke="var(--logo-fg)" strokeWidth="1.5" strokeLinecap="round">
        <path d="M7 6v16M11 6v16M15 6v16M19 6v16" opacity=".42" />
      </g>
      <path
        d="M4.5 14c2.3-5 4.5-5 6.6 0s4.4 5 6.6 0 3.9-4 5.8-1"
        fill="none"
        stroke="var(--accent)"
        strokeWidth="2.2"
        strokeLinecap="round"
      />
    </svg>
  )
}

const DOT_CLASS: Record<WorkerKind, string> = {
  idle: 'dot dot-idle',
  busy: 'dot dot-busy',
  offline: 'dot dot-offline',
  unknown: 'dot dot-busy',
}

/** The worker status card at the sidebar foot. */
export function WorkerStatus() {
  const view = workerView(useHealth())
  return (
    <div className="worker" role="status" aria-live="polite" data-worker={view.kind}>
      <span className={DOT_CLASS[view.kind]} aria-hidden="true" />
      <span className="worker-text">
        <span className="worker-label">{view.label}</span>
        <span className="worker-sub">{view.sub}</span>
      </span>
    </div>
  )
}

/** The compact dot + label in the mobile top bar. */
export function MobileWorkerStatus() {
  const view = workerView(useHealth())
  return (
    <span className="mob-worker" role="status" data-worker={view.kind}>
      <span className={DOT_CLASS[view.kind]} aria-hidden="true" />
      {view.label}
    </span>
  )
}

export function Sidebar() {
  return (
    <aside className="sidebar" aria-label="Main">
      <Link className="brand" to="/studio" aria-label="Voiceloom, go to Studio">
        <LogoMark />
        <span className="brand-word">voiceloom</span>
      </Link>
      <nav aria-label="Primary">
        <ul className="nav">
          {NAV_ITEMS.map((item) => (
            <li key={item.to}>
              <NavLink className="nav-link" to={item.to}>
                <Icon name={item.icon} />
                <span>{item.label}</span>
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
      <div className="sidebar-foot">
        <WorkerStatus />
        <div className="sidebar-meta">
          <p className="local-note">
            <Icon name="lock" className="ic ic-s" />
            Runs on this Mac
          </p>
          <ThemeToggle />
        </div>
      </div>
    </aside>
  )
}

export function MobileBrand() {
  return (
    <div className="mob-brand">
      <LogoMark />
      <span className="brand-word">voiceloom</span>
      <MobileWorkerStatus />
    </div>
  )
}

export function TabBar() {
  return (
    <nav className="tabbar" aria-label="Primary">
      {NAV_ITEMS.map((item) => (
        <NavLink key={item.to} className="tab" to={item.to}>
          <Icon name={item.icon} />
          <span>{item.label}</span>
        </NavLink>
      ))}
    </nav>
  )
}

/** Light theme on/off (DESIGN.md: dark by default). Sets data-theme on <html> and remembers the choice. */
export function ThemeToggle() {
  const [theme, setTheme] = useTheme()
  const light = theme === 'light'
  return (
    <button
      type="button"
      className="ibtn ibtn-s theme-toggle"
      aria-label="Light theme"
      aria-pressed={light}
      title={light ? 'Switch to the dark theme' : 'Switch to the light theme'}
      onClick={() => setTheme(light ? 'dark' : 'light')}
    >
      <Icon name={light ? 'moon' : 'sun'} />
    </button>
  )
}
