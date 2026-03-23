import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom'
import { Layout } from './layout/Layout'
import { DashboardPage } from './pages/DashboardPage'
import { SeparatorPage } from './pages/SeparatorPage'
import { LibraryPage } from './pages/LibraryPage'
import { AnalysisPage } from './pages/AnalysisPage'
import { SettingsPage } from './pages/SettingsPage'

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route element={<Layout />}>
          <Route path="/"                  element={<DashboardPage />} />
          <Route path="/separator"         element={<SeparatorPage />} />
          <Route path="/library"           element={<LibraryPage />} />
          <Route path="/analysis"          element={<AnalysisPage />} />
          <Route path="/analysis/:jobId"   element={<AnalysisPage />} />
          <Route path="/settings"          element={<SettingsPage />} />
          <Route path="*"                  element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </BrowserRouter>
  )
}
