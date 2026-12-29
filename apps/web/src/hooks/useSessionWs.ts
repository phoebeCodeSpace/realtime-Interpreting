import { useCallback, useEffect, useRef, useState } from 'react'
import type { ServerMessage, SessionStatus, SummaryItem, TranscriptItem } from '../types'

const WS_URL = import.meta.env.VITE_WS_URL ?? `ws://${window.location.hostname}:18787/ws`
const API_BASE = import.meta.env.VITE_API_BASE ?? `http://${window.location.hostname}:18787`

const emptyStatus: SessionStatus = {
  capturing: false,
  asr: false,
  ollama: false,
  error: null,
}

export function useSessionWs() {
  const [connected, setConnected] = useState(false)
  const [status, setStatus] = useState<SessionStatus>(emptyStatus)
  const [finals, setFinals] = useState<TranscriptItem[]>([])
  const [interim, setInterim] = useState<TranscriptItem | null>(null)
  const [summaries, setSummaries] = useState<SummaryItem[]>([])
  const wsRef = useRef<WebSocket | null>(null)
  const retryRef = useRef(0)
  const timerRef = useRef<number | null>(null)

  const handleMessage = useCallback((raw: string) => {
    let msg: ServerMessage
    try {
      msg = JSON.parse(raw) as ServerMessage
    } catch {
      return
    }
    if (msg.type === 'status') {
      setStatus({
        capturing: !!msg.capturing,
        asr: !!msg.asr,
        ollama: !!msg.ollama,
        error: msg.error ?? null,
        device: msg.device,
        source_language: msg.source_language,
        target_language: msg.target_language,
        summary_interval_sec: msg.summary_interval_sec,
        ollama_model: msg.ollama_model,
        whisper_model: msg.whisper_model,
        recording_available: !!msg.recording_available,
        recording_bytes: msg.recording_bytes ?? 0,
      })
      return
    }
    if (msg.type === 'transcript') {
      if (msg.is_final) {
        setFinals((prev) => {
          const idx = prev.findIndex((x) => x.id === msg.id)
          if (idx >= 0) {
            const next = prev.slice()
            next[idx] = msg
            return next
          }
          return [...prev, msg]
        })
        setInterim(null)
      } else {
        setInterim(msg)
      }
      return
    }
    if (msg.type === 'summary') {
      setSummaries((prev) => [...prev, msg])
    }
  }, [])

  useEffect(() => {
    let closed = false

    const connect = () => {
      if (closed) return
      const ws = new WebSocket(WS_URL)
      wsRef.current = ws
      ws.onopen = () => {
        setConnected(true)
        retryRef.current = 0
      }
      ws.onmessage = (ev) => handleMessage(String(ev.data))
      ws.onclose = () => {
        setConnected(false)
        wsRef.current = null
        if (closed) return
        const delay = Math.min(8000, 500 * 2 ** retryRef.current)
        retryRef.current += 1
        timerRef.current = window.setTimeout(connect, delay)
      }
      ws.onerror = () => {
        ws.close()
      }
    }

    connect()
    return () => {
      closed = true
      if (timerRef.current) window.clearTimeout(timerRef.current)
      wsRef.current?.close()
    }
  }, [handleMessage])

  const start = useCallback(
    async (opts: {
      source_language: string
      target_language: string
      summary_interval_sec: number
      ollama_model: string
      audio_source?: 'microphone' | 'system'
    }) => {
      const resp = await fetch(`${API_BASE}/session/start`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(opts),
      })
      const data = await resp.json()
      if (!resp.ok) {
        throw new Error(data?.detail || data?.error || '启动失败')
      }
      setStatus((prev) => ({ ...prev, ...data, capturing: true }))
      return data
    },
    [],
  )

  const stop = useCallback(async () => {
    const resp = await fetch(`${API_BASE}/session/stop`, { method: 'POST' })
    const data = await resp.json()
    if (!resp.ok) {
      throw new Error(data?.detail || data?.error || '停止失败')
    }
    setInterim(null)
    setStatus((prev) => ({ ...prev, ...data, capturing: false }))
    return data
  }, [])

  const clearTranscript = useCallback(() => {
    setFinals([])
    setInterim(null)
    setSummaries([])
  }, [])

  return {
    connected,
    status,
    finals,
    interim,
    summaries,
    start,
    stop,
    clearTranscript,
    apiBase: API_BASE,
  }
}
