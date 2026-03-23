import { useState, useEffect } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { Wand2, Activity, CheckCircle2, AlertCircle, Layers } from 'lucide-react'
import toast, { Toaster } from 'react-hot-toast'
import { UploadZone } from './UploadZone'
import { JobCard } from './JobCard'
import { useJobs } from '../hooks/useJobs'
import { useUpload } from '../hooks/useUpload'
import { fetchModels } from '../api/client'
import type { DemucsModel, Job } from '../types'

function StatCard({ label, value, color }: { label: string; value: number; color: string }) {
  return (
    <div className="flex-1 glass rounded-xl px-4 py-3 min-w-0">
      <p className={`text-2xl font-bold ${color}`}>{value}</p>
      <p className="text-xs text-white/35 mt-0.5">{label}</p>
    </div>
  )
}

export function Dashboard() {
  const { jobs, addJob, removeJob } = useJobs()
  const [method, setMethod] = useState('optimized')
  const [demucsModel, setDemucsModel] = useState('htdemucs')
  const [models, setModels] = useState<DemucsModel[]>([])

  useEffect(() => {
    fetchModels().then(setModels).catch(() => {})
  }, [])

  const { upload, uploading, error } = useUpload({
    method,
    demucsModel,
    onJobCreated: (job: Job) => {
      addJob(job)
      toast.success(`Started: ${job.filename}`, {
        style: { background: '#1a1a28', color: '#e2e2f0', border: '1px solid rgba(255,255,255,0.08)' },
      })
    },
  })

  const handleDelete = async (id: string) => {
    await removeJob(id)
    toast.success('Job deleted', {
      style: { background: '#1a1a28', color: '#e2e2f0', border: '1px solid rgba(255,255,255,0.08)' },
    })
  }

  const stats = {
    total: jobs.length,
    processing: jobs.filter(j => j.status === 'processing' || j.status === 'queued').length,
    completed: jobs.filter(j => j.status === 'completed').length,
    failed: jobs.filter(j => j.status === 'failed').length,
  }

  return (
    <div className="min-h-screen grid-lines">
      <Toaster position="top-right" />

      {/* Top bar */}
      <header className="sticky top-0 z-30 border-b border-white/6 bg-[#09090e]/80 backdrop-blur-xl">
        <div className="max-w-6xl mx-auto px-6 h-14 flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="w-7 h-7 rounded-lg bg-indigo-500/20 border border-indigo-500/30 flex items-center justify-center">
              <Layers size={14} className="text-indigo-400" />
            </div>
            <span className="font-bold text-white/90 tracking-tight">StemSplit</span>
            <span className="text-xs px-2 py-0.5 rounded-full bg-white/5 text-white/35 border border-white/8 ml-1">beta</span>
          </div>
          <div className="flex items-center gap-2">
            <div className={`w-2 h-2 rounded-full ${stats.processing > 0 ? 'bg-indigo-400 animate-pulse' : 'bg-white/15'}`} />
            <span className="text-xs text-white/35">
              {stats.processing > 0 ? `${stats.processing} processing` : 'idle'}
            </span>
          </div>
        </div>
      </header>

      <div className="max-w-6xl mx-auto px-6 py-8">
        <div className="grid grid-cols-1 xl:grid-cols-[420px_1fr] gap-8">

          {/* Left panel — upload */}
          <div className="space-y-6">
            {/* Hero */}
            <div>
              <motion.h1
                initial={{ opacity: 0, y: 12 }}
                animate={{ opacity: 1, y: 0 }}
                className="text-3xl font-extrabold leading-tight"
              >
                <span className="text-gradient">Separate</span>
                <br />
                <span className="text-white/80">any track</span>
              </motion.h1>
              <p className="text-white/35 text-sm mt-2 leading-relaxed">
                High-quality stem extraction powered by signal processing and neural networks.
              </p>
            </div>

            {/* Upload card */}
            <motion.div
              initial={{ opacity: 0, y: 16 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ delay: 0.1 }}
              className="glass rounded-2xl p-5 space-y-5"
            >
              <div className="flex items-center gap-2">
                <Wand2 size={15} className="text-indigo-400" />
                <span className="text-sm font-semibold text-white/70">New Separation</span>
              </div>

              <UploadZone
                onUpload={upload}
                uploading={uploading}
                method={method}
                demucsModel={demucsModel}
                models={models}
                onMethodChange={setMethod}
                onDemucsModelChange={setDemucsModel}
                error={error}
              />
            </motion.div>

            {/* Stats */}
            {jobs.length > 0 && (
              <motion.div
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                className="flex gap-2"
              >
                <StatCard label="Total" value={stats.total} color="text-white/80" />
                {stats.processing > 0 && <StatCard label="Active" value={stats.processing} color="text-indigo-400" />}
                {stats.completed > 0 && <StatCard label="Done" value={stats.completed} color="text-emerald-400" />}
                {stats.failed > 0 && <StatCard label="Failed" value={stats.failed} color="text-red-400" />}
              </motion.div>
            )}

            {/* Tips */}
            <div className="rounded-xl border border-white/5 bg-white/2 p-4 space-y-3">
              <p className="text-xs font-semibold text-white/35 uppercase tracking-wider">Tips</p>
              {[
                { icon: Activity, text: '6-Stem Neural uses htdemucs_6s: vocals, drums, bass, guitar, piano, other' },
                { icon: CheckCircle2, text: 'Vocals are further split into soprano, alto, tenor, bass voice types' },
                { icon: AlertCircle, text: 'WAV/FLAC files give the best separation quality — MP3 works too' },
              ].map(({ icon: Icon, text }) => (
                <div key={text} className="flex items-start gap-2.5">
                  <Icon size={13} className="text-white/20 mt-0.5 shrink-0" />
                  <p className="text-xs text-white/35 leading-relaxed">{text}</p>
                </div>
              ))}
            </div>
          </div>

          {/* Right panel — jobs */}
          <div className="min-h-0">
            <div className="flex items-center justify-between mb-4">
              <h2 className="text-sm font-semibold text-white/50 uppercase tracking-wider">Jobs</h2>
              {jobs.length > 0 && (
                <span className="text-xs text-white/25">{jobs.length} total</span>
              )}
            </div>

            {jobs.length === 0 ? (
              <div className="flex flex-col items-center justify-center py-24 text-center">
                <div className="w-16 h-16 rounded-2xl bg-white/3 border border-white/6 flex items-center justify-center mb-4">
                  <Layers size={24} className="text-white/15" />
                </div>
                <p className="text-white/30 font-medium">No separations yet</p>
                <p className="text-white/18 text-sm mt-1">Upload a track to get started</p>
              </div>
            ) : (
              <div className="space-y-3">
                <AnimatePresence mode="popLayout">
                  {jobs.map((job, i) => (
                    <JobCard
                      key={job.id}
                      job={job}
                      onDelete={handleDelete}
                      defaultOpen={i === 0 && job.status === 'completed'}
                    />
                  ))}
                </AnimatePresence>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
