/**
 * StemPlayer — DAW-style multi-stem audio player
 *
 * Layout
 * ──────
 *   ┌─ Transport ──────────────────────────────────────────────────────────┐
 *   │  [⏮ Stop]  [▶ Play All]  [⏸ Pause]        0:34 ──●────── 4:12     │
 *   │  Scope label                                Master 🔊 ─────●──      │
 *   └──────────────────────────────────────────────────────────────────────┘
 *   ┌─ Group: Vocals ────────────────────── [▶ Section] [vol ─●─] [˅] ───┐
 *   │  Soprano  [M] [S]  🔊──●──  ████████████░░░░  ● active             │
 *   │  Alto     [M] [S]  🔊──●──  ████████░░░░░░░░                       │
 *   └──────────────────────────────────────────────────────────────────────┘
 *   ┌─ Group: Drums  ────────────────────── [▶ Section] [vol ─●─] [˅] ───┐
 *   │  Kick     [M] [S]  🔊──●──  ████░░░░░░░░░░░░                       │
 *   └──────────────────────────────────────────────────────────────────────┘
 *   Bass       [M] [S]  🔊──●──  ████████████░░░░
 *   Guitar     [M] [S]  🔊──●──  ████████░░░░░░░░
 */

import { useState, useRef, useCallback, useEffect } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import {
  Play, Pause, Square, ChevronDown,
  Volume2, VolumeX, Mic, Drum, Guitar, Piano, Music, LayoutGrid,
  Headphones, Radio, Download, Loader2, FileAudio, AlertCircle,
} from 'lucide-react'
import { useAudioEngine } from '../hooks/useAudioEngine'
import type { StemInfo, RenderFormat, RenderProgress } from '../types'
import { triggerRender, subscribeToRender, renderDownloadUrl } from '../api/client'

// ── Icon / colour maps ────────────────────────────────────────────────────────

const ICONS: Record<string, React.ElementType> = {
  vocals: Mic, vocal: Mic,
  soprano: Mic, alto: Mic, tenor: Mic, bass_voice: Mic, 'bass voice': Mic,
  drums: Drum, drum: Drum,
  kick: Drum, snare: Drum, hihat: Drum, 'hi-hat': Drum, cymbal: Drum, toms: Drum,
  bass: Music,
  guitar: Guitar, lead_guitar: Guitar, acoustic: Guitar, 'acoustic guitar': Guitar,
  piano: Piano,
  other: LayoutGrid,
}

const ACCENTS: Record<string, string> = {
  vocals:    '#ec4899', soprano: '#f472b6', alto: '#c084fc', tenor: '#818cf8', bass_voice: '#60a5fa',
  drums:     '#f59e0b', kick:    '#f97316', snare: '#eab308', hihat: '#84cc16', cymbal: '#2dd4bf', toms: '#f87171',
  bass:      '#3b82f6',
  guitar:    '#10b981', lead_guitar: '#10b981', acoustic: '#34d399',
  piano:     '#8b5cf6',
  other:     '#6b7280',
}

const GROUP_ACCENT: Record<string, string> = {
  vocals:      '#ec4899',
  drums:       '#f59e0b',
  instruments: '#10b981',
}

function getKey(name: string) { return name.toLowerCase().replace(/ /g, '_') }
function accent(name: string) { return ACCENTS[getKey(name)] ?? '#6b7280' }

// ── Time formatting ───────────────────────────────────────────────────────────

function fmt(s: number): string {
  if (!isFinite(s) || s < 0) s = 0
  const m = Math.floor(s / 60)
  const sec = Math.floor(s % 60)
  return `${m}:${sec.toString().padStart(2, '0')}`
}

// ── Seekbar (draggable) ───────────────────────────────────────────────────────

interface SeekbarProps {
  currentTime: number
  duration:    number
  onSeek:      (t: number) => void
  color?:      string
  thin?:       boolean
}

