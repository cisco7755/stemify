import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { motion } from 'framer-motion'
import {
  Scissors, CheckCircle2, TrendingUp,
  Music2, Cpu, Zap, ChevronRight, Activity, FileAudio,
  BarChart2
} from 'lucide-react'
import { fetchJobs, fetchHealth } from '../api/client'
import type { Job } from '../types'

function StatCard({ icon: Icon, label, value, color, sub }: {
  icon: React.ElementType, label: string, value: string | number, color: string, sub?: string
}) {
  return (
    <motion.div
      initial={{ opacity: 0, y: 16 }}
      animate={{ opacity: 1, y: 0 }}
      className="rounded-2xl border border-white/6 bg-white/2 p-5 backdrop-blur-sm"
    >
      <div className="flex items-start justify-between">
        <div>
          <p className="text-xs text-white/35 font-medium uppercase tracking-wider mb-2">{label}</p>
          <p className="text-3xl font-bold text-white">{value}</p>
          {sub && <p className="text-xs text-white/35 mt-1">{sub}</p>}
        </div>
        <div className={`p-2.5 rounded-xl ${color}`}>
          <Icon size={18} className="opacity-80" />
        </div>
      </div>
    </motion.div>
  )
}

function JobRow({ job }: { job: Job }) {
  const statusColor: Record<string, string> = {
    completed: 'text-emerald-400 bg-emerald-500/10',
    failed: 'text-red-400 bg-red-500/10',
    processing: 'text-blue-400 bg-blue-500/10',
    queued: 'text-white/40 bg-white/5',
  }
  const timeAgo = (iso: string) => {
    const diff = Date.now() - new Date(iso).getTime()
    const m = Math.floor(diff / 60000)
    if (m < 1) return 'just now'
    if (m < 60) return `${m}m ago`
    return `${Math.floor(m / 60)}h ago`
  }

  return (
    <Link to={job.status === 'completed' ? `/analysis/${job.id}` : '/separator'}
      className="flex items-center gap-4 p-4 rounded-xl hover:bg-white/3 transition-colors group"
    >
      <div className="w-9 h-9 rounded-xl bg-indigo-500/10 border border-indigo-500/20 flex items-center justify-center shrink-0">
        <FileAudio size={16} className="text-indigo-400" />
      </div>
      <div className="flex-1 min-w-0">
        <p className="text-sm font-medium text-white/80 truncate">{job.filename}</p>
        <p className="text-xs text-white/35 mt-0.5">
          {job.method === 'optimized' ? '6-Stem Neural' : `Demucs · ${job.demucs_model || 'htdemucs'}`}
          {job.status === 'processing' && ` · ${job.progress}%`}
        </p>
      </div>
      <div className="flex items-center gap-3 shrink-0">
        <span className={`text-xs px-2.5 py-1 rounded-full font-medium ${statusColor[job.status]}`}>
          {job.status}
        </span>
        <span className="text-xs text-white/25">{timeAgo(job.created_at)}</span>
        <ChevronRight size={14} className="text-white/20 group-hover:text-white/50 transition-colors" />
      </div>
    </Link>
  )
}

