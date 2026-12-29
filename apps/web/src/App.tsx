import { useEffect, useMemo, useState } from 'react'
import { GlossaryPane } from './components/GlossaryPane'
import { SummaryPane } from './components/SummaryPane'
import { TranscriptPane } from './components/TranscriptPane'
import { Waveform } from './components/Waveform'
import { useSessionWs } from './hooks/useSessionWs'
import { downloadBlob, formatTranscriptText } from './lib/download'
import './App.css'

const SOURCE_LANGS = [
  { value: 'en', label: '英语' },
  { value: 'zh', label: '中文' },
  { value: 'auto', label: '自动检测' },
] as const

const TARGET_LANGS = [
  { value: 'zh', label: '简体中文' },
  { value: 'en', label: '英语' },
] as const

const API_BASE = import.meta.env.VITE_API_BASE ?? `http://${window.location.hostname}:18787`

type HealthInfo = {
  audio_level_rms?: number
}

function formatElapsed(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000))
  const m = Math.floor(total / 60)
  const s = total % 60
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
}

export default function App() {
  const { connected, status, finals, interim, summaries, start, stop, clearTranscript } =
    useSessionWs()
  const [sourceLang, setSourceLang] = useState<(typeof SOURCE_LANGS)[number]['value']>('en')
  const [targetLang, setTargetLang] = useState<(typeof TARGET_LANGS)[number]['value']>('zh')
  const [intervalSec] = useState(60)
  const [ollamaModel] = useState('qwen2.5:3b')
  const [audioSource, setAudioSource] = useState<'microphone' | 'system'>('microphone')
  const [busy, setBusy] = useState(false)
  const [localError, setLocalError] = useState<string | null>(null)
  const [health, setHealth] = useState<HealthInfo | null>(null)
  const [startedAt, setStartedAt] = useState<number | null>(null)
  const [now, setNow] = useState(() => Date.now())
  const [recordingIndex, setRecordingIndex] = useState(1)
  const [glossaryOpen, setGlossaryOpen] = useState(false)

  useEffect(() => {
    let cancelled = false
    const load = async () => {
      try {
        const resp = await fetch(`${API_BASE}/health`)
        const data = (await resp.json()) as HealthInfo
        if (!cancelled) setHealth(data)
      } catch {
        if (!cancelled) setHealth(null)
      }
    }
    void load()
    const id = window.setInterval(() => void load(), 500)
    return () => {
      cancelled = true
      window.clearInterval(id)
    }
  }, [])

  useEffect(() => {
    if (!status.capturing) return
    const id = window.setInterval(() => setNow(Date.now()), 250)
    return () => window.clearInterval(id)
  }, [status.capturing])

  useEffect(() => {
    if (status.capturing && startedAt == null) {
      setStartedAt(Date.now())
    }
    if (!status.capturing) {
      setStartedAt(null)
    }
  }, [status.capturing, startedAt])

  const elapsed = useMemo(() => {
    if (!status.capturing || startedAt == null) return 0
    return now - startedAt
  }, [status.capturing, startedAt, now])

  const canExportRecording = finals.length > 0

  const onStart = async () => {
    setLocalError(null)
    setBusy(true)
    try {
      await start({
        source_language: sourceLang,
        target_language: targetLang,
        summary_interval_sec: intervalSec,
        ollama_model: ollamaModel,
        audio_source: audioSource,
      })
      setStartedAt(Date.now())
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const onStop = async () => {
    setLocalError(null)
    setBusy(true)
    try {
      await stop()
    } catch (err) {
      setLocalError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const onExportRecording = () => {
    setLocalError(null)
    const text = formatTranscriptText(finals)
    if (!text) {
      setLocalError('暂无转写文字可导出')
      return
    }
    const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')
    downloadBlob(
      new Blob([text], { type: 'text/plain;charset=utf-8' }),
      `recording-${recordingIndex}-${stamp}.txt`,
    )
  }

  const level = health?.audio_level_rms ?? 0
  const levelPct = Math.min(100, Math.round(level * 400))

  return (
    <div className="app">
      <div className="workspace">
        <aside className="left-panel">
          <header className="left-header">
            <div className="title-row">
              <h1>新录音 {recordingIndex}</h1>
              <div className="conn-pills">
                <span className={`mini-pill ${connected ? 'on' : 'off'}`}>
                  {connected ? '已连接' : '未连接'}
                </span>
                <select
                  className="source-select"
                  value={audioSource}
                  disabled={status.capturing}
                  onChange={(e) => setAudioSource(e.target.value as 'microphone' | 'system')}
                  title="采集源"
                >
                  <option value="microphone">麦克风</option>
                  <option value="system">系统声音</option>
                </select>
              </div>
            </div>
            <div className="lang-row">
              <label className="lang-chip">
                <span>说话语言</span>
                <select
                  value={sourceLang}
                  disabled={status.capturing}
                  onChange={(e) =>
                    setSourceLang(e.target.value as (typeof SOURCE_LANGS)[number]['value'])
                  }
                >
                  {SOURCE_LANGS.map((l) => (
                    <option key={l.value} value={l.value}>
                      {l.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className="lang-chip">
                <span>翻译语言</span>
                <select
                  value={targetLang}
                  disabled={status.capturing}
                  onChange={(e) =>
                    setTargetLang(e.target.value as (typeof TARGET_LANGS)[number]['value'])
                  }
                >
                  {TARGET_LANGS.map((l) => (
                    <option key={l.value} value={l.value}>
                      {l.label}
                    </option>
                  ))}
                </select>
              </label>
              <button
                type="button"
                className={`lang-chip term-chip${glossaryOpen ? ' active' : ''}`}
                onClick={() => setGlossaryOpen((v) => !v)}
              >
                术语库
              </button>
            </div>
            <GlossaryPane
              apiBase={API_BASE}
              open={glossaryOpen}
              onClose={() => setGlossaryOpen(false)}
            />
          </header>

          {(localError || status.error) && (
            <p className="banner warn inline">{localError || status.error}</p>
          )}
          {status.capturing && levelPct < 1 && (
            <p className="banner warn inline">
              采集中但音量接近 0，请确认麦克风权限。
            </p>
          )}

          <TranscriptPane finals={finals} interim={interim} />

          <footer className="recorder-bar">
            <Waveform level={level} active={status.capturing} />
            <div className="recorder-controls">
              <time className="elapsed">{formatElapsed(elapsed)}</time>
              {status.capturing ? (
                <button
                  type="button"
                  className="rec-btn pause"
                  disabled={busy}
                  onClick={() => void onStop()}
                  aria-label="暂停录音"
                >
                  <span className="pause-icon" />
                </button>
              ) : (
                <button
                  type="button"
                  className="rec-btn start"
                  disabled={busy || !connected}
                  onClick={() => void onStart()}
                  aria-label="开始录音"
                >
                  <span className="mic-icon" />
                </button>
              )}
              <div className="recorder-actions">
                <button
                  type="button"
                  className="export-btn"
                  disabled={busy || !canExportRecording}
                  onClick={() => void onExportRecording()}
                  title="导出录音文字稿"
                >
                  导出录音
                </button>
                <button
                  type="button"
                  className="end-btn"
                  disabled={busy || (!status.capturing && finals.length === 0)}
                  onClick={() => {
                    const finish = () => {
                      clearTranscript()
                      setRecordingIndex((n) => n + 1)
                    }
                    if (status.capturing) {
                      void onStop().then(finish)
                    } else {
                      finish()
                    }
                  }}
                >
                  结束录音
                </button>
              </div>
            </div>
          </footer>
        </aside>

        <main className="right-panel">
          <SummaryPane
            summaries={summaries}
            ollamaOk={status.ollama}
            capturing={status.capturing}
            error={status.error}
            recordingIndex={recordingIndex}
          />
        </main>
      </div>
    </div>
  )
}