function Seekbar({ currentTime, duration, onSeek, color = '#6366f1', thin }: SeekbarProps) {
  const barRef = useRef<HTMLDivElement>(null)
  const dragging = useRef(false)

  const toTime = (e: MouseEvent | React.MouseEvent): number => {
    const bar = barRef.current
    if (!bar || !duration) return 0
    const { left, width } = bar.getBoundingClientRect()
    return Math.max(0, Math.min(1, (e.clientX - left) / width)) * duration
  }

  const onMouseDown = (e: React.MouseEvent) => {
    dragging.current = true
    onSeek(toTime(e))

    const onMove = (me: MouseEvent) => { if (dragging.current) onSeek(toTime(me)) }
    const onUp   = () => { dragging.current = false; window.removeEventListener('mousemove', onMove); window.removeEventListener('mouseup', onUp) }
    window.addEventListener('mousemove', onMove)
    window.addEventListener('mouseup',   onUp)
  }

  const pct = duration ? Math.min(100, (currentTime / duration) * 100) : 0

  return (
    <div
      ref={barRef}
      onMouseDown={onMouseDown}
      className={`relative w-full ${thin ? 'h-1' : 'h-2'} rounded-full bg-white/8 cursor-pointer group/seek`}
    >
      {/* Filled portion */}
      <div
        className="absolute inset-y-0 left-0 rounded-full transition-none"
        style={{ width: `${pct}%`, background: color }}
      />
      {/* Thumb */}
      <div
        className="absolute top-1/2 -translate-y-1/2 -translate-x-1/2 w-3 h-3 rounded-full shadow opacity-0 group-hover/seek:opacity-100 transition-opacity"
        style={{ left: `${pct}%`, background: color }}
      />
    </div>
  )
}

// ── Volume knob (compact slider) ──────────────────────────────────────────────

function VolKnob({ value, onChange, color }: { value: number; onChange: (v: number) => void; color?: string }) {
  return (
    <div className="flex items-center gap-1.5 min-w-[80px]">
      <Volume2 size={11} className="text-white/30 shrink-0" />
      <input
        type="range" min={0} max={1} step={0.01} value={value}
        onChange={e => onChange(Number(e.target.value))}
        className="flex-1 h-1 cursor-pointer appearance-none rounded-full"
        style={{ accentColor: color ?? '#6366f1' }}
      />
    </div>
  )
}

// ── Waveform bars (decorative + playhead) ────────────────────────────────────

function WaveformBars({ active, color, progress }: { active: boolean; color: string; progress: number }) {
  // Static heights generated deterministically from index
  const bars = Array.from({ length: 28 }, (_, i) =>
    22 + Math.sin(i * 1.1) * 14 + Math.cos(i * 0.7) * 10
  )
  return (
    <div className="relative h-7 flex items-end gap-px overflow-hidden rounded">
      {bars.map((h, i) => {
        const played = i / bars.length < progress
        return (
          <div
            key={i}
            className="flex-1 rounded-sm transition-colors duration-75"
            style={{
              height: `${h}%`,
              background: played ? color : 'rgba(255,255,255,0.08)',
              opacity: active ? 1 : 0.5,
            }}
          />
        )
      })}
    </div>
  )
}

// ── Track row (individual stem) ───────────────────────────────────────────────

interface TrackRowProps {
  stem:        StemInfo
  engine:      ReturnType<typeof useAudioEngine>
  compact?:    boolean
}

