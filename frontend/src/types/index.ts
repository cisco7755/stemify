export type SeparationMethod = 'optimized' | 'demucs'
export type JobStatus = 'queued' | 'processing' | 'completed' | 'failed'

export interface StemInfo {
  name: string
  filename: string
  size_bytes: number
  group?: string          // 'main' | 'vocals' | 'drums' | folder name
  duration?: number
  sample_rate?: number
  channels?: number
}

export interface Job {
  id: string
  filename: string
  method: SeparationMethod
  demucs_model?: string
  status: JobStatus
  progress: number
  message: string
  stems: StemInfo[]
  created_at: string
  updated_at: string
  error?: string
}

export interface DemucsModel {
  id: string
  name: string
  description: string
  stems: string[]
  quality: string
  speed: string
}

// ── Render / Export types ─────────────────────────────────────────────────────

export type RenderFormat = 'wav' | 'flac' | 'mp3' | 'mp4'

export interface RenderOptions {
  output_format:    RenderFormat
  output_bit_depth: 16 | 24 | 32
  output_sample_rate?: number
  // Per-stem overrides — leave empty to render all stems at current engine state
  stem_gains?: Record<string, number>   // filename → gain 0–1
  stem_muted?: Record<string, boolean>
}

export interface RenderProgress {
  render_id:    string
  chunk_index:  number
  total_chunks: number
  progress_pct: number
  stage:        string   // 'loading' | 'mixing' | 'encoding' | 'done' | 'error'
  output_ref?:  string
  is_final:     boolean
  error?:       string
}
