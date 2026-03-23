import { useCallback, useState } from 'react'
import { useDropzone } from 'react-dropzone'
import { motion, AnimatePresence } from 'framer-motion'
import { Upload, Music, Zap, Cpu, ChevronDown } from 'lucide-react'
import type { DemucsModel } from '../types'

interface Props {
  onUpload: (file: File) => void
  loading?: boolean
  uploading?: boolean
  method: string
  demucsModel?: string
  selectedModelId?: string
  models: DemucsModel[]
  onMethodChange: (m: string) => void
  onDemucsModelChange?: (m: string) => void
  onModelChange?: (m: string) => void
  error: string | null
}

export function UploadZone({
  onUpload, loading, uploading: _uploading, method,
  demucsModel, selectedModelId, models,
  onMethodChange, onDemucsModelChange, onModelChange, error,
}: Props) {
  const uploading = loading ?? _uploading ?? false
  const activeModelId = selectedModelId ?? demucsModel ?? models[0]?.id
  const setModel = (id: string) => { onModelChange?.(id); onDemucsModelChange?.(id) }
  const [modelOpen, setModelOpen] = useState(false)

  const onDrop = useCallback((accepted: File[]) => {
    if (accepted[0]) onUpload(accepted[0])
  }, [onUpload])

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop,
    accept: { 'audio/*': ['.mp3', '.wav', '.flac', '.m4a', '.ogg', '.aac'] },
    multiple: false,
    disabled: uploading,
  })

  const selectedModel = models.find(m => m.id === activeModelId) || models[0]

  return (
    <div className="space-y-5">
      {/* Method selector */}
      <div className="flex gap-3">
        <button
          onClick={() => onMethodChange('optimized')}
          className={`flex-1 flex items-center gap-3 p-4 rounded-xl border transition-all duration-200 ${
            method === 'optimized'
              ? 'border-indigo-500/60 bg-indigo-500/10 text-indigo-300'
              : 'border-white/7 bg-white/2 text-white/50 hover:border-white/15 hover:text-white/70'
          }`}
        >
          <div className={`p-2 rounded-lg ${method === 'optimized' ? 'bg-indigo-500/20' : 'bg-white/5'}`}>
            <Zap size={16} className={method === 'optimized' ? 'text-indigo-400' : 'text-white/40'} />
          </div>
          <div className="text-left">
            <div className="text-sm font-semibold">6-Stem Neural</div>
            <div className="text-xs opacity-60 mt-0.5">htdemucs_6s · vocals, drums, bass, guitar, piano + voice types</div>
          </div>
        </button>

        <button
          onClick={() => onMethodChange('demucs')}
          className={`flex-1 flex items-center gap-3 p-4 rounded-xl border transition-all duration-200 ${
            method === 'demucs'
              ? 'border-violet-500/60 bg-violet-500/10 text-violet-300'
              : 'border-white/7 bg-white/2 text-white/50 hover:border-white/15 hover:text-white/70'
          }`}
        >
          <div className={`p-2 rounded-lg ${method === 'demucs' ? 'bg-violet-500/20' : 'bg-white/5'}`}>
            <Cpu size={16} className={method === 'demucs' ? 'text-violet-400' : 'text-white/40'} />
          </div>
          <div className="text-left">
            <div className="text-sm font-semibold">Custom Model</div>
            <div className="text-xs opacity-60 mt-0.5">Choose model · 4–6 stems + voice types</div>
          </div>
        </button>
      </div>

      {/* Demucs model selector */}
      <AnimatePresence>
        {method === 'demucs' && models.length > 0 && (
          <motion.div
            initial={{ opacity: 0, height: 0 }}
            animate={{ opacity: 1, height: 'auto' }}
            exit={{ opacity: 0, height: 0 }}
            className="overflow-hidden"
          >
            <div className="relative">
              <button
                onClick={() => setModelOpen(o => !o)}
                className="w-full flex items-center justify-between p-3.5 rounded-xl border border-white/7 bg-white/2 hover:border-white/15 transition-all text-left"
              >
                <div>
                  <div className="text-sm font-medium text-white/85">{selectedModel?.name}</div>
                  <div className="text-xs text-white/40 mt-0.5">{selectedModel?.description}</div>
                </div>
                <div className="flex items-center gap-3 shrink-0 ml-3">
                  <span className={`text-xs px-2 py-0.5 rounded-full ${
                    selectedModel?.quality === 'Very High' ? 'bg-emerald-500/15 text-emerald-400' :
                    selectedModel?.quality === 'High' ? 'bg-blue-500/15 text-blue-400' :
                    'bg-white/10 text-white/50'
                  }`}>{selectedModel?.quality}</span>
                  <span className={`text-xs px-2 py-0.5 rounded-full ${
                    selectedModel?.speed === 'Fast' ? 'bg-emerald-500/15 text-emerald-400' :
                    selectedModel?.speed === 'Medium' ? 'bg-amber-500/15 text-amber-400' :
                    'bg-red-500/15 text-red-400'
                  }`}>{selectedModel?.speed}</span>
                  <ChevronDown size={14} className={`text-white/30 transition-transform ${modelOpen ? 'rotate-180' : ''}`} />
                </div>
              </button>

              <AnimatePresence>
                {modelOpen && (
                  <motion.div
                    initial={{ opacity: 0, y: -8 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, y: -8 }}
                    className="absolute top-full left-0 right-0 mt-2 rounded-xl border border-white/10 bg-[#141420] z-20 overflow-hidden shadow-2xl"
                  >
                    {models.map(m => (
                      <button
                        key={m.id}
                        onClick={() => { setModel(m.id); setModelOpen(false) }}
                        className={`w-full flex items-center justify-between px-4 py-3 text-left hover:bg-white/5 transition-colors border-b border-white/5 last:border-0 ${
                          activeModelId === m.id ? 'bg-indigo-500/10' : ''
                        }`}
                      >
                        <div>
                          <div className="text-sm font-medium text-white/85">{m.name}</div>
                          <div className="text-xs text-white/40 mt-0.5">{m.stems.join(' · ')}</div>
                        </div>
                        <div className="flex gap-2">
                          <span className={`text-xs px-2 py-0.5 rounded-full ${
                            m.quality === 'Very High' ? 'bg-emerald-500/15 text-emerald-400' :
                            m.quality === 'High' ? 'bg-blue-500/15 text-blue-400' :
                            'bg-white/10 text-white/50'
                          }`}>{m.quality}</span>
                        </div>
                      </button>
                    ))}
                  </motion.div>
                )}
              </AnimatePresence>
            </div>
          </motion.div>
        )}
      </AnimatePresence>

      {/* Drop zone */}
      <div
        {...getRootProps()}
        className={`relative rounded-2xl border-2 border-dashed p-12 text-center cursor-pointer transition-all duration-300 ${
          isDragActive
            ? 'border-indigo-500 bg-indigo-500/10 scale-[1.01]'
            : uploading
              ? 'border-white/10 bg-white/2 cursor-not-allowed'
              : 'border-white/12 bg-white/2 hover:border-indigo-500/50 hover:bg-indigo-500/5'
        }`}
      >
        <input {...getInputProps()} />

        <div className="flex flex-col items-center gap-4">
          <motion.div
            animate={uploading ? { rotate: 360 } : {}}
            transition={uploading ? { repeat: Infinity, duration: 2, ease: 'linear' } : {}}
            className={`w-16 h-16 rounded-2xl flex items-center justify-center ${
              isDragActive ? 'bg-indigo-500/20' : 'bg-white/5'
            }`}
          >
            {uploading
              ? <Music size={28} className="text-indigo-400" />
              : <Upload size={28} className={isDragActive ? 'text-indigo-400' : 'text-white/30'} />
            }
          </motion.div>

          {uploading ? (
            <div>
              <p className="text-white/60 font-medium">Uploading...</p>
              <p className="text-white/30 text-sm mt-1">Processing your track</p>
            </div>
          ) : isDragActive ? (
            <div>
              <p className="text-indigo-300 font-semibold text-lg">Drop it here</p>
              <p className="text-white/40 text-sm mt-1">Release to start separation</p>
            </div>
          ) : (
            <div>
              <p className="text-white/70 font-semibold text-lg">Drop your track here</p>
              <p className="text-white/35 text-sm mt-1.5">or click to browse</p>
              <p className="text-white/20 text-xs mt-3">MP3 · WAV · FLAC · M4A · OGG · AAC</p>
            </div>
          )}
        </div>
      </div>

      {/* Error */}
      <AnimatePresence>
        {error && (
          <motion.div
            initial={{ opacity: 0, y: -4 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0 }}
            className="px-4 py-3 rounded-xl bg-red-500/10 border border-red-500/20 text-red-400 text-sm"
          >
            {error}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  )
}