function TrackRow({ stem, engine, compact }: TrackRowProps) {
  const { playing, currentTime, duration, scope, stemState, loadingState,
          setStemVolume, toggleMute, play, pause, isStemActive } = engine

  const st = stemState[stem.filename] ?? { volume: 1, muted: false }
  const isActive   = isStemActive(stem.filename)
  const isSolo     = scope === `solo:${stem.filename}`
  const isPlaying  = playing && isActive && !st.muted
  const ac         = accent(stem.name)
  const Icon       = ICONS[getKey(stem.name)] ?? Music
  const progress   = duration ? currentTime / duration : 0
  const loadState  = loadingState[stem.filename] ?? 'loading'

  const onSolo = () => {
    if (isSolo && playing) { pause(); return }
    play(`solo:${stem.filename}`)
  }

  return (
    <div
      className={`flex items-center gap-3 px-4 ${compact ? 'py-2' : 'py-2.5'}
        rounded-xl transition-colors
        ${isActive && playing ? 'bg-white/4' : 'hover:bg-white/3'}`}
    >
      {/* Activity dot + icon */}
      <div className="relative shrink-0">
        <div
          className="w-7 h-7 rounded-lg flex items-center justify-center"
          style={{ background: `${ac}18`, border: `1px solid ${ac}30` }}
        >
          <Icon size={13} style={{ color: ac }} />
        </div>
        {isPlaying && (
          <span
            className="absolute -top-0.5 -right-0.5 w-2 h-2 rounded-full animate-pulse"
            style={{ background: ac }}
          />
        )}
      </div>

      {/* Name */}
      <div className="w-24 shrink-0">
        <p className={`text-xs font-medium truncate ${isActive ? 'text-white/90' : 'text-white/55'}`}>
          {stem.name}
        </p>
      </div>

      {/* Mute button */}
      <button
        onClick={() => toggleMute(stem.filename)}
        title={st.muted ? 'Unmute' : 'Mute'}
        className={`w-6 h-6 rounded-md shrink-0 flex items-center justify-center text-xs font-bold transition-all ${
          st.muted
            ? 'bg-red-500/30 text-red-400 border border-red-500/40'
            : 'bg-white/6 text-white/40 hover:bg-white/10 hover:text-white/70 border border-white/8'
        }`}
      >
        {st.muted ? <VolumeX size={10} /> : <span className="text-[10px]">M</span>}
      </button>

      {/* Solo button */}
      <button
        onClick={onSolo}
        title="Solo this stem"
        className={`w-6 h-6 rounded-md shrink-0 flex items-center justify-center text-[10px] font-bold transition-all ${
          isSolo
            ? 'bg-amber-500/30 text-amber-400 border border-amber-500/40'
            : 'bg-white/6 text-white/40 hover:bg-white/10 hover:text-white/70 border border-white/8'
        }`}
      >
        S
      </button>

      {/* Volume fader */}
      <div className="flex items-center gap-1.5 w-20 shrink-0">
        <Volume2 size={10} className="text-white/25 shrink-0" />
        <input
          type="range" min={0} max={1} step={0.01} value={st.volume}
          onChange={e => setStemVolume(stem.filename, Number(e.target.value))}
          className="flex-1 h-0.5 cursor-pointer"
          style={{ accentColor: ac }}
        />
      </div>

      {/* Waveform / loading state */}
      <div className="flex-1 min-w-0">
        {loadState === 'loading' ? (
          <div className="h-7 flex items-center gap-2">
            <Loader2 size={12} className="animate-spin shrink-0" style={{ color: ac }} />
            <div className="flex-1 h-1 rounded-full bg-white/8 overflow-hidden">
              <div
                className="h-full rounded-full animate-pulse"
                style={{ width: '60%', background: `${ac}60` }}
              />
            </div>
            <span className="text-[10px] text-white/25 shrink-0">loading…</span>
          </div>
        ) : loadState === 'error' ? (
          <div className="h-7 flex items-center gap-1.5">
            <AlertCircle size={12} className="text-red-400 shrink-0" />
            <span className="text-[10px] text-red-400">failed to load</span>
          </div>
        ) : (
          <WaveformBars active={isPlaying} color={ac} progress={progress} />
        )}
      </div>
    </div>
  )
}

// ── Group section (Vocals / Drums) ────────────────────────────────────────────

interface GroupSectionProps {
  label:       string
  group:       string
  stems:       StemInfo[]
  engine:      ReturnType<typeof useAudioEngine>
}

