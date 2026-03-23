import { useEffect, useState, useMemo } from 'react'
import { Link } from 'react-router-dom'
import { motion, AnimatePresence } from 'framer-motion'
import {
  Library, Search, Filter, Download, BarChart2, Trash2,
  FileAudio, Music2, CheckCircle2, SortAsc, SortDesc
} from 'lucide-react'
import { fetchJobs, deleteJob, stemDownloadUrl } from '../api/client'
import type { Job } from '../types'

const STEM_COLORS: Record<string, string> = {
  vocals: 'bg-pink-500/15 text-pink-400 border-pink-500/20',
  drums:  'bg-amber-500/15 text-amber-400 border-amber-500/20',
  bass:   'bg-blue-500/15 text-blue-400 border-blue-500/20',
  guitar: 'bg-emerald-500/15 text-emerald-400 border-emerald-500/20',
  piano:  'bg-violet-500/15 text-violet-400 border-violet-500/20',
  other:  'bg-white/8 text-white/50 border-white/10',
  soprano:'bg-rose-500/15 text-rose-400 border-rose-500/20',
  alto:   'bg-orange-500/15 text-orange-400 border-orange-500/20',
  tenor:  'bg-cyan-500/15 text-cyan-400 border-cyan-500/20',
}

function stemColor(name: string): string {
  const k = Object.keys(STEM_COLORS).find(k => name.toLowerCase().includes(k))
  return k ? STEM_COLORS[k] : STEM_COLORS.other
}

function fmt(bytes: number) {
  if (bytes > 1e6) return `${(bytes / 1e6).toFixed(1)} MB`
  return `${(bytes / 1e3).toFixed(0)} KB`
}

function timeAgo(iso: string) {
  const diff = Date.now() - new Date(iso).getTime()
  const m = Math.floor(diff / 60000)
  if (m < 1) return 'just now'
  if (m < 60) return `${m}m ago`
  if (m < 1440) return `${Math.floor(m / 60)}h ago`
  return `${Math.floor(m / 1440)}d ago`
}

