import { useEffect, useLayoutEffect, useRef } from 'react'
import { pairSentences } from '../lib/sentences'
import type { TranscriptItem } from '../types'

const STICK_THRESHOLD_PX = 96

const AVATAR_COLORS = [
  '#7C5CFC',
  '#F5A524',
  '#2BB0ED',
  '#E85D75',
  '#3DDC97',
  '#9B6DFF',
]

function formatTs(ts: number): string {
  const total = Math.max(0, Math.floor(ts))
  const m = Math.floor(total / 60)
  const s = total % 60
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
}

function speakerLabel(index: number): string {
  return `说话人 ${index + 1}`
}

function avatarColor(index: number): string {
  return AVATAR_COLORS[index % AVATAR_COLORS.length]
}

function TurnContent({
  source,
  translation,
}: {
  source: string
  translation: string
}) {
  const pairs = pairSentences(source, translation)
  if (pairs.length === 0) return null

  // 译文句数对不齐时：原文仍按句拆开，整段译文挂在最后一句下，避免丢分句。
  const srcCount = pairs.filter((p) => p.source).length
  const trCount = pairs.filter((p) => p.translation).length
  const mismatched = Boolean(translation.trim()) && srcCount > 1 && trCount === 1

  if (mismatched) {
    const sources = pairs.map((p) => p.source).filter(Boolean)
    return (
      <>
        {sources.map((s, i) => (
          <div key={i} className="turn-lines">
            <p className="source">{s}</p>
            {i === sources.length - 1 ? (
              <p className="translation">{translation}</p>
            ) : null}
          </div>
        ))}
      </>
    )
  }

  return (
    <>
      {pairs.map((pair, i) => (
        <div key={i} className="turn-lines">
          {pair.source ? <p className="source">{pair.source}</p> : null}
          {pair.translation ? (
            <p className="translation">{pair.translation}</p>
          ) : pair.source ? (
            <p className="translation translation-pending">翻译中…</p>
          ) : null}
        </div>
      ))}
    </>
  )
}

type Props = {
  finals: TranscriptItem[]
  interim: TranscriptItem | null
}

export function TranscriptPane({ finals, interim }: Props) {
  const bodyRef = useRef<HTMLDivElement>(null)
  const stickToBottomRef = useRef(true)
  const rafRef = useRef<number | null>(null)

  useEffect(() => {
    return () => {
      if (rafRef.current != null) cancelAnimationFrame(rafRef.current)
    }
  }, [])

  useLayoutEffect(() => {
    const el = bodyRef.current
    if (!el || !stickToBottomRef.current) return

    if (rafRef.current != null) cancelAnimationFrame(rafRef.current)
    rafRef.current = requestAnimationFrame(() => {
      rafRef.current = null
      const pane = bodyRef.current
      if (!pane || !stickToBottomRef.current) return
      pane.scrollTop = pane.scrollHeight
    })
  }, [finals, interim])

  const interimSpeaker = finals.length

  return (
    <div
      className="transcript-feed"
      ref={bodyRef}
      onScroll={() => {
        const el = bodyRef.current
        if (!el) return
        const distance = el.scrollHeight - el.scrollTop - el.clientHeight
        stickToBottomRef.current = distance <= STICK_THRESHOLD_PX
      }}
    >
      {finals.length === 0 && !interim && (
        <p className="empty">开始录音后，转写与翻译会显示在这里。</p>
      )}
      {finals.map((item, index) => (
        <article
          key={item.id}
          className="turn"
          title="点击复制"
          onClick={() => {
            const text = [item.source_text, item.translated_text]
              .filter(Boolean)
              .join('\n')
            void navigator.clipboard.writeText(text)
          }}
        >
          <span className="avatar" style={{ background: avatarColor(index) }} />
          <div className="turn-body">
            <div className="turn-meta">
              <span className="speaker">{speakerLabel(index)}</span>
              <span className="dot-sep">·</span>
              <time>{formatTs(item.ts)}</time>
            </div>
            <TurnContent
              source={item.source_text}
              translation={item.translated_text}
            />
          </div>
        </article>
      ))}
      {interim && (interim.source_text || interim.translated_text) && (
        <article className="turn interim">
          <span
            className="avatar"
            style={{ background: avatarColor(interimSpeaker) }}
          />
          <div className="turn-body">
            <div className="turn-meta">
              <span className="speaker">{speakerLabel(interimSpeaker)}</span>
              <span className="dot-sep">·</span>
              <time>{formatTs(interim.ts)}</time>
            </div>
            <TurnContent
              source={interim.source_text}
              translation={interim.translated_text}
            />
          </div>
        </article>
      )}
    </div>
  )
}
