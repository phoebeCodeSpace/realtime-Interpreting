import { useCallback, useEffect, useState, type FormEvent } from 'react'

export type GlossaryTerm = {
  id: string
  source: string
  target: string
}

type Props = {
  apiBase: string
  open: boolean
  onClose: () => void
}

export function GlossaryPane({ apiBase, open, onClose }: Props) {
  const [terms, setTerms] = useState<GlossaryTerm[]>([])
  const [source, setSource] = useState('')
  const [target, setTarget] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      const resp = await fetch(`${apiBase}/glossary`)
      const data = (await resp.json()) as { terms?: GlossaryTerm[] }
      setTerms(Array.isArray(data.terms) ? data.terms : [])
      setError(null)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    }
  }, [apiBase])

  useEffect(() => {
    if (!open) return
    void load()
  }, [open, load])

  const onAdd = async (e: FormEvent) => {
    e.preventDefault()
    const src = source.trim()
    const tgt = target.trim()
    if (!src || !tgt) {
      setError('请填写原文和译文')
      return
    }
    setBusy(true)
    setError(null)
    try {
      const resp = await fetch(`${apiBase}/glossary`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ source: src, target: tgt }),
      })
      const data = await resp.json()
      if (!resp.ok) {
        throw new Error(data?.detail || '添加失败')
      }
      setTerms(Array.isArray(data.terms) ? data.terms : [])
      setSource('')
      setTarget('')
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const onDelete = async (id: string) => {
    setBusy(true)
    setError(null)
    try {
      const resp = await fetch(`${apiBase}/glossary/${encodeURIComponent(id)}`, {
        method: 'DELETE',
      })
      const data = await resp.json()
      if (!resp.ok) {
        throw new Error(data?.detail || '删除失败')
      }
      setTerms(Array.isArray(data.terms) ? data.terms : [])
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  if (!open) return null

  return (
    <div className="glossary-panel" role="dialog" aria-label="术语库">
      <div className="glossary-head">
        <div>
          <h3>术语库</h3>
          <p>新增原文→译文，用于识别提示与翻译统一。</p>
        </div>
        <button type="button" className="icon-btn active" onClick={onClose} aria-label="关闭术语库">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none">
            <path
              d="M6 6l12 12M18 6L6 18"
              stroke="currentColor"
              strokeWidth="1.8"
              strokeLinecap="round"
            />
          </svg>
        </button>
      </div>

      <form className="glossary-form" onSubmit={(e) => void onAdd(e)}>
        <input
          value={source}
          onChange={(e) => setSource(e.target.value)}
          placeholder="原文 / 专有名词"
          maxLength={120}
          disabled={busy}
        />
        <span className="glossary-arrow" aria-hidden>
          →
        </span>
        <input
          value={target}
          onChange={(e) => setTarget(e.target.value)}
          placeholder="首选译文"
          maxLength={120}
          disabled={busy}
        />
        <button type="submit" className="glossary-add" disabled={busy}>
          添加
        </button>
      </form>

      {error && <p className="banner warn inline">{error}</p>}

      <ul className="glossary-list">
        {terms.length === 0 && <li className="glossary-empty">还没有术语，先加一条专有名词吧。</li>}
        {terms.map((t) => (
          <li key={t.id}>
            <div className="glossary-pair">
              <span className="src">{t.source}</span>
              <span className="arrow">→</span>
              <span className="tgt">{t.target}</span>
            </div>
            <button
              type="button"
              className="glossary-del"
              disabled={busy}
              onClick={() => void onDelete(t.id)}
            >
              删除
            </button>
          </li>
        ))}
      </ul>
    </div>
  )
}
