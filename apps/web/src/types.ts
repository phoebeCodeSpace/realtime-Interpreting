export type TranscriptItem = {
  id: string
  source_text: string
  translated_text: string
  is_final: boolean
  ts: number
}

export type SummaryItem = {
  id: string
  from_ts: number
  to_ts: number
  bullets: string[]
}

export type SessionStatus = {
  capturing: boolean
  asr: boolean
  ollama: boolean
  error?: string | null
  device?: string
  source_language?: string
  target_language?: string
  summary_interval_sec?: number
  ollama_model?: string
  whisper_model?: string
  recording_available?: boolean
  recording_bytes?: number
}

export type ServerMessage =
  | ({ type: 'transcript' } & TranscriptItem)
  | ({ type: 'summary' } & SummaryItem)
  | ({ type: 'status' } & SessionStatus)
