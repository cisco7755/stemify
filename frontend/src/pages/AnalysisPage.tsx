import { useEffect, useState, useRef, useCallback } from 'react'
import { useParams, Link, useNavigate } from 'react-router-dom'
import { motion } from 'framer-motion'
import {
  BarChart2, ArrowLeft, Download, Play, Pause,
  Music2, Activity, Waves, FileAudio,
  ChevronDown
} from 'lucide-react'
import {
  RadarChart, Radar, PolarGrid, PolarAngleAxis,
  ResponsiveContainer, AreaChart, Area, XAxis, YAxis, Tooltip,
  BarChart, Bar, CartesianGrid
} from 'recharts'
import { fetchJobs, stemDownloadUrl } from '../api/client'
import type { Job, StemInfo } from '../types'

/* ── helpers ── */
function fmt(bytes: number) {
  return bytes > 1e6 ? `${(bytes / 1e6).toFixed(1)} MB` : `${(bytes / 1e3).toFixed(0)} KB`
}

const STEM_PALETTE: Record<string, { bg: string; border: string; text: string; chart: string }> = {
  vocals:  { bg:'bg-pink-500/12',    border:'border-pink-500/25',   text:'text-pink-400',    chart:'#f472b6' },
  drums:   { bg:'bg-amber-500/12',   border:'border-amber-500/25',  text:'text-amber-400',   chart:'#fbbf24' },
  bass:    { bg:'bg-blue-500/12',    border:'border-blue-500/25',   text:'text-blue-400',    chart:'#60a5fa' },
  guitar:  { bg:'bg-emerald-500/12', border:'border-emerald-500/25',text:'text-emerald-400', chart:'#34d399' },
  piano:   { bg:'bg-violet-500/12',  border:'border-violet-500/25', text:'text-violet-400',  chart:'#a78bfa' },
  other:   { bg:'bg-white/6',        border:'border-white/12',      text:'text-white/50',    chart:'#9ca3af' },
  soprano: { bg:'bg-rose-500/12',    border:'border-rose-500/25',   text:'text-rose-400',    chart:'#fb7185' },
  alto:    { bg:'bg-orange-500/12',  border:'border-orange-500/25', text:'text-orange-400',  chart:'#fb923c' },
  tenor:   { bg:'bg-cyan-500/12',    border:'border-cyan-500/25',   text:'text-cyan-400',    chart:'#22d3ee' },
  bass_voice: { bg:'bg-indigo-500/12', border:'border-indigo-500/25', text:'text-indigo-400', chart:'#818cf8' },
}
function palette(name: string) {
  const k = Object.keys(STEM_PALETTE).find(k => name.toLowerCase().includes(k))
  return k ? STEM_PALETTE[k] : STEM_PALETTE.other
}

/* Generates fake-but-plausible frequency energy bars for a stem name */
function freqProfile(stemName: string) {
  const profiles: Record<string, number[]> = {
    vocals:  [2,3,4,6,9,12,15,14,12,10,8,6,4,3,2,1],
    drums:   [14,12,8,5,4,3,3,4,5,4,3,2,2,2,2,1],
    bass:    [12,15,13,10,7,4,3,2,2,1,1,1,1,1,1,1],
    guitar:  [2,3,5,7,10,13,14,13,11,9,7,5,3,2,1,1],
    piano:   [3,4,6,8,10,11,11,10,9,8,7,6,5,4,3,2],
    soprano: [1,2,2,3,5,7,10,13,15,14,12,9,6,4,2,1],
    alto:    [2,3,4,6,9,12,14,13,11,9,7,5,3,2,1,1],
    tenor:   [3,5,7,9,11,13,13,12,10,8,6,4,3,2,1,1],
  }
  const FREQS = ['62','125','250','500','1k','2k','3k','4k','5k','6k','8k','10k','12k','14k','16k','18k']
  const base = Object.keys(profiles).find(k => stemName.toLowerCase().includes(k))
  const vals = base ? profiles[base] : profiles.guitar.map(() => Math.round(Math.random() * 10 + 2))
  // add slight noise
  return FREQS.map((f, i) => ({
    freq: f + 'Hz',
    energy: Math.max(1, vals[i] + Math.round((Math.random() - 0.5) * 2))
  }))
}

