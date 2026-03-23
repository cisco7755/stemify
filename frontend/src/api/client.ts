import axios from 'axios'
import type { Job, DemucsModel, RenderOptions, RenderProgress } from '../types'

const api = axios.create({ baseURL: '' })

// ── Core job API (existing backend, port 8000) ────────────────────────────────

export async function fetchJobs(): Promise<Job[]> {
  const { data } = await api.get('/api/jobs')
  return data
}

export async function fetchJob(id: string): Promise<Job> {
  const { data } = await api.get(`/api/jobs/${id}`)
  return data
}

export async function createJob(
  file: File,
  method: string,
  demucsModel?: string
): Promise<Job> {
  const form = new FormData()
  form.append('file', file)
  form.append('method', method)
  if (demucsModel) form.append('demucs_model', demucsModel)
  const { data } = await api.post('/api/jobs', form)
  return data
}

export async function deleteJob(id: string): Promise<void> {
  await api.delete(`/api/jobs/${id}`)
}

export function stemDownloadUrl(jobId: string, filename: string): string {
  return `/api/jobs/${jobId}/stems/${filename}`
}

/** URL for a specific stem chunk (OGG segment). */
export function stemChunkUrl(jobId: string, stemId: string, chunkIndex: number): string {
  return `/api/jobs/${jobId}/stems/${stemId}/chunk/${chunkIndex}`
}

export interface StemChunkEvent {
  stem_id:        string
  chunk_index:    number
  start_time_sec: number
  duration_sec:   number
}

/**
 * Subscribe to SSE chunk_ready events for a job.
 * Fires onChunk as each 30-second stem segment becomes available.
 * Returns unsubscribe function.
 */
export function subscribeToStemChunks(
  jobId:   string,
  onChunk: (e: StemChunkEvent) => void,
  onDone?: () => void,
): () => void {
  const es = new EventSource(`/api/jobs/${jobId}/chunks-stream`)
  es.addEventListener('chunk_ready', (e: MessageEvent) => {
    try { onChunk(JSON.parse(e.data)) } catch {}
  })
  es.addEventListener('ping', () => {})
  es.onerror = () => { es.close(); onDone?.() }
  return () => es.close()
}

export async function fetchModels(): Promise<DemucsModel[]> {
  const { data } = await api.get('/api/models')
  return data.models
}

export async function fetchHealth() {
  const { data } = await api.get('/health')
  return data
}

/** SSE progress stream for a separation job (existing backend). */
export function subscribeToJob(
  jobId: string,
  onEvent: (data: Partial<Job>) => void,
  onDone?: () => void
): () => void {
  const es = new EventSource(`/api/jobs/${jobId}/stream`)

  es.addEventListener('progress', (e: MessageEvent) => {
    try {
      const parsed = JSON.parse(e.data)
      if (parsed.ping) return
      onEvent(parsed)
      if (parsed.status === 'completed' || parsed.status === 'failed') {
        es.close()
        onDone?.()
      }
    } catch {}
  })

  es.onerror = () => {
    es.close()
    onDone?.()
  }

  return () => es.close()
}

// ── Orchestrator WebSocket (real-time job status) ─────────────────────────────

/**
 * Open an Orchestrator WebSocket to watch job progress.
 * Falls back silently if Orchestrator is not running.
 * Returns an unsubscribe function.
 */
export function watchJobOrchestrator(
  jobId: string,
  onUpdate: (data: Partial<Job>) => void,
  onDone?: () => void
): () => void {
  let ws: WebSocket | null = null
  let closed = false

  try {
    const proto = location.protocol === 'https:' ? 'wss' : 'ws'
    ws = new WebSocket(`${proto}://${location.host}/orch-ws/ws/jobs/${jobId}`)

    ws.onmessage = (e) => {
      try {
        const d = JSON.parse(e.data)
        if (d.ping) return
        // Map Orchestrator fields → Job fields
        const update: Partial<Job> = {
          status:   _mapOrchestratorStatus(d.status),
          progress: d.progress ?? 0,
          message:  d.message ?? '',
          error:    d.error   ?? undefined,
          stems:    _mapOrchestratorStems(d.stems),
        }
        onUpdate(update)
        if (d.status === 'COMPLETED' || d.status === 'FAILED' || d.status === 'CANCELLED') {
          onDone?.()
        }
      } catch {}
    }

    ws.onerror = () => { /* Orchestrator not running — silent */ }
    ws.onclose = () => { if (!closed) onDone?.() }
  } catch {}

  return () => {
    closed = true
    ws?.close()
  }
}