export function DashboardPage() {
  const [jobs, setJobs] = useState<Job[]>([])
  const [health, setHealth] = useState<Record<string, unknown> | null>(null)

  useEffect(() => {
    fetchJobs().then(setJobs).catch(() => {})
    fetchHealth().then(setHealth).catch(() => {})
    const iv = setInterval(() => fetchJobs().then(setJobs).catch(() => {}), 5000)
    return () => clearInterval(iv)
  }, [])

  const completed = jobs.filter(j => j.status === 'completed')
  const active    = jobs.filter(j => j.status === 'processing' || j.status === 'queued')
  const totalStemsExtracted = completed.reduce((s, j) => s + j.stems.length, 0)
  const totalMb   = completed.reduce((s, j) => s + j.stems.reduce((a, st) => a + st.size_bytes, 0), 0) / 1e6

  const deps: Record<string, boolean> = (health as { dependencies?: Record<string, boolean> })?.dependencies ?? {}

  return (
    <div className="p-8 max-w-6xl mx-auto">
      {/* Header */}
      <div className="flex items-center justify-between mb-8">
        <div>
          <h1 className="text-2xl font-bold text-white">Dashboard</h1>
          <p className="text-sm text-white/40 mt-1">Overview of your stem separation activity</p>
        </div>
        <Link to="/separator"
          className="flex items-center gap-2 px-4 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white text-sm font-medium transition-colors"
        >
          <Scissors size={15} />
          New Separation
        </Link>
      </div>

      {/* Stats */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4 mb-8">
        <StatCard icon={Scissors}     label="Total Jobs"       value={jobs.length}           color="bg-indigo-500/15 text-indigo-400" />
        <StatCard icon={CheckCircle2} label="Completed"        value={completed.length}       color="bg-emerald-500/15 text-emerald-400" />
        <StatCard icon={Activity}     label="Stems Extracted"  value={totalStemsExtracted}    color="bg-violet-500/15 text-violet-400" />
        <StatCard icon={TrendingUp}   label="Audio Processed"  value={`${totalMb.toFixed(0)} MB`} color="bg-amber-500/15 text-amber-400" />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Recent Jobs */}
        <div className="lg:col-span-2 rounded-2xl border border-white/6 bg-white/2 backdrop-blur-sm overflow-hidden">
          <div className="flex items-center justify-between px-5 py-4 border-b border-white/5">
            <h2 className="text-sm font-semibold text-white/80">Recent Jobs</h2>
            <Link to="/library" className="text-xs text-indigo-400 hover:text-indigo-300 flex items-center gap-1 transition-colors">
              View all <ChevronRight size={13} />
            </Link>
          </div>
          <div>
            {jobs.length === 0 ? (
              <div className="py-16 text-center">
                <Music2 size={32} className="text-white/10 mx-auto mb-3" />
                <p className="text-sm text-white/30">No separations yet</p>
                <Link to="/separator" className="text-xs text-indigo-400 hover:text-indigo-300 mt-2 inline-block">
                  Start your first →
                </Link>
              </div>
            ) : (
              jobs.slice(0, 6).map(job => <JobRow key={job.id} job={job} />)
            )}
          </div>
        </div>

        {/* Right column */}
        <div className="space-y-5">
          {/* Active jobs */}
          <div className="rounded-2xl border border-white/6 bg-white/2 backdrop-blur-sm p-5">
            <h2 className="text-sm font-semibold text-white/80 mb-4">Active</h2>
            {active.length === 0 ? (
              <p className="text-xs text-white/25 text-center py-4">No active jobs</p>
            ) : (
              <div className="space-y-3">
                {active.map(job => (
                  <div key={job.id}>
                    <div className="flex justify-between text-xs mb-1.5">
                      <span className="text-white/60 truncate max-w-[150px]">{job.filename}</span>
                      <span className="text-indigo-400 shrink-0 ml-2">{job.progress}%</span>
                    </div>
                    <div className="h-1.5 rounded-full bg-white/6 overflow-hidden">
                      <motion.div
                        className="h-full rounded-full bg-gradient-to-r from-indigo-500 to-violet-500"
                        animate={{ width: `${job.progress}%` }}
                        transition={{ duration: 0.4 }}
                      />
                    </div>
                    <p className="text-xs text-white/30 mt-1 truncate">{job.message}</p>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* System health */}
          <div className="rounded-2xl border border-white/6 bg-white/2 backdrop-blur-sm p-5">
            <h2 className="text-sm font-semibold text-white/80 mb-4 flex items-center gap-2">
              <Cpu size={15} className="text-white/40" /> System Health
            </h2>
            {health ? (
              <div className="space-y-2">
                {Object.entries(deps).map(([k, v]) => (
                  <div key={k} className="flex items-center justify-between">
                    <span className="text-xs text-white/50 capitalize">{k}</span>
                    <span className={`w-2 h-2 rounded-full ${v ? 'bg-emerald-400' : 'bg-red-400'}`} />
                  </div>
                ))}
              </div>
            ) : (
              <div className="space-y-2">
                {['librosa', 'demucs', 'torch', 'ffmpeg'].map(k => (
                  <div key={k} className="flex items-center justify-between">
                    <span className="text-xs text-white/30 capitalize">{k}</span>
                    <div className="w-2 h-2 rounded-full bg-white/10 animate-pulse" />
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Quick links */}
          <div className="rounded-2xl border border-white/6 bg-white/2 backdrop-blur-sm p-5">
            <h2 className="text-sm font-semibold text-white/80 mb-3">Quick Actions</h2>
            <div className="space-y-2">
              {[
                { to: '/separator', icon: Scissors, label: 'New separation',  color: 'text-indigo-400' },
                { to: '/library',   icon: Library2, label: 'Browse library',  color: 'text-violet-400' },
                { to: '/analysis',  icon: BarChart2,label: 'Analyse stems',   color: 'text-amber-400'  },
                { to: '/settings',  icon: Zap,       label: 'Configure models',color: 'text-emerald-400'},
              ].map(({ to, icon: Icon, label, color }) => (
                <Link key={to} to={to}
                  className="flex items-center gap-3 p-2.5 rounded-xl hover:bg-white/4 transition-colors group"
                >
                  <Icon size={15} className={color} />
                  <span className="text-xs text-white/50 group-hover:text-white/70 transition-colors">{label}</span>
                </Link>
              ))}
            </div>
          </div>
        </div>
      </div>
    </div>
  )
}

// shim to avoid missing import
function Library2({ size, className }: { size: number; className: string }) {
  return <BarChart2 size={size} className={className} />
}