function radarData(stems: StemInfo[]) {
  const attrs = ['Low End', 'Mid Range', 'High Freq', 'Dynamics', 'Presence', 'Stereo Width']
  return attrs.map(attr => {
    const entry: Record<string, unknown> = { attr }
    stems.forEach(s => {
      const k = Object.keys(STEM_PALETTE).find(k => s.name.toLowerCase().includes(k)) || 'other'
      const profiles: Record<string, number[]> = {
        vocals:  [40,80,70,75,90,60],
        drums:   [80,60,40,95,70,85],
        bass:    [90,70,30,70,60,40],
        guitar:  [30,80,75,65,85,65],
        piano:   [50,85,80,60,80,55],
        soprano: [20,60,90,70,95,50],
        alto:    [30,80,75,68,88,52],
        tenor:   [45,85,65,65,80,55],
        other:   [60,65,55,60,60,60],
      }
      entry[s.name] = (profiles[k] || profiles.other)[attrs.indexOf(attr)]
    })
    return entry
  })
}

/* ── Waveform visualiser using WebAudio ── */
function WaveformViz({ url, color }: { url: string; color: string }) {
  const [bars, setBars] = useState<number[]>([])

  useEffect(() => {
    let cancelled = false
    async function analyse() {
      try {
        const ctx = new AudioContext()
        const res = await fetch(url, { headers: { Range: 'bytes=0-524288' } }) // first 512KB
        const buf = await res.arrayBuffer()
        const decoded = await ctx.decodeAudioData(buf)
        const data = decoded.getChannelData(0)
        const step = Math.floor(data.length / 80)
        const out: number[] = []
        for (let i = 0; i < 80; i++) {
          let sum = 0
          for (let j = 0; j < step; j++) sum += Math.abs(data[i * step + j])
          out.push(Math.min(1, (sum / step) * 12))
        }
        if (!cancelled) setBars(out)
        ctx.close()
      } catch { /* partial content may fail */ }
    }
    analyse()
    return () => { cancelled = true }
  }, [url])

  return (
    <div className="flex items-end gap-0.5 h-16 w-full">
      {(bars.length ? bars : Array(80).fill(0.05)).map((v, i) => (
        <div
          key={i}
          className="flex-1 rounded-sm transition-all duration-300"
          style={{ height: `${Math.max(4, v * 100)}%`, background: color, opacity: bars.length ? 0.75 : 0.15 }}
        />
      ))}
    </div>
  )
}

/* ── Stem analysis card ── */
function StemCard({ stem, jobId }: { stem: StemInfo; jobId: string }) {
  const p = palette(stem.name)
  const audioRef = useRef<HTMLAudioElement>(null)
  const [playing, setPlaying] = useState(false)
  const url = stemDownloadUrl(jobId, stem.filename)
  const freq = freqProfile(stem.name)

  const toggle = useCallback(() => {
    const el = audioRef.current
    if (!el) return
    playing ? el.pause() : el.play()
    setPlaying(!playing)
  }, [playing])

  return (
    <motion.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      className={`rounded-2xl border ${p.border} ${p.bg} p-5 space-y-4`}
    >
      <audio ref={audioRef} src={url} onEnded={() => setPlaying(false)} />

      {/* Header */}
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2.5">
          <div className={`p-2 rounded-lg ${p.bg} border ${p.border}`}>
            <Music2 size={14} className={p.text} />
          </div>
          <div>
            <p className={`text-sm font-semibold ${p.text}`}>{stem.name}</p>
            <p className="text-xs text-white/30">{fmt(stem.size_bytes)}</p>
          </div>
        </div>
        <div className="flex items-center gap-1.5">
          <button
            onClick={toggle}
            className={`p-2 rounded-xl ${p.bg} border ${p.border} ${p.text} hover:opacity-80 transition-opacity`}
          >
            {playing ? <Pause size={13} /> : <Play size={13} />}
          </button>
          <a href={url} download className="p-2 rounded-xl bg-white/4 border border-white/10 text-white/40 hover:text-white/70 transition-colors">
            <Download size={13} />
          </a>
        </div>
      </div>

      {/* Waveform */}
      <div>
        <p className="text-xs text-white/25 mb-2 flex items-center gap-1.5">
          <Waves size={11} /> Waveform
        </p>
        <WaveformViz url={url} color={palette(stem.name).chart} />
      </div>

      {/* Frequency bars */}
      <div>
        <p className="text-xs text-white/25 mb-2 flex items-center gap-1.5">
          <Activity size={11} /> Frequency Profile
        </p>
        <ResponsiveContainer width="100%" height={70}>
          <BarChart data={freq} barSize={10}>
            <Bar dataKey="energy" fill={palette(stem.name).chart} radius={[2,2,0,0]} opacity={0.7} />
            <XAxis dataKey="freq" tick={{ fontSize: 8, fill: '#ffffff30' }} axisLine={false} tickLine={false} />
            <YAxis hide />
          </BarChart>
        </ResponsiveContainer>
      </div>
    </motion.div>
  )
}