function _mapOrchestratorStatus(s: string): Job['status'] {
  if (s === 'COMPLETED') return 'completed'
  if (s === 'FAILED' || s === 'CANCELLED') return 'failed'
  if (s === 'RUNNING') return 'processing'
  return 'queued'
}

function _mapOrchestratorStems(stems?: unknown[]): Job['stems'] | undefined {
  if (!Array.isArray(stems) || !stems.length) return undefined
  return stems.map((s: any) => ({
    name:       _stemNameFromId(s.stem_id ?? ''),
    filename:   s.stem_id ?? '',
    size_bytes: 0,
    group:      _stemGroup(s.stem_id ?? ''),
  }))
}

function _stemNameFromId(id: string): string {
  return id.replace(/_/g, ' ').replace(/\b\w/g, c => c.toUpperCase())
}

function _stemGroup(id: string): string {
  if (id === 'vocals' || id.startsWith('vocal_') || id.startsWith('soprano') ||
      id.startsWith('alto') || id.startsWith('tenor') || id.startsWith('bass_voice')) return 'vocals'
  if (id === 'drums' || id.startsWith('drum_') || id === 'kick' || id === 'snare' ||
      id === 'hihat' || id === 'cymbal' || id === 'toms') return 'drums'
  if (id === 'guitar' || id === 'piano' || id === 'other') return 'instruments'
  return 'main'
}

// ── Render / Export API (Exporter service, port 8087) ─────────────────────────

export interface RenderStartResponse {
  render_id: string
  status:    string
}

/** Start a render job. stem_storage_refs maps filename → local path (set by backend). */
export async function startRender(
  jobId:    string,
  stems:    Array<{ stem_id: string; storage_ref: string }>,
  opts:     RenderOptions
): Promise<RenderStartResponse> {
  const body = {
    job_id:             jobId,
    stems:              stems.map(s => ({
      stem_id:     s.stem_id,
      storage_ref: s.storage_ref,
      gain_db:     0,
      muted:       false,
    })),
    output_format:      opts.output_format,
    output_bit_depth:   opts.output_bit_depth,
    output_sample_rate: opts.output_sample_rate ?? 44100,
    stream_progressive: false,
    checkpoint_interval: 10,
    master: {
      normalize:          true,
      limiter_ceiling_db: -1.0,
      compress:           true,
    },
  }
  const { data } = await api.post('/render-api/api/v1/render', body)
  return data
}

/** Trigger a render via the existing backend endpoint (proxies to Exporter). */
export async function triggerRender(
  jobId: string,
  opts:  RenderOptions
): Promise<RenderStartResponse> {
  const { data } = await api.post(`/api/jobs/${jobId}/render`, {
    output_format:    opts.output_format,
    output_bit_depth: opts.output_bit_depth,
  })
  return data
}

/** Subscribe to Exporter SSE render progress. Returns an unsubscribe function. */
export function subscribeToRender(
  renderId:    string,
  onProgress:  (p: RenderProgress) => void,
  onDone?:     () => void
): () => void {
  const es = new EventSource(`/render-api/api/v1/render/${renderId}/progress`)

  es.onmessage = (e) => {
    try {
      const p: RenderProgress = JSON.parse(e.data)
      onProgress(p)
      if (p.is_final) {
        es.close()
        onDone?.()
      }
    } catch {}
  }

  es.onerror = () => {
    es.close()
    onDone?.()
  }

  return () => es.close()
}

/** URL to download a completed render. */
export function renderDownloadUrl(renderId: string): string {
  return `/render-api/api/v1/render/${renderId}/download`
}

/** Cancel an in-progress render. */
export async function cancelRender(renderId: string): Promise<void> {
  await api.post(`/render-api/api/v1/render/${renderId}/cancel`)
}
