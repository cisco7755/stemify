import { useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import {
  Settings, CheckCircle2, XCircle, Cpu, Layers,
  HardDrive, Zap, RefreshCw, ChevronRight
} from 'lucide-react'
import { fetchHealth, fetchModels } from '../api/client'
import type { DemucsModel } from '../types'

function Badge({ ok }: { ok: boolean }) {
  return ok
    ? <span className="flex items-center gap-1 text-xs text-emerald-400"><CheckCircle2 size={13} /> OK</span>
    : <span className="flex items-center gap-1 text-xs text-red-400"><XCircle size={13} /> Missing</span>
}

function DepRow({ name, ok, note }: { name: string; ok: boolean; note?: string }) {
  return (
    <div className="flex items-center justify-between py-3 border-b border-white/5 last:border-0">
      <div>
        <p className="text-sm text-white/70 capitalize">{name}</p>
        {note && <p className="text-xs text-white/30 mt-0.5">{note}</p>}
      </div>
      <Badge ok={ok} />
    </div>
  )
}

export function SettingsPage() {
  const [health, setHealth] = useState<Record<string, unknown> | null>(null)
  const [models, setModels] = useState<DemucsModel[]>([])
  const [checking, setChecking] = useState(false)

  const checkHealth = async () => {
    setChecking(true)
    try {
      const [h, m] = await Promise.all([fetchHealth(), fetchModels()])
      setHealth(h)
      setModels(m)
    } catch {}
    setChecking(false)
  }

  useEffect(() => { checkHealth() }, [])

  const deps: Record<string, boolean> = (health as { dependencies?: Record<string, boolean> })?.dependencies ?? {}
  const methods: Record<string, boolean> = (health as { methods?: Record<string, boolean> })?.methods ?? {}

  const depNotes: Record<string, string> = {
    librosa: 'Audio analysis library',
    numpy: 'Numerical computing',
    soundfile: 'WAV/FLAC I/O',
    scipy: 'Signal processing',
    demucs: 'Facebook neural separator',
    torch: 'PyTorch deep learning',
    torchaudio: 'Audio processing for PyTorch',
    ffmpeg: 'Audio/video conversion',
  }

  return (
    <div className="p-8 max-w-4xl mx-auto">
      <div className="flex items-center justify-between mb-8">
        <div>
          <h1 className="text-2xl font-bold text-white flex items-center gap-3">
            <Settings size={22} className="text-emerald-400" />
            Settings
          </h1>
          <p className="text-sm text-white/40 mt-1">System status, dependencies, and model configuration</p>
        </div>
        <button
          onClick={checkHealth}
          disabled={checking}
          className="flex items-center gap-2 px-4 py-2.5 rounded-xl bg-white/4 border border-white/8 text-sm text-white/60 hover:text-white/80 transition-colors disabled:opacity-40"
        >
          <RefreshCw size={14} className={checking ? 'animate-spin' : ''} />
          Refresh
        </button>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* API Status */}
        <div className="rounded-2xl border border-white/6 bg-white/2 p-6">
          <h2 className="text-sm font-semibold text-white/70 mb-1 flex items-center gap-2">
            <Cpu size={15} className="text-emerald-400" /> API Status
          </h2>
          <p className="text-xs text-white/30 mb-4">Backend service health</p>
          <div className="space-y-2">
            <div className="flex items-center justify-between p-3 rounded-xl bg-white/3 border border-white/6">
              <span className="text-sm text-white/60">FastAPI Backend</span>
              {health
                ? <span className="flex items-center gap-1.5 text-xs text-emerald-400"><span className="w-2 h-2 rounded-full bg-emerald-400 animate-pulse" />Online</span>
                : <span className="text-xs text-white/30 animate-pulse">Checking…</span>
              }
            </div>
            <div className="flex items-center justify-between p-3 rounded-xl bg-white/3 border border-white/6">
              <span className="text-sm text-white/60">Optimized method</span>
              {health ? <Badge ok={methods.optimized ?? false} /> : <span className="text-xs text-white/30">…</span>}
            </div>
            <div className="flex items-center justify-between p-3 rounded-xl bg-white/3 border border-white/6">
              <span className="text-sm text-white/60">Demucs method</span>
              {health ? <Badge ok={methods.demucs ?? false} /> : <span className="text-xs text-white/30">…</span>}
            </div>
          </div>
        </div>

        {/* Dependencies */}
        <div className="rounded-2xl border border-white/6 bg-white/2 p-6">
          <h2 className="text-sm font-semibold text-white/70 mb-1 flex items-center gap-2">
            <Layers size={15} className="text-violet-400" /> Dependencies
          </h2>
          <p className="text-xs text-white/30 mb-4">Python packages and system tools</p>
          {Object.keys(deps).length === 0 ? (
            <div className="space-y-3">
              {['librosa','numpy','soundfile','scipy','demucs','torch','ffmpeg'].map(k => (
                <div key={k} className="flex items-center justify-between py-2 border-b border-white/5 last:border-0">
                  <div className="h-3 w-20 bg-white/8 rounded animate-pulse" />
                  <div className="h-3 w-10 bg-white/8 rounded animate-pulse" />
                </div>
              ))}
            </div>
          ) : (
            Object.entries(deps).map(([k, v]) => (
              <DepRow key={k} name={k} ok={v as boolean} note={depNotes[k]} />
            ))
          )}
        </div>

        {/* Available models */}
        <div className="lg:col-span-2 rounded-2xl border border-white/6 bg-white/2 p-6">
          <h2 className="text-sm font-semibold text-white/70 mb-1 flex items-center gap-2">
            <Zap size={15} className="text-amber-400" /> Separation Models
          </h2>
          <p className="text-xs text-white/30 mb-4">Neural network models available for stem extraction</p>
          {models.length === 0 ? (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {[1,2,3,4].map(i => (
                <div key={i} className="h-20 rounded-xl bg-white/3 animate-pulse" />
              ))}
            </div>
          ) : (
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {models.map(m => (
                <motion.div
                  key={m.id}
                  initial={{ opacity: 0 }}
                  animate={{ opacity: 1 }}
                  className={`p-4 rounded-xl border transition-colors ${
                    m.id === 'htdemucs_6s'
                      ? 'border-indigo-500/30 bg-indigo-500/8'
                      : 'border-white/6 bg-white/2 hover:border-white/12'
                  }`}
                >
                  <div className="flex items-start justify-between mb-2">
                    <p className="text-sm font-semibold text-white/80">{m.name}</p>
                    {m.id === 'htdemucs_6s' && (
                      <span className="text-[10px] px-2 py-0.5 rounded-full bg-indigo-500/20 text-indigo-400 font-medium">Default</span>
                    )}
                  </div>
                  <p className="text-xs text-white/40 mb-3">{m.description}</p>
                  <div className="flex items-center gap-2">
                    <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${
                      m.quality === 'Very High' ? 'bg-emerald-500/15 text-emerald-400' :
                      m.quality === 'High'      ? 'bg-blue-500/15 text-blue-400' :
                                                  'bg-white/8 text-white/40'
                    }`}>{m.quality}</span>
                    <span className={`text-xs px-2 py-0.5 rounded-full font-medium ${
                      m.speed === 'Fast'   ? 'bg-amber-500/15 text-amber-400' :
                      m.speed === 'Medium' ? 'bg-blue-500/15 text-blue-400' :
                                             'bg-white/8 text-white/40'
                    }`}>{m.speed}</span>
                    <span className="text-xs text-white/25">{m.stems.length} stems</span>
                  </div>
                </motion.div>
              ))}
            </div>
          )}
        </div>

        {/* Storage info */}
        <div className="lg:col-span-2 rounded-2xl border border-white/6 bg-white/2 p-6">
          <h2 className="text-sm font-semibold text-white/70 mb-1 flex items-center gap-2">
            <HardDrive size={15} className="text-blue-400" /> Storage
          </h2>
          <p className="text-xs text-white/30 mb-4">Job outputs are stored in the system temp directory</p>
          <div className="p-4 rounded-xl bg-white/3 border border-white/6">
            <div className="flex items-center justify-between">
              <div>
                <p className="text-sm text-white/60">Output location</p>
                <p className="text-xs text-white/30 mt-0.5 font-mono">/tmp/music_separator_jobs/</p>
              </div>
              <ChevronRight size={16} className="text-white/20" />
            </div>
          </div>
          <p className="text-xs text-white/20 mt-3">
            Jobs and their stems are kept in memory until the server restarts. Deleting a job removes its files.
          </p>
        </div>
      </div>
    </div>
  )
}