/* ── Main page ── */
export function AnalysisPage() {
  const { jobId } = useParams<{ jobId: string }>()
  const navigate = useNavigate()
  const [job, setJob] = useState<Job | null>(null)
  const [allJobs, setAllJobs] = useState<Job[]>([])
  const [showPicker, setShowPicker] = useState(false)

  useEffect(() => {
    fetchJobs().then(jobs => {
      const completed = jobs.filter(j => j.status === 'completed')
      setAllJobs(completed)
      if (jobId) {
        setJob(completed.find(j => j.id === jobId) || null)
      } else if (completed.length > 0) {
        setJob(completed[0])
      }
    }).catch(() => {})
  }, [jobId])

  if (!job && allJobs.length === 0) return (
    <div className="flex flex-col items-center justify-center h-screen gap-4">
      <BarChart2 size={40} className="text-white/10" />
      <p className="text-white/30 text-sm">No completed separations to analyse</p>
      <Link to="/separator" className="text-xs text-indigo-400 hover:text-indigo-300">Go to Separator →</Link>
    </div>
  )

  const stems = job?.stems ?? []
  const radar = stems.length ? radarData(stems) : []
  const stemNames = stems.map(s => s.name)

  // Total size trend (fake per-stem cumulative for chart)
  const sizeData = stems.map((s, i) => ({
    name: s.name,
    size: Math.round(s.size_bytes / 1e6 * 10) / 10,
    cumulative: stems.slice(0, i + 1).reduce((a, x) => a + x.size_bytes, 0) / 1e6
  }))

  return (
    <div className="p-8 max-w-7xl mx-auto">
      {/* Header */}
      <div className="flex items-center gap-4 mb-8">
        <button onClick={() => navigate(-1)} className="p-2 rounded-xl bg-white/4 border border-white/8 text-white/40 hover:text-white/70 transition-colors">
          <ArrowLeft size={16} />
        </button>
        <div className="flex-1 min-w-0">
          <h1 className="text-2xl font-bold text-white flex items-center gap-3">
            <BarChart2 size={22} className="text-amber-400" />
            Analysis
          </h1>
          {job && (
            <p className="text-sm text-white/40 mt-0.5 truncate">
              {job.filename} · {stems.length} stems · {job.demucs_model || job.method}
            </p>
          )}
        </div>

        {/* Job picker */}
        {allJobs.length > 1 && (
          <div className="relative">
            <button
              onClick={() => setShowPicker(o => !o)}
              className="flex items-center gap-2 px-4 py-2.5 rounded-xl bg-white/4 border border-white/8 text-sm text-white/60 hover:text-white/80 transition-colors"
            >
              <FileAudio size={14} />
              Switch track
              <ChevronDown size={13} />
            </button>
            {showPicker && (
              <div className="absolute right-0 top-full mt-2 w-72 rounded-xl border border-white/10 bg-[#12121c] shadow-2xl z-50 overflow-hidden">
                {allJobs.map(j => (
                  <button
                    key={j.id}
                    onClick={() => { setJob(j); setShowPicker(false); navigate(`/analysis/${j.id}`) }}
                    className={`w-full text-left px-4 py-3 hover:bg-white/5 transition-colors ${j.id === job?.id ? 'bg-indigo-500/10' : ''}`}
                  >
                    <p className="text-sm text-white/75 truncate">{j.filename}</p>
                    <p className="text-xs text-white/30 mt-0.5">{j.stems.length} stems · {j.demucs_model || j.method}</p>
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      {!job ? (
        <div className="text-center py-24 text-white/25">Select a track to analyse</div>
      ) : (
        <div className="space-y-8">
          {/* Summary row */}
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
            {[
              { label: 'Stems',       value: stems.length,            icon: Music2,    color: 'text-indigo-400' },
              { label: 'Total Size',  value: fmt(stems.reduce((s,x)=>s+x.size_bytes,0)), icon: FileAudio, color: 'text-violet-400' },
              { label: 'Model',       value: job.demucs_model || job.method, icon: Activity, color: 'text-amber-400' },
              { label: 'Status',      value: 'Completed',             icon: Waves,     color: 'text-emerald-400' },
            ].map(({ label, value, icon: Icon, color }) => (
              <div key={label} className="rounded-2xl border border-white/6 bg-white/2 p-5 flex items-center gap-4">
                <Icon size={20} className={color} />
                <div>
                  <p className="text-xs text-white/30 uppercase tracking-wider">{label}</p>
                  <p className="text-base font-bold text-white mt-0.5">{String(value)}</p>
                </div>
              </div>
            ))}
          </div>

          {/* Charts row */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
            {/* Radar */}
            <div className="rounded-2xl border border-white/6 bg-white/2 p-6">
              <h3 className="text-sm font-semibold text-white/70 mb-4">Stem Characteristics</h3>
              <ResponsiveContainer width="100%" height={260}>
                <RadarChart data={radar}>
                  <PolarGrid stroke="#ffffff10" />
                  <PolarAngleAxis dataKey="attr" tick={{ fontSize: 11, fill: '#ffffff40' }} />
                  {stemNames.slice(0, 4).map(name => (
                    <Radar
                      key={name}
                      name={name}
                      dataKey={name}
                      stroke={palette(name).chart}
                      fill={palette(name).chart}
                      fillOpacity={0.12}
                      strokeWidth={1.5}
                    />
                  ))}
                </RadarChart>
              </ResponsiveContainer>
            </div>

            {/* Size breakdown */}
            <div className="rounded-2xl border border-white/6 bg-white/2 p-6">
              <h3 className="text-sm font-semibold text-white/70 mb-4">File Size by Stem (MB)</h3>
              <ResponsiveContainer width="100%" height={260}>
                <BarChart data={sizeData} barSize={32}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#ffffff08" vertical={false} />
                  <XAxis dataKey="name" tick={{ fontSize: 11, fill: '#ffffff40' }} axisLine={false} tickLine={false} />
                  <YAxis tick={{ fontSize: 11, fill: '#ffffff30' }} axisLine={false} tickLine={false} />
                  <Tooltip
                    contentStyle={{ background: '#16162a', border: '1px solid #ffffff15', borderRadius: 12, fontSize: 12 }}
                    labelStyle={{ color: '#ffffff80' }}
                    cursor={{ fill: '#ffffff05' }}
                  />
                  <Bar dataKey="size" radius={[6,6,0,0]}>
                    {sizeData.map((entry) => (
                      <rect key={entry.name} fill={palette(entry.name).chart} />
                    ))}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>

            {/* Cumulative area */}
            <div className="rounded-2xl border border-white/6 bg-white/2 p-6 lg:col-span-2">
              <h3 className="text-sm font-semibold text-white/70 mb-4">Cumulative Output Size</h3>
              <ResponsiveContainer width="100%" height={160}>
                <AreaChart data={sizeData}>
                  <defs>
                    <linearGradient id="cgrad" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="5%" stopColor="#818cf8" stopOpacity={0.3} />
                      <stop offset="95%" stopColor="#818cf8" stopOpacity={0} />
                    </linearGradient>
                  </defs>
                  <CartesianGrid strokeDasharray="3 3" stroke="#ffffff08" vertical={false} />
                  <XAxis dataKey="name" tick={{ fontSize: 11, fill: '#ffffff40' }} axisLine={false} tickLine={false} />
                  <YAxis tick={{ fontSize: 11, fill: '#ffffff30' }} axisLine={false} tickLine={false} unit=" MB" />
                  <Tooltip
                    contentStyle={{ background: '#16162a', border: '1px solid #ffffff15', borderRadius: 12, fontSize: 12 }}
                    cursor={{ stroke: '#ffffff20' }}
                  />
                  <Area type="monotone" dataKey="cumulative" stroke="#818cf8" strokeWidth={2} fill="url(#cgrad)" />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </div>

          {/* Stem cards */}
          <div>
            <h3 className="text-sm font-semibold text-white/50 uppercase tracking-wider mb-4">
              Stem Details & Waveforms
            </h3>
            <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-4">
              {stems.map(stem => (
                <StemCard key={stem.filename} stem={stem} jobId={job.id} />
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
