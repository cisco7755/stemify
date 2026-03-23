import { useJobs } from '../hooks/useJobs'
import { useUpload } from '../hooks/useUpload'
import { UploadZone } from '../components/UploadZone'
import { JobCard } from '../components/JobCard'
import { fetchModels } from '../api/client'
import { useEffect, useState } from 'react'
import type { DemucsModel, SeparationMethod } from '../types'
import { Scissors, Inbox } from 'lucide-react'

export function SeparatorPage() {
  const { jobs, addJob, removeJob } = useJobs()
  const [models, setModels] = useState<DemucsModel[]>([])
  const [method, setMethod] = useState<SeparationMethod>('optimized')
  const [selectedModel, setSelectedModel] = useState<string>('htdemucs_6s')

  const { upload, uploading, error } = useUpload({
    method,
    demucsModel: method === 'demucs' ? selectedModel : undefined,
    onJobCreated: addJob,
  })

  useEffect(() => { fetchModels().then(setModels).catch(() => {}) }, [])

  return (
    <div className="p-8 max-w-6xl mx-auto">
      <div className="mb-8">
        <h1 className="text-2xl font-bold text-white flex items-center gap-3">
          <Scissors size={22} className="text-indigo-400" />
          Separator
        </h1>
        <p className="text-sm text-white/40 mt-1">Upload a track and extract individual stems using neural networks</p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-5 gap-6">
        {/* Upload panel */}
        <div className="lg:col-span-2">
          <UploadZone
            onUpload={upload}
            uploading={uploading}
            error={error}
            models={models}
            method={method}
            onMethodChange={(m) => setMethod(m as SeparationMethod)}
            selectedModelId={selectedModel}
            onModelChange={setSelectedModel}
          />
        </div>

        {/* Jobs panel */}
        <div className="lg:col-span-3">
          <div className="flex items-center justify-between mb-4">
            <h2 className="text-sm font-semibold text-white/60 uppercase tracking-wider">Jobs</h2>
            <span className="text-xs text-white/30">{jobs.length} total</span>
          </div>

          {jobs.length === 0 ? (
            <div className="rounded-2xl border border-dashed border-white/8 bg-white/1 py-20 text-center">
              <Inbox size={32} className="text-white/10 mx-auto mb-3" />
              <p className="text-sm text-white/25">No jobs yet — upload a track to get started</p>
            </div>
          ) : (
            <div className="space-y-3">
              {jobs.map(job => (
                <JobCard
                  key={job.id}
                  job={job}
                  onDelete={removeJob}
                />
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