export function LibraryPage() {
  const [jobs, setJobs] = useState<Job[]>([])
  const [query, setQuery] = useState('')
  const [sortDir, setSortDir] = useState<'desc' | 'asc'>('desc')
  const [filterModel, setFilterModel] = useState<string>('all')

  useEffect(() => {
    fetchJobs().then(j => setJobs(j.filter(x => x.status === 'completed'))).catch(() => {})
    const iv = setInterval(() => {
      fetchJobs().then(j => setJobs(j.filter(x => x.status === 'completed'))).catch(() => {})
    }, 8000)
    return () => clearInterval(iv)
  }, [])

  const allModels = useMemo(() =>
    [...new Set(jobs.map(j => j.demucs_model || j.method))], [jobs])

  const filtered = useMemo(() => {
    let list = jobs.filter(j =>
      j.filename.toLowerCase().includes(query.toLowerCase()))
    if (filterModel !== 'all')
      list = list.filter(j => (j.demucs_model || j.method) === filterModel)
    list = [...list].sort((a, b) => {
      const cmp = new Date(a.created_at).getTime() - new Date(b.created_at).getTime()
      return sortDir === 'desc' ? -cmp : cmp
    })
    return list
  }, [jobs, query, sortDir, filterModel])

  const handleDelete = async (id: string) => {
    await deleteJob(id).catch(() => {})
    setJobs(prev => prev.filter(j => j.id !== id))
  }

  const totalStems = jobs.reduce((s, j) => s + j.stems.length, 0)
  const totalSize  = jobs.reduce((s, j) => s + j.stems.reduce((a, st) => a + st.size_bytes, 0), 0)

  return (
    <div className="p-8 max-w-6xl mx-auto">
      {/* Header */}
      <div className="flex items-center justify-between mb-6">
        <div>
          <h1 className="text-2xl font-bold text-white flex items-center gap-3">
            <Library size={22} className="text-violet-400" /> Library
          </h1>
          <p className="text-sm text-white/40 mt-1">
            {jobs.length} tracks · {totalStems} stems · {fmt(totalSize)} total
          </p>
        </div>
      </div>

      {/* Toolbar */}
      <div className="flex items-center gap-3 mb-6 flex-wrap">
        {/* Search */}
        <div className="relative flex-1 min-w-48">
          <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-white/30" />
          <input
            value={query}
            onChange={e => setQuery(e.target.value)}
            placeholder="Search tracks…"
            className="w-full pl-9 pr-4 py-2.5 rounded-xl bg-white/4 border border-white/8 text-sm text-white/80 placeholder-white/25 focus:outline-none focus:border-indigo-500/50 transition-colors"
          />
        </div>

        {/* Model filter */}
        <div className="flex items-center gap-2">
          <Filter size={14} className="text-white/30" />
          <select
            value={filterModel}
            onChange={e => setFilterModel(e.target.value)}
            className="px-3 py-2.5 rounded-xl bg-white/4 border border-white/8 text-sm text-white/60 focus:outline-none focus:border-indigo-500/50 transition-colors"
          >
            <option value="all">All models</option>
            {allModels.map(m => <option key={m} value={m}>{m}</option>)}
          </select>
        </div>

        {/* Sort */}
        <button
          onClick={() => setSortDir(d => d === 'desc' ? 'asc' : 'desc')}
          className="flex items-center gap-2 px-3 py-2.5 rounded-xl bg-white/4 border border-white/8 text-sm text-white/50 hover:text-white/80 transition-colors"
        >
          {sortDir === 'desc' ? <SortDesc size={14} /> : <SortAsc size={14} />}
          {sortDir === 'desc' ? 'Newest' : 'Oldest'}
        </button>
      </div>

      {/* Grid */}
      {filtered.length === 0 ? (
        <div className="py-24 text-center">
          <Music2 size={40} className="text-white/8 mx-auto mb-4" />
          <p className="text-white/25 text-sm">
            {jobs.length === 0 ? 'No completed separations yet' : 'No results match your search'}
          </p>
          {jobs.length === 0 && (
            <Link to="/separator" className="mt-3 inline-block text-xs text-indigo-400 hover:text-indigo-300">
              Go to Separator →
            </Link>
          )}
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
          <AnimatePresence mode="popLayout">
            {filtered.map((job, i) => (
              <motion.div
                key={job.id}
                initial={{ opacity: 0, scale: 0.96 }}
                animate={{ opacity: 1, scale: 1 }}
                exit={{ opacity: 0, scale: 0.94 }}
                transition={{ delay: i * 0.04 }}
                className="rounded-2xl border border-white/6 bg-white/2 backdrop-blur-sm overflow-hidden hover:border-white/12 transition-colors group"
              >
                {/* Card header */}
                <div className="p-4 border-b border-white/5">
                  <div className="flex items-start gap-3">
                    <div className="w-10 h-10 rounded-xl bg-indigo-500/10 border border-indigo-500/20 flex items-center justify-center shrink-0">
                      <FileAudio size={18} className="text-indigo-400" />
                    </div>
                    <div className="flex-1 min-w-0">
                      <p className="text-sm font-semibold text-white/85 truncate">{job.filename}</p>
                      <div className="flex items-center gap-2 mt-1">
                        <span className="text-xs text-white/30">{timeAgo(job.created_at)}</span>
                        <span className="text-white/15">·</span>
                        <span className="text-xs text-white/30">{job.demucs_model || job.method}</span>
                      </div>
                    </div>
                    <CheckCircle2 size={16} className="text-emerald-400 shrink-0 mt-0.5" />
                  </div>
                </div>

                {/* Stems */}
                <div className="p-4">
                  <p className="text-xs text-white/30 mb-2.5 uppercase tracking-wider font-medium">
                    {job.stems.length} stems
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {job.stems.map(stem => (
                      <a
                        key={stem.filename}
                        href={stemDownloadUrl(job.id, stem.filename)}
                        download
                        onClick={e => e.stopPropagation()}
                        className={`flex items-center gap-1.5 text-xs px-2.5 py-1.5 rounded-lg border ${stemColor(stem.name)} hover:opacity-80 transition-opacity`}
                        title={`Download ${stem.name} (${fmt(stem.size_bytes)})`}
                      >
                        <Download size={11} />
                        {stem.name}
                      </a>
                    ))}
                  </div>
                </div>

                {/* Footer */}
                <div className="px-4 pb-4 flex items-center justify-between">
                  <span className="text-xs text-white/25">
                    {fmt(job.stems.reduce((s, st) => s + st.size_bytes, 0))}
                  </span>
                  <div className="flex items-center gap-1">
                    <Link
                      to={`/analysis/${job.id}`}
                      className="p-2 rounded-lg hover:bg-white/6 text-white/30 hover:text-indigo-400 transition-colors"
                      title="Analyse"
                    >
                      <BarChart2 size={14} />
                    </Link>
                    <button
                      onClick={() => handleDelete(job.id)}
                      className="p-2 rounded-lg hover:bg-red-500/10 text-white/20 hover:text-red-400 transition-colors"
                      title="Delete"
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                </div>
              </motion.div>
            ))}
          </AnimatePresence>
        </div>
      )}
    </div>
  )
}