function GroupSection({ label, group, stems, engine }: GroupSectionProps) {
  const [open, setOpen]       = useState(true)
  const [secVol, setSecVol]   = useState(1)
  const ac = GROUP_ACCENT[group] ?? '#6366f1'

  const { playing, scope, play, pause } = engine
  const isSecActive   = scope === `section:${group}` && playing
  const isAnyActive   = engine.activeStemFilenames.some(f => stems.some(s => s.filename === f))

  const onSectionPlay = () => {
    if (isSecActive) { pause(); return }
    play(`section:${group}`)
  }

  // Section volume = adjust all stems in this group simultaneously
  const handleSecVol = (v: number) => {
    setSecVol(v)
    stems.forEach(s => engine.setStemVolume(s.filename, v))
  }

  return (
    <div
      className="rounded-xl border overflow-hidden"
      style={{ borderColor: `${ac}25`, background: `${ac}08` }}
    >
      {/* Group header — clicking the left portion or the chevron toggles collapse.
           The controls area (volume + play button) stops propagation so they
           don't accidentally collapse the section. */}
      <div className="flex items-center gap-2 px-4 py-3 select-none">

        {/* Left clickable area → toggle collapse */}
        <div
          className="flex items-center gap-2 flex-1 cursor-pointer min-w-0"
          onClick={() => setOpen(o => !o)}
        >
          <div
            className="w-2 h-2 rounded-full shrink-0"
            style={{ background: isAnyActive && playing ? ac : `${ac}40` }}
          />
          <span className="text-xs font-semibold uppercase tracking-wider" style={{ color: ac }}>
            {label}
          </span>
          <span className="text-xs text-white/30">{stems.length} stems</span>
        </div>

        {/* Controls — stopPropagation so they never collapse the section */}
        <div className="flex items-center gap-2 shrink-0" onClick={e => e.stopPropagation()}>
          <VolKnob value={secVol} onChange={handleSecVol} color={ac} />

          <button
            onClick={onSectionPlay}
            className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-xs font-medium transition-all border"
            style={isSecActive
              ? { background: `${ac}25`, borderColor: `${ac}40`, color: ac }
              : { background: 'rgba(255,255,255,0.04)', borderColor: 'rgba(255,255,255,0.08)', color: 'rgba(255,255,255,0.5)' }
            }
          >
            {isSecActive ? <><Pause size={10} /> Pause</> : <><Play size={10} /> Play {label}</>}
          </button>
        </div>

        {/* Chevron — outside the stopProp div so it toggles collapse */}
        <ChevronDown
          size={14}
          onClick={() => setOpen(o => !o)}
          className={`text-white/30 transition-transform cursor-pointer shrink-0 ${open ? 'rotate-180' : ''}`}
        />
      </div>

      {/* Track rows */}
      <AnimatePresence initial={false}>
        {open && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.2 }}
            className="overflow-hidden border-t border-white/5"
          >
            {stems.map(s => (
              <TrackRow key={s.filename} stem={s} engine={engine} compact />
            ))}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}

// ── Master Transport Bar ──────────────────────────────────────────────────────

function scopeLabel(scope: string, stems: StemInfo[]): string {
  if (scope === 'all') return 'All Stems'
  if (scope.startsWith('section:')) return scope.slice(8).charAt(0).toUpperCase() + scope.slice(9)
  if (scope.startsWith('solo:')) {
    const fn = scope.slice(5)
    const stem = stems.find(s => s.filename === fn)
    return stem ? stem.name : 'Solo'
  }
  return 'All Stems'
}

interface TransportProps {
  engine:  ReturnType<typeof useAudioEngine>
  stems:   StemInfo[]
  jobFilename?: string
}

function Transport({ engine, stems, jobFilename }: TransportProps) {
  const { playing, currentTime, duration, masterVolume, waitingForChunks,
          scope, play, pause, stop, seek, setMasterVolume, togglePlay } = engine

  const isAll = scope === 'all'

  return (
    <div className="rounded-2xl border border-white/8 bg-white/3 backdrop-blur-sm p-5">
      {/* Top row: title + scope indicator */}
      <div className="flex items-center justify-between mb-4">
        <div className="flex items-center gap-2">
          <Headphones size={15} className="text-white/40" />
          <span className="text-sm font-semibold text-white/80 truncate max-w-[200px]">
            {jobFilename ?? 'Stems'}
          </span>
          <span className="text-xs text-white/25">{stems.length} tracks</span>
        </div>
        <div className="flex items-center gap-1.5 text-xs text-white/40">
          {waitingForChunks ? (
            <>
              <Loader2 size={11} className="text-amber-400 animate-spin" />
              <span className="text-amber-400">Buffering next chunk…</span>
            </>
          ) : (
            <>
              <Radio size={11} className={playing ? 'text-emerald-400 animate-pulse' : ''} />
              <span>{playing ? `Playing: ${scopeLabel(scope, stems)}` : 'Paused'}</span>
            </>
          )}
        </div>
      </div>

      {/* Seekbar + time */}
      <div className="flex items-center gap-3 mb-4">
        <span className="text-xs tabular-nums text-white/50 w-10 text-right shrink-0">
          {fmt(currentTime)}
        </span>
        <div className="flex-1">
          <Seekbar
            currentTime={currentTime}
            duration={duration}
            onSeek={seek}
            color="#6366f1"
          />
        </div>
        <span className="text-xs tabular-nums text-white/30 w-10 shrink-0">
          {fmt(duration)}
        </span>
      </div>

      {/* Controls row */}
      <div className="flex items-center gap-3">
        {/* Stop */}
        <button
          onClick={stop}
          title="Stop & rewind"
          className="w-8 h-8 rounded-xl bg-white/5 border border-white/8 hover:bg-white/10 text-white/40 hover:text-white/80 flex items-center justify-center transition-all"
        >
          <Square size={12} />
        </button>

        {/* Play All / Pause */}
        <button
          onClick={() => togglePlay('all')}
          className={`flex items-center gap-2 px-4 py-2 rounded-xl text-sm font-semibold transition-all border ${
            playing && isAll
              ? 'bg-indigo-500/25 border-indigo-500/40 text-indigo-300'
              : 'bg-indigo-600 border-indigo-500 text-white hover:bg-indigo-500'
          }`}
        >
          {playing && isAll
            ? <><Pause size={14} /> Pause All</>
            : <><Play  size={14} /> Play All</>
          }
        </button>

        {/* Pause (when playing non-all scope) */}
        {playing && !isAll && (
          <button
            onClick={pause}
            className="flex items-center gap-2 px-3 py-2 rounded-xl text-xs font-medium bg-white/6 border border-white/10 text-white/60 hover:bg-white/10 transition-all"
          >
            <Pause size={12} /> Pause
          </button>
        )}

        <div className="flex-1" />

        {/* Master volume */}
        <div className="flex items-center gap-2 w-36">
          <Volume2 size={13} className="text-white/35 shrink-0" />
          <input
            type="range" min={0} max={1} step={0.01} value={masterVolume}
            onChange={e => setMasterVolume(Number(e.target.value))}
            className="flex-1 h-1 cursor-pointer"
            style={{ accentColor: '#6366f1' }}
          />
          <span className="text-xs text-white/30 w-6 tabular-nums">
            {Math.round(masterVolume * 100)}
          </span>
        </div>
      </div>
    </div>
  )
}

