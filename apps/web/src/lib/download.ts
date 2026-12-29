/** Trigger a browser download from a Blob or remote URL. */
export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.rel = 'noopener'
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 2_000)
}

export async function downloadUrl(url: string, filename: string): Promise<void> {
  const resp = await fetch(url)
  if (!resp.ok) {
    let detail = `导出失败 (${resp.status})`
    try {
      const data = (await resp.json()) as { detail?: string }
      if (data?.detail) detail = String(data.detail)
    } catch {
      /* ignore */
    }
    throw new Error(detail)
  }
  const blob = await resp.blob()
  const disposition = resp.headers.get('Content-Disposition') || ''
  const match = /filename="?([^";]+)"?/i.exec(disposition)
  downloadBlob(blob, match?.[1] || filename)
}

export function formatSummaryMarkdown(
  summaries: { from_ts: number; to_ts: number; bullets: string[] }[],
): string {
  if (summaries.length === 0) return ''
  const lines: string[] = ['# 实时总结', '']
  summaries.forEach((item, idx) => {
    const from = formatClock(item.from_ts)
    const to = formatClock(item.to_ts)
    lines.push(`## 阶段 ${idx + 1}（${from} – ${to}）`, '')
    for (const bullet of item.bullets) {
      const text = bullet.trim().replace(/^[-•*]\s*/, '')
      if (text) lines.push(`- ${text}`)
    }
    lines.push('')
  })
  return lines.join('\n').trim() + '\n'
}

/** Text export of a recording session (source + translation turns). */
export function formatTranscriptText(
  items: { source_text: string; translated_text: string; ts: number }[],
): string {
  if (items.length === 0) return ''
  const lines: string[] = ['录音文字稿', '']
  items.forEach((item, idx) => {
    const src = item.source_text.trim()
    const tr = item.translated_text.trim()
    if (!src && !tr) return
    lines.push(`[${formatClock(item.ts)}] 说话人 ${idx + 1}`)
    if (src) lines.push(src)
    if (tr) lines.push(tr)
    lines.push('')
  })
  return lines.join('\n').trim() + '\n'
}

function formatClock(sec: number): string {
  const total = Math.max(0, Math.floor(sec))
  const m = Math.floor(total / 60)
  const s = total % 60
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
}
