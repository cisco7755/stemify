/**
 * useAudioEngine — Streaming Web Audio API engine
 *
 * YouTube-style streaming: each stem is delivered in 30-second OGG chunks.
 * Playback starts as soon as the first chunk of any stem is ready.
 * Subsequent chunks are scheduled ahead-of-time at their correct wall-clock
 * position so there is never a gap between segments.
 *
 * Key design
 * ──────────
 * • AudioContext master clock  — zero drift between stems
 * • Per-chunk AudioBufferSourceNode — each 30s segment is its own source node,
 *   scheduled at (ctx.currentTime + chunkStartTimeSec - currentOffset)
 * • Chunk SSE subscription  — `subscribeToStemChunks` fires for every new
 *   segment; we fetch, decode, and schedule it on the fly
 * • Seek / pause / stop all work across chunk boundaries
 */

import { useEffect, useRef, useCallback, useState } from 'react'
import type { StemInfo } from '../types'
import { stemChunkUrl, subscribeToStemChunks, type StemChunkEvent } from '../api/client'

export type Scope = 'all' | `section:${string}` | `solo:${string}`

export interface StemAudioState {
  volume: number
  muted:  boolean
}

export interface AudioEngine {
  playing:      boolean
  currentTime:  number
  duration:     number
  masterVolume: number
  scope:        Scope

  loadingState:      Record<string, 'loading' | 'ready' | 'error'>
  waitingForChunks:  boolean

  play:            (scope?: Scope) => void
  pause:           () => void
  stop:            () => void
  seek:            (t: number) => void
  togglePlay:      (scope?: Scope) => void
  setMasterVolume: (v: number) => void

  stemState:      Record<string, StemAudioState>
  setStemVolume:  (filename: string, v: number) => void
  toggleMute:     (filename: string) => void

  activeStemFilenames: string[]
  isStemActive:        (filename: string) => boolean
}

// ── Engine state (all refs — never stale) ────────────────────────────────────

interface EngineState {
  playing:         boolean
  scope:           Scope
  activeFilenames: string[]
  offsetSec:       number   // track position at last play() call
  startedAt:       number   // audioCtx.currentTime at that moment
  duration:        number
  masterVolume:    number
  stemVolumes:     Record<string, number>
  stemMuted:       Record<string, boolean>
}

function makeEngine(): EngineState {
  return {
    playing: false, scope: 'all', activeFilenames: [],
    offsetSec: 0, startedAt: 0, duration: 0, masterVolume: 1,
    stemVolumes: {}, stemMuted: {},
  }
}

interface StemChunk {
  chunkIndex:   number
  startTimeSec: number
  durationSec:  number
  buffer:       AudioBuffer
}

// ─────────────────────────────────────────────────────────────────────────────

