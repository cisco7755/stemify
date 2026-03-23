import { useState, useEffect, useCallback, useRef } from 'react'
import type { Job } from '../types'
import {
  fetchJobs, deleteJob as apiDelete,
  subscribeToJob, watchJobOrchestrator,
} from '../api/client'

export function useJobs() {
  const [jobs, setJobs] = useState<Job[]>([])
  const [loading, setLoading] = useState(true)
  // Map of job_id → array of unsubscribe functions (SSE + WS)
  const subscriptions = useRef<Map<string, Array<() => void>>>(new Map())

  const load = useCallback(async () => {
    try {
      const data = await fetchJobs()
      setJobs(data)
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { load() }, [load])

  const upsertJob = useCallback((updated: Partial<Job> & { id: string }) => {
    setJobs(prev => {
      const idx = prev.findIndex(j => j.id === updated.id)
      if (idx === -1) return [updated as Job, ...prev]
      const next = [...prev]
      // Only merge non-empty stems arrays (don't clobber a full stems list with [])
      const mergedStems =
        updated.stems && updated.stems.length > 0
          ? updated.stems
          : next[idx].stems
      next[idx] = { ...next[idx], ...updated, stems: mergedStems }
      return next
    })
  }, [])

  const addJob = useCallback((job: Job) => {
    upsertJob(job)

    const unsubs: Array<() => void> = []

    // 1. Primary: SSE from existing backend (always available)
    const sseUnsub = subscribeToJob(
      job.id,
      (data) => upsertJob({ id: job.id, ...data }),
      () => {
        const arr = subscriptions.current.get(job.id) ?? []
        subscriptions.current.set(job.id, arr.filter(u => u !== sseUnsub))
      }
    )
    unsubs.push(sseUnsub)

    // 2. Enhancement: Orchestrator WebSocket (richer stem info when Orchestrator running)
    const orchUnsub = watchJobOrchestrator(
      job.id,
      (data) => {
        // Only merge status/progress from Orchestrator; don't overwrite stems
        // if the existing backend already returned them
        upsertJob({
          id:       job.id,
          status:   data.status,
          progress: data.progress,
          message:  data.message,
          error:    data.error,
          ...(data.stems && data.stems.length > 0 ? { stems: data.stems } : {}),
        })
      },
    )
    unsubs.push(orchUnsub)

    subscriptions.current.set(job.id, unsubs)
  }, [upsertJob])

  const removeJob = useCallback(async (id: string) => {
    subscriptions.current.get(id)?.forEach(u => u())
    subscriptions.current.delete(id)
    await apiDelete(id)
    setJobs(prev => prev.filter(j => j.id !== id))
  }, [])

  // Cleanup on unmount
  useEffect(() => {
    return () => {
      subscriptions.current.forEach(unsubs => unsubs.forEach(u => u()))
    }
  }, [])

  return { jobs, loading, addJob, removeJob, reload: load }
}
