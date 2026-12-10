// Routes and the app shell layout (DESIGN.md "Layout"): sidebar, top bar with breadcrumbs, the worker
// banner, the page, and the mobile tab bar.

import { BrowserRouter, Link, Navigate, Outlet, Route, Routes, useMatch } from 'react-router-dom'
import { HealthProvider, useHealth } from './api/useHealth'
import { MobileBrand, Sidebar, TabBar } from './components/Sidebar'
import { WorkerBanner } from './components/WorkerBanner'
import { HistoryPage } from './pages/HistoryPage'
import { StudioPage } from './pages/StudioPage'
import { VoicesPage } from './pages/VoicesPage'

function Breadcrumbs() {
  const narration = useMatch('/studio/:id')
  const studio = useMatch('/studio')
  const voices = useMatch('/voices')
  const history = useMatch('/history')
  let crumbs: { label: string; to?: string }[] = []
  if (narration) crumbs = [{ label: 'Studio', to: '/studio' }, { label: 'Narration' }]
  else if (studio) crumbs = [{ label: 'Studio', to: '/studio' }, { label: 'New narration' }]
  else if (voices) crumbs = [{ label: 'Voices' }]
  else if (history) crumbs = [{ label: 'History' }]
  return (
    <nav className="crumbs" aria-label="Breadcrumb">
      <ol>
        {crumbs.map((c, i) => (
          <li key={c.label}>
            {i === crumbs.length - 1 ? <span aria-current="page">{c.label}</span> : <Link to={c.to ?? '/'}>{c.label}</Link>}
          </li>
        ))}
      </ol>
    </nav>
  )
}

function ShellBanner() {
  return <WorkerBanner {...useHealth()} />
}

export function Layout() {
  return (
    <div className="app">
      <Sidebar />
      <div className="main">
        <header className="topbar">
          <MobileBrand />
          <Breadcrumbs />
          <div className="topbar-actions" />
        </header>
        <ShellBanner />
        <main className="content">
          <Outlet />
        </main>
      </div>
      <TabBar />
    </div>
  )
}

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Navigate to="/studio" replace />} />
        <Route path="studio" element={<StudioPage />} />
        <Route path="studio/:id" element={<StudioPage />} />
        <Route path="voices" element={<VoicesPage />} />
        <Route path="history" element={<HistoryPage />} />
        <Route path="*" element={<Navigate to="/studio" replace />} />
      </Route>
    </Routes>
  )
}

export default function App() {
  return (
    <HealthProvider>
      <BrowserRouter>
        <AppRoutes />
      </BrowserRouter>
    </HealthProvider>
  )
}