// ── Export / Render panel ─────────────────────────────────────────────────────

type RenderState = 'idle' | 'rendering' | 'done' | 'unavailable' | 'error'

interface ExportPanelProps {
  jobId: string
}

function ExportPanel({ jobId }: ExportPanelProps) {
  const [format, setFormat]         = useState<RenderFormat>('wav')
  const [bitDepth, setBitDepth]     = useState<16 | 24>(24)
  const [state, setState]           = useState<RenderState>('idle')
  const [progress, setProgress]     = useState(0)
  const [stage, setStage]           = useState('')
  const [renderId, setRenderId]     = useState('')
  const [errorMsg, setErrorMsg]     = useState('')
  const unsubRef = useRef<(() => void) | null>(null)

  const startExport = async () => {
    setState('rendering')
    setProgress(0)
    setErrorMsg('')
    try {
      const res = await triggerRender(jobId, {
        output_format:    format,
        output_bit_depth: bitDepth,
      })
      if (res.status === 'exporter_unavailable') {
        setState('unavailable')
        return
      }
      setRenderId(res.render_id)
      // Subscribe to SSE progress
      unsubRef.current = subscribeToRender(
        res.render_id,
        (p: RenderProgress) => {
          setProgress(Math.round(p.progress_pct))
          setStage(p.stage)
          if (p.is_final) {
            if (p.error) { setState('error'); setErrorMsg(p.error) }
            else setState('done')
          }
        },
        () => {
          if (state === 'rendering') setState('done')
        }
      )
    } catch (e: any) {
      setState('error')
      setErrorMsg(e?.response?.data?.detail ?? String(e))
    }
  }

  // Cleanup SSE on unmount
  useEffect(() => () => { unsubRef.current?.() }, [])

  const reset = () => { setState('idle'); setProgress(0); setRenderId('') }

  return (
    <div className="rounded-2xl border border-white/6 bg-white/2 px-4 py-3">
      <div className="flex items-center gap-2 mb-3">
        <FileAudio size={13} className="text-white/35" />
        <span className="text-xs font-semibold text-white/55 uppercase tracking-wider">Export Mix</span>
      </div>

      {state === 'idle' && (
        <div className="flex items-center gap-3 flex-wrap">
          {/* Format */}
          <div className="flex items-center gap-1.5">
            <span className="text-xs text-white/30">Format</span>
            <select
              value={format}
              onChange={e => setFormat(e.target.value as RenderFormat)}
              className="text-xs bg-white/6 border border-white/10 rounded-lg px-2 py-1 text-white/70 cursor-pointer"
            >
              <option value="wav">WAV</option>
              <option value="flac">FLAC</option>
              <option value="mp3">MP3</option>
            </select>
          </div>
          {/* Bit depth */}
          {format !== 'mp3' && (
            <div className="flex items-center gap-1.5">
              <span className="text-xs text-white/30">Depth</span>
              <select
                value={bitDepth}
                onChange={e => setBitDepth(Number(e.target.value) as 16 | 24)}
                className="text-xs bg-white/6 border border-white/10 rounded-lg px-2 py-1 text-white/70 cursor-pointer"
              >
                <option value={16}>16-bit</option>
                <option value={24}>24-bit</option>
              </select>
            </div>
          )}
          <button
            onClick={startExport}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-indigo-600 hover:bg-indigo-500 text-white border border-indigo-500 transition-all ml-auto"
          >
            <Download size={11} /> Render &amp; Export
          </button>
        </div>
      )}

      {state === 'rendering' && (
        <div className="space-y-2">
          <div className="flex items-center gap-2 text-xs text-white/50">
            <Loader2 size={12} className="animate-spin text-indigo-400" />
            <span>{stage || 'Rendering…'}</span>
            <span className="ml-auto tabular-nums text-indigo-400">{progress}%</span>
          </div>
          <div className="h-1 rounded-full bg-white/8">
            <div
              className="h-full rounded-full bg-gradient-to-r from-indigo-500 to-violet-500 transition-all duration-500"
              style={{ width: `${progress}%` }}
            />
          </div>
        </div>
      )}

      {state === 'done' && (
        <div className="flex items-center gap-3">
          <span className="text-xs text-emerald-400">Render complete!</span>
          <a
            href={renderDownloadUrl(renderId)}
            download
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-emerald-600 hover:bg-emerald-500 text-white border border-emerald-500 transition-all ml-auto"
          >
            <Download size={11} /> Download
          </a>
          <button onClick={reset} className="text-xs text-white/30 hover:text-white/60">
            New export
          </button>
        </div>
      )}

      {state === 'unavailable' && (
        <p className="text-xs text-amber-400">
          Exporter service is not running. Start it via <code className="text-amber-300">./start.sh</code>.
        </p>
      )}

      {state === 'error' && (
        <div className="flex items-center gap-3">
          <span className="text-xs text-red-400 flex-1 truncate">{errorMsg || 'Render failed'}</span>
          <button onClick={reset} className="text-xs text-white/40 hover:text-white/70 shrink-0">Retry</button>
        </div>
      )}
    </div>
  )
}

