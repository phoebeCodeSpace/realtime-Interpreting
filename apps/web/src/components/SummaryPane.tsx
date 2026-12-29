import { useEffect, useRef, useState } from 'react'
import { downloadBlob, formatSummaryMarkdown } from '../lib/download'
import type { SummaryItem } from '../types'

type Props = {
  summaries: SummaryItem[]
  ollamaOk: boolean
  capturing: boolean
  error?: string | null
  recordingIndex?: number
}

type Group = { title: string; children: string[] }

/** Flat Ollama bullets → one primary topic + nested children (matches design). */
function toGroups(bullets: string[]): Group[] {
  const cleaned = bullets.map((b) => b.trim().replace(/^[-•*]\s*/, '')).filter(Boolean)
  if (cleaned.length === 0) return []
  if (cleaned.length === 1) return [{ title: cleaned[0], children: [] }]
  return [{ title: cleaned[0], children: cleaned.slice(1) }]
}

export function SummaryPane({
  summaries,
  ollamaOk,
  capturing,
  error,
  recordingIndex = 1,
}: Props) {
  const bottomRef = useRef<HTMLDivElement>(null)
  const generating = capturing && ollamaOk
  const [exportError, setExportError] = useState<string | null>(null)

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' })
  }, [summaries])

  const onExportSummary = () => {
    setExportError(null)
    const md = formatSummaryMarkdown(summaries)
    if (!md) {
      setExportError('暂无总结可导出')
      return
    }
    const stamp = new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')
    downloadBlob(
      new Blob([md], { type: 'text/markdown;charset=utf-8' }),
      `summary-${recordingIndex}-${stamp}.md`,
    )
  }

  return (
    <section className="summary-card-shell">
      <header className="summary-header">
        <h2>实时总结</h2>
        <div className="summary-actions">
          <button
            type="button"
            className="icon-btn"
            disabled={summaries.length === 0}
            onClick={onExportSummary}
            aria-label="导出实时总结"
            title="导出实时总结"
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" aria-hidden>
              <path
                d="M12 3v12m0 0l-4-4m4 4l4-4M5 19h14"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </button>
        </div>
      </header>

      <div className="summary-body">
        {error && !ollamaOk && <p className="banner warn">{error}</p>}
        {exportError && <p className="banner warn">{exportError}</p>}

        {summaries.length === 0 && !generating && (
          <p className="empty">到达总结间隔后，这里会出现本阶段要点。</p>
        )}

        {summaries.map((item, idx) => {
          const groups = toGroups(item.bullets)
          const isPrior = idx < summaries.length - 1
          return (
            <div key={item.id} className={`summary-block${isPrior ? ' prior' : ''}`}>
              <SummaryTree groups={groups} />
            </div>
          )
        })}

        {generating && (
          <p className="ai-status">
            AI 生成总结中
            <span className="ellipsis">
              <i />
              <i />
              <i />
            </span>
          </p>
        )}
        <div ref={bottomRef} />
      </div>
    </section>
  )
}

function SummaryTree({ groups }: { groups: Group[] }) {
  if (groups.length === 0) return null
  return (
    <ul className="summary-tree">
      {groups.map((g, i) => (
        <li key={`${g.title}-${i}`} className="summary-parent">
          <span className="bullet primary" />
          <div>
            <p className="summary-title">{g.title}</p>
            {g.children.length > 0 && (
              <ul className="summary-children">
                {g.children.map((c, j) => (
                  <li key={`${c}-${j}`}>
                    <span className="bullet muted" />
                    <span>{c}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        </li>
      ))}
    </ul>
  )
}
