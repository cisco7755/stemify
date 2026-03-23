import { useState } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { CheckCircle2, XCircle, Loader2, Clock, ChevronDown, Trash2, Zap, Cpu } from 'lucide-react'
import type { Job } from '../types'
import { StemPlayer } from './StemPlayer'

interface Props {
  job: Job
  onDelete: (id: string) => void
  defaultOpen?: boolean
}

function StatusIcon({ status }: { status: string }) {
  if (status === 'completed') return <CheckCircle2 size={16} className="text-emerald-400" />
  if (status === 'failed') return <XCircle size={16} className="text-red-400" />
  if (status === 'processing') return <Loader2 size={16} className="text-indigo-400 animate-spin" />
  return <Clock size={16} className="text-white/30" />
}

function StatusBadge({ status }: { status: string }) {
  const styles: Record<string, string> = {
    completed: 'bg-emerald-500/12 text-emerald-400 border-emerald-500/20',
    failed: 'bg-red-500/12 text-red-400 border-red-500/20',
    processing: 'bg-indigo-500/12 text-indigo-400 border-indigo-500/20',
    queued: 'bg-white/6 text-white/40 border-white/10',
  }
  return (
    <span className={`text-xs px-2.5 py-1 rounded-full border font-medium ${styles[status] || styles.queued}`}>
      {status}
    </span>
  )
}

function timeAgo(iso: string) {
  const diff = (Date.now() - new Date(iso).getTime()) / 1000
  if (diff < 60) return 'just now'
  if (diff < 3600) return `${Math.floor(diff / 60)}m ago`
  if (diff < 86400) return `${Math.floor(diff / 3600)}h ago`
  return `${Math.floor(diff / 86400)}d ago`
}

export function JobCard({ job, onDelete, defaultOpen = false }: Props) {
  const [open, setOpen] = useState(defaultOpen)

  return (
    <motion.div
      layout
      initial={{ opacity: 0, y: 16 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, scale: 0.96 }}
      className={`rounded-2xl border overflow-hidden transition-colors ${
        job.status === 'completed'
          ? 'border-emerald-500/15 bg-[#0f1a14]'
          : job.status === 'failed'
            ? 'border-red-500/15 bg-[#1a0f0f]'
            : job.status === 'processing'
              ? 'border-indigo-500/20 bg-[#0f1020]'
              : 'border-white/7 bg-[#111118]'
      }`}
    >
      {/* Progress bar at top */}
      {(job.status === 'processing' || job.status === 'queued') && (
        <div className="h-0.5 bg-white/5">
          <motion.div
            className="h-full bg-gradient-to-r from-indigo-500 to-violet-500"
            animate={{ width: `${job.progress}%` }}
            transition={{ duration: 0.5, ease: 'easeOut' }}
          />
        </div>
      )}
      {job.status === 'completed' && <div className="h-0.5 bg-emerald-500/50" />}
      {job.status === 'failed' && <div className="h-0.5 bg-red-500/50" />}

      {/* Header */}
      <div
        className="flex items-center gap-3 px-4 py-3.5 cursor-pointer select-none hover:bg-white/2 transition-colors"
        onClick={() => setOpen(o => !o)}
      >
        <StatusIcon status={job.status} />

        <div className="flex-1 min-w-0">
          <div className="flex items-center gap-2">
            <p className="text-sm font-semibold text-white/90 truncate">{job.filename}</p>
            <span className="shrink-0">
              {job.method === 'optimized'
                ? <Zap size={11} className="text-amber-400" />
                : <Cpu size={11} className="text-violet-400" />}
            </span>
          </div>
          <p className="text-xs text-white/35 mt-0.5 truncate">
            {job.status === 'processing'
              ? `${job.progress}% — ${job.message}`
              : job.message || timeAgo(job.created_at)}
          </p>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <StatusBadge status={job.status} />
          <button
            onClick={e => { e.stopPropagation(); onDelete(job.id) }}
            className="p-1.5 rounded-lg text-white/20 hover:text-red-400 hover:bg-red-500/10 transition-all"
          >
            <Trash2 size={13} />
          </button>
          <ChevronDown
            size={15}
            className={`text-white/25 transition-transform duration-200 ${open ? 'rotate-180' : ''}`}
          />
        </div>
      </div>

      {/* Expanded content */}
      <AnimatePresence>
        {open && (
          <motion.div
            initial={{ height: 0 }}
            animate={{ height: 'auto' }}
            exit={{ height: 0 }}
            className="overflow-hidden"
          >
            <div className="px-4 pb-4 border-t border-white/5 pt-3 space-y-4">
              {/* Error message */}
              {job.error && (
                <div className="px-3 py-2.5 rounded-lg bg-red-500/8 border border-red-500/15 text-red-400 text-sm">
                  {job.error}
                </div>
              )}

              {/* Processing animation — only when no stems available yet */}
              {job.status === 'processing' && job.stems.length === 0 && (
                <div className="flex items-center gap-4 py-2">
                  <div className="flex gap-1 items-end h-8">
                    {[...Array(6)].map((_, i) => (
                      <div key={i} className="w-1.5 bg-indigo-500/60 rounded-sm wave-bar" />
                    ))}
                  </div>
                  <div>
                    <p className="text-sm text-white/60 font-medium">{job.message}</p>
                    <p className="text-xs text-white/25 mt-0.5">{job.progress}% complete</p>
                  </div>
                </div>
              )}

              {/* Stems */}
              {/* Show StemPlayer as soon as any stems are available (streaming while processing) */}
              {(job.status === 'completed' || job.status === 'processing') && job.stems.length > 0 && (
                <StemPlayer
                  jobId={job.id}
                  stems={job.stems}
                  jobFilename={job.filename}
                  jobComplete={job.status === 'completed'}
                />
              )}

              {/* Meta */}
              <div className="flex gap-4 text-xs text-white/25 pt-1">
                <span>Method: <span className="text-white/40">{job.method}</span></span>
                {job.demucs_model && <span>Model: <span className="text-white/40">{job.demucs_model}</span></span>}
                <span className="ml-auto">{timeAgo(job.created_at)}</span>
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  )
}