// ── StemPlayer (root) ─────────────────────────────────────────────────────────

interface Props {
  jobId:        string
  stems:        StemInfo[]
  jobFilename?: string
  jobComplete?: boolean
}

export function StemPlayer({ jobId, stems, jobFilename, jobComplete = false }: Props) {
  const engine = useAudioEngine(stems, jobId, jobComplete)

  if (!stems.length) return null

  // ── Group stems by section ──────────────────────────────────────────────────
  const voiceStems  = stems.filter(s => s.group === 'vocals')
  const drumStems   = stems.filter(s => s.group === 'drums')
  const instrStems  = stems.filter(s => s.group === 'instruments')
  const standalones = stems.filter(s => !s.group || s.group === 'main')

  return (
    <div className="space-y-4">
      {/* Master transport */}
      <Transport engine={engine} stems={stems} jobFilename={jobFilename} />

      {/* Track list */}
      <div className="space-y-2">

        {/* Vocals section — always shown if vocals stem exists */}
        {voiceStems.length > 0 && (
          <GroupSection
            label="Vocals"
            group="vocals"
            stems={voiceStems}
            engine={engine}
          />
        )}

        {/* Drums section — always shown if drums stem exists */}
        {drumStems.length > 0 && (
          <GroupSection
            label="Drums"
            group="drums"
            stems={drumStems}
            engine={engine}
          />
        )}

        {/* Instruments section (guitar, piano, other) */}
        {instrStems.length > 0 && (
          <GroupSection
            label="Instruments"
            group="instruments"
            stems={instrStems}
            engine={engine}
          />
        )}

        {/* Standalone stems (bass) */}
        {standalones.map(stem => (
          <div key={stem.filename} className="rounded-xl border border-white/6 bg-white/2">
            <TrackRow stem={stem} engine={engine} />
          </div>
        ))}

      </div>

      {/* Export panel */}
      <ExportPanel jobId={jobId} />
    </div>
  )
}
