import { Navigate, Route, Routes } from 'react-router-dom'
import Layout from './components/Layout'
import Overview from './pages/Overview'
import AiUsage from './pages/AiUsage'
import Claude from './pages/Claude'
import Fable from './pages/Fable'
import Models from './pages/Models'
import Limits from './pages/Limits'
import Live from './pages/Live'
import { Projects, ProjectDetail } from './pages/Projects'
import { Sessions, SessionDetail } from './pages/Sessions'
import Laptop from './pages/Laptop'
import Cpu from './pages/Cpu'
import Thermals from './pages/Thermals'
import Memory from './pages/Memory'
import Storage from './pages/Storage'
import Gpu from './pages/Gpu'
import Network from './pages/Network'
import Processes from './pages/Processes'
import Analytics from './pages/Analytics'
import Alerts from './pages/Alerts'
import Settings from './pages/Settings'
import Phones from './pages/Phones'
import { useModules } from './hooks'
import { EmptyState } from './components/States'

export default function App() {
  const mods = useModules()
  const claudeOn = mods.data?.claude !== false
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={claudeOn ? <Overview /> : <Navigate to="/laptop" replace />} />
        <Route path="ai-usage" element={<AiUsage />} />
        <Route path="claude" element={<Claude />} />
        <Route path="fable" element={<Fable />} />
        <Route path="models" element={<Models />} />
        <Route path="limits" element={<Limits />} />
        <Route path="live" element={<Live />} />
        <Route path="projects" element={<Projects />} />
        <Route path="projects/:id" element={<ProjectDetail />} />
        <Route path="sessions" element={<Sessions />} />
        <Route path="sessions/:sid" element={<SessionDetail />} />
        <Route path="laptop" element={<Laptop />} />
        <Route path="cpu" element={<Cpu />} />
        <Route path="thermals" element={<Thermals />} />
        <Route path="memory" element={<Memory />} />
        <Route path="storage" element={<Storage />} />
        <Route path="gpu" element={<Gpu />} />
        <Route path="network" element={<Network />} />
        <Route path="processes" element={<Processes />} />
        <Route path="analytics" element={<Analytics />} />
        <Route path="alerts" element={<Alerts />} />
        <Route path="phones" element={<Phones />} />
        <Route path="settings" element={<Settings />} />
        <Route path="*" element={<EmptyState title="Page not found" />} />
      </Route>
    </Routes>
  )
}
