import { useState, useCallback } from 'react'
import { createJob } from '../api/client'
import type { Job } from '../types'

interface UploadOptions {
  method: string
  demucsModel?: string
  onJobCreated: (job: Job) => void
}

export function useUpload({ method, demucsModel, onJobCreated }: UploadOptions) {
  const [uploading, setUploading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const upload = useCallback(async (file: File) => {
    setUploading(true)
    setError(null)
    try {
      const job = await createJob(file, method, demucsModel)
      onJobCreated(job)
    } catch (e: any) {
      const msg = e?.response?.data?.detail || e?.message || 'Upload failed'
      setError(msg)
    } finally {
      setUploading(false)
    }
  }, [method, demucsModel, onJobCreated])

  return { upload, uploading, error }
}