export function useAudioEngine(stems: StemInfo[], jobId: string, jobComplete = false): AudioEngine {

  // ── Web Audio graph ───────────────────────────────────────────────────────
  const ctxRef        = useRef<AudioContext | null>(null)
  const masterGainRef = useRef<GainNode | null>(null)
  const stemGainMap   = useRef<Map<string, GainNode>>(new Map())

  // ── Chunk store: stem_id → sorted array of decoded chunks ────────────────
  const stemChunks    = useRef<Map<string, StemChunk[]>>(new Map())
  // Active source nodes: key = `${stem}__${chunkIndex}`
  const activeSources = useRef<Map<string, AudioBufferSourceNode>>(new Map())

  // ── Engine state ──────────────────────────────────────────────────────────
  const engRef   = useRef<EngineState>(makeEngine())
  const stemsRef = useRef<StemInfo[]>(stems)
  const rafRef   = useRef<number>()

  useEffect(() => { stemsRef.current = stems }, [stems])

  // ── React render state ────────────────────────────────────────────────────
  const [playing,           setPlaying]          = useState(false)
  const [currentTime,       setCurrentTime]      = useState(0)
  const [duration,          setDuration]         = useState(0)
  const [masterVolume,      setMVState]          = useState(1)
  const [scope,             setScope]            = useState<Scope>('all')
  const [stemState,         setStemState]        = useState<Record<string, StemAudioState>>({})
  const [loadingState,      setLoadingState]     = useState<Record<string, 'loading' | 'ready' | 'error'>>({})
  const [waitingForChunks,  setWaitingForChunks] = useState(false)

  // Refs for values used inside callbacks (avoids stale closures)
  const jobCompleteRef  = useRef(jobComplete)
  const waitingRef      = useRef(false)
  useEffect(() => { jobCompleteRef.current = jobComplete }, [jobComplete])

  // ── AudioContext — lazy, created on first play gesture ───────────────────

  const getCtx = useCallback((): AudioContext => {
    if (!ctxRef.current) {
      const ctx    = new AudioContext()
      const master = ctx.createGain()
      master.gain.value = engRef.current.masterVolume
      master.connect(ctx.destination)
      ctxRef.current    = ctx
      masterGainRef.current = master
    }
    return ctxRef.current
  }, [])

  const getStemGain = useCallback((filename: string): GainNode => {
    if (!stemGainMap.current.has(filename)) {
      const ctx = getCtx()
      const g   = ctx.createGain()
      const eng = engRef.current
      g.gain.value = eng.stemMuted[filename] ? 0 : (eng.stemVolumes[filename] ?? 1)
      g.connect(masterGainRef.current!)
      stemGainMap.current.set(filename, g)
    }
    return stemGainMap.current.get(filename)!
  }, [getCtx])

  // ── Schedule a single chunk ───────────────────────────────────────────────
  //
  // currentOffset = the track position that corresponds to ctx.currentTime
  // chunk covers [chunk.startTimeSec, chunk.startTimeSec + chunk.durationSec)
  //
  // We start the source at:
  //   scheduleAt  = ctx.currentTime + max(0, chunk.startTimeSec - currentOffset)
  //   playFrom    = max(0, currentOffset - chunk.startTimeSec)  (seek into chunk)
  //   playDuration = chunk.durationSec - playFrom

  const scheduleChunk = useCallback((
    filename:      string,
    chunk:         StemChunk,
    currentOffset: number,
  ) => {
    const ctx = ctxRef.current!
    const key = `${filename}__${chunk.chunkIndex}`

    const chunkEnd = chunk.startTimeSec + chunk.durationSec
    if (chunkEnd <= currentOffset + 0.01) return  // already past

    const playFrom    = Math.max(0, currentOffset - chunk.startTimeSec)
    const playDuration = chunkEnd - chunk.startTimeSec - playFrom
    if (playDuration < 0.05) return

    const delay      = Math.max(0, chunk.startTimeSec - currentOffset)
    const scheduleAt = ctx.currentTime + delay

    // Stop any existing source for this chunk
    const prev = activeSources.current.get(key)
    if (prev) { try { prev.stop(0) } catch {} }

    const src = ctx.createBufferSource()
    src.buffer = chunk.buffer
    src.connect(getStemGain(filename))
    src.start(scheduleAt, playFrom, playDuration)
    activeSources.current.set(key, src)

    src.onended = () => {
      if (activeSources.current.get(key) === src)
        activeSources.current.delete(key)
    }
  }, [getStemGain])

  // Schedule all available chunks for one stem from a given offset
  const scheduleAllChunksForStem = useCallback((filename: string, currentOffset: number) => {
    const eng    = engRef.current
    if (eng.stemMuted[filename]) return
    const chunks = stemChunks.current.get(filename) ?? []
    chunks.forEach(chunk => scheduleChunk(filename, chunk, currentOffset))
  }, [scheduleChunk])

  // Stop all active sources for one stem
  const stopStem = useCallback((filename: string) => {
    activeSources.current.forEach((src, key) => {
      if (key.startsWith(`${filename}__`)) {
        try { src.stop(0) } catch {}
        activeSources.current.delete(key)
      }
    })
  }, [])

  // ── rAF tick ──────────────────────────────────────────────────────────────

  const tick = useCallback(() => {
    const eng = engRef.current
    if (!eng.playing || !ctxRef.current) return

    const t = ctxRef.current.currentTime - eng.startedAt
    setCurrentTime(t)

    if (eng.duration > 0 && t >= eng.duration - 0.05) {
      // Stop all active sources
      activeSources.current.forEach(src => { try { src.stop(0) } catch {} })
      activeSources.current.clear()
      eng.playing = false

      if (!jobCompleteRef.current) {
        // Job still running — pause in place, wait for next chunk
        eng.offsetSec = eng.duration   // stay at end of decoded audio
        waitingRef.current = true
        setWaitingForChunks(true)
        setPlaying(false)
        // Don't reset currentTime — keep showing where we are
      } else {
        // Job complete — full stop and rewind
        eng.offsetSec = 0
        setPlaying(false)
        setCurrentTime(0)
      }
      return
    }

    rafRef.current = requestAnimationFrame(tick)
  }, [])

  // ── Scope helpers ─────────────────────────────────────────────────────────

  const getActive = useCallback((s: Scope): string[] => {
    const all = stemsRef.current
    if (s === 'all') return all.map(st => st.filename)
    if (s.startsWith('section:')) {
      const grp = s.slice(8)
      return all.filter(st => st.group === grp).map(st => st.filename)
    }
    if (s.startsWith('solo:')) return [s.slice(5)]
    return []
  }, [])

  // ── Chunk SSE subscription ────────────────────────────────────────────────
  //
  // Whenever the backend publishes a new 30-second chunk for any stem,
  // we fetch the OGG, decode it, and (if already playing) schedule it.

  useEffect(() => {
    if (!jobId) return

    // Mark all known stems as loading
    stems.forEach(s => {
      setLoadingState(prev => prev[s.filename] ? prev : { ...prev, [s.filename]: 'loading' })
      setStemState(prev => prev[s.filename] ? prev : { ...prev, [s.filename]: { volume: 1, muted: false } })
    })

    const unsub = subscribeToStemChunks(jobId, async (evt: StemChunkEvent) => {
      const filename = evt.stem_id
      const url      = stemChunkUrl(jobId, filename, evt.chunk_index)

      try {
        const ctx = getCtx()
        const raw = await (await fetch(url)).arrayBuffer()
        const buf = await ctx.decodeAudioData(raw)

        const chunk: StemChunk = {
          chunkIndex:   evt.chunk_index,
          startTimeSec: evt.start_time_sec,
          durationSec:  evt.duration_sec,
          buffer:       buf,
        }

        // Store sorted by chunkIndex
        const arr = stemChunks.current.get(filename) ?? []
        arr[evt.chunk_index] = chunk
        stemChunks.current.set(filename, arr)

        // Update total duration
        const end = evt.start_time_sec + evt.duration_sec
        if (end > engRef.current.duration) {
          engRef.current.duration = end
          setDuration(end)
        }

        // Mark stem as ready
        setLoadingState(prev => ({ ...prev, [filename]: 'ready' }))
        setStemState(prev =>
          prev[filename] ? prev : { ...prev, [filename]: { volume: 1, muted: false } }
        )

        const eng = engRef.current

        if (waitingRef.current && !eng.playing && ctxRef.current) {
          // We were paused waiting for more audio — auto-resume from where we left off
          waitingRef.current = false
          setWaitingForChunks(false)

          const ctx = ctxRef.current
          if (ctx.state === 'suspended') ctx.resume()
          const offset = eng.offsetSec
          eng.playing   = true
          eng.startedAt = ctx.currentTime - offset

          // Schedule the new chunk for all active stems that have it
          eng.activeFilenames.forEach(fn => {
            const chunks = stemChunks.current.get(fn) ?? []
            chunks.forEach(c => {
              if (c.startTimeSec >= offset - 0.1) scheduleChunk(fn, c, offset)
            })
          })

          setPlaying(true)
          rafRef.current = requestAnimationFrame(tick)
        } else if (eng.playing && eng.activeFilenames.includes(filename) && !eng.stemMuted[filename] && ctxRef.current) {
          // Normal case: playing and new chunk arrived — schedule it
          const currentOffset = ctxRef.current.currentTime - eng.startedAt
          scheduleChunk(filename, chunk, currentOffset)
        }
      } catch {
        setLoadingState(prev => ({ ...prev, [filename]: 'error' }))
      }
    })

    return unsub
  }, [jobId, stems, getCtx, scheduleChunk])

  // ── play ──────────────────────────────────────────────────────────────────

  const play = useCallback((requestedScope?: Scope) => {
    const ctx = getCtx()
    if (ctx.state === 'suspended') ctx.resume()

    const eng       = engRef.current
    const s         = requestedScope ?? eng.scope
    const filenames = getActive(s)

    if (!filenames.length) return

    // Stop all current sources
    activeSources.current.forEach(src => { try { src.stop(0) } catch {} })
    activeSources.current.clear()
    if (rafRef.current) cancelAnimationFrame(rafRef.current)

    const offset = eng.offsetSec

    eng.playing         = true
    eng.scope           = s
    eng.activeFilenames = filenames
    eng.startedAt       = ctx.currentTime - offset

    // Schedule all already-decoded chunks for each active stem
    filenames.forEach(filename => {
      scheduleAllChunksForStem(filename, offset)
    })

    setPlaying(true)
    setScope(s)
    rafRef.current = requestAnimationFrame(tick)
  }, [getCtx, getActive, scheduleAllChunksForStem, tick])

  // ── pause ─────────────────────────────────────────────────────────────────

  const pause = useCallback(() => {
    const eng = engRef.current
    if (!eng.playing || !ctxRef.current) return

    eng.offsetSec = ctxRef.current.currentTime - eng.startedAt
    eng.playing   = false
    if (rafRef.current) cancelAnimationFrame(rafRef.current)

    activeSources.current.forEach(src => { try { src.stop(0) } catch {} })
    activeSources.current.clear()
    setPlaying(false)
  }, [])

  // ── stop ──────────────────────────────────────────────────────────────────

  const stop = useCallback(() => {
    const eng = engRef.current
    eng.playing   = false
    eng.offsetSec = 0
    if (rafRef.current) cancelAnimationFrame(rafRef.current)

    activeSources.current.forEach(src => { try { src.stop(0) } catch {} })
    activeSources.current.clear()
    setPlaying(false)
    setCurrentTime(0)
  }, [])

  // ── seek ──────────────────────────────────────────────────────────────────

  const seek = useCallback((t: number) => {
    const eng     = engRef.current
    const clamped = Math.max(0, Math.min(t, eng.duration || t))
    eng.offsetSec = clamped

    if (eng.playing && ctxRef.current) {
      // Stop all current sources
      activeSources.current.forEach(src => { try { src.stop(0) } catch {} })
      activeSources.current.clear()

      eng.startedAt = ctxRef.current.currentTime - clamped

      // Re-schedule all chunks from new position
      eng.activeFilenames.forEach(filename => {
        scheduleAllChunksForStem(filename, clamped)
      })
    }

    setCurrentTime(clamped)
  }, [scheduleAllChunksForStem])

  // ── togglePlay ────────────────────────────────────────────────────────────

  const togglePlay = useCallback((s?: Scope) => {
    if (engRef.current.playing) pause()
    else play(s)
  }, [play, pause])

  // ── setMasterVolume ───────────────────────────────────────────────────────

  const setMasterVolume = useCallback((v: number) => {
    engRef.current.masterVolume = v
    if (masterGainRef.current) masterGainRef.current.gain.value = v
    setMVState(v)
  }, [])

  // ── setStemVolume ─────────────────────────────────────────────────────────

  const setStemVolume = useCallback((filename: string, v: number) => {
    engRef.current.stemVolumes[filename] = v
    const g = stemGainMap.current.get(filename)
    if (g) g.gain.value = engRef.current.stemMuted[filename] ? 0 : v
    setStemState(prev => ({ ...prev, [filename]: { ...prev[filename], volume: v } }))
  }, [])

  // ── toggleMute ────────────────────────────────────────────────────────────

  const toggleMute = useCallback((filename: string) => {
    const eng      = engRef.current
    const nowMuted = !(eng.stemMuted[filename] ?? false)
    eng.stemMuted[filename] = nowMuted

    const g = stemGainMap.current.get(filename)
    if (g) g.gain.value = nowMuted ? 0 : (eng.stemVolumes[filename] ?? 1)

    if (!nowMuted && eng.playing && eng.activeFilenames.includes(filename) && ctxRef.current) {
      // Un-mute: reschedule all chunks for this stem
      const currentOffset = ctxRef.current.currentTime - eng.startedAt
      stopStem(filename)
      scheduleAllChunksForStem(filename, currentOffset)
    } else if (nowMuted) {
      stopStem(filename)
    }

    setStemState(prev => ({ ...prev, [filename]: { ...prev[filename], muted: nowMuted } }))
  }, [stopStem, scheduleAllChunksForStem])

  // ── isStemActive ──────────────────────────────────────────────────────────

  const isStemActive = useCallback((filename: string): boolean =>
    engRef.current.activeFilenames.includes(filename)
  , [])

  // ── Cleanup ───────────────────────────────────────────────────────────────

  useEffect(() => () => {
    if (rafRef.current) cancelAnimationFrame(rafRef.current)
    activeSources.current.forEach(src => { try { src.stop(0) } catch {} })
    ctxRef.current?.close()
  }, [])

  const activeStemFilenames = getActive(scope)

  return {
    playing, currentTime, duration, masterVolume, scope,
    loadingState, waitingForChunks,
    play, pause, stop, seek, togglePlay, setMasterVolume,
    stemState, setStemVolume, toggleMute,
    activeStemFilenames, isStemActive,
  }
}
