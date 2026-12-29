/** Split transcript text into sentences (EN / ZH punctuation). */
export function splitSentences(text: string): string[] {
  const cleaned = text.replace(/\s+/g, ' ').trim()
  if (!cleaned) return []

  const parts: string[] = []
  const re =
    /.+?(?:[。！？…]+|[!?]+|\.(?!\d)(?=\s|$|["'”’）」』》\]]))|.+$/g
  let match: RegExpExecArray | null
  while ((match = re.exec(cleaned)) !== null) {
    const piece = match[0].trim()
    if (piece) parts.push(piece)
  }
  return parts.length > 0 ? parts : [cleaned]
}

export type SentencePair = {
  source: string
  translation: string
}

/** Pair source/translation sentences by index for 原文→译文 under-each display. */
export function pairSentences(source: string, translation: string): SentencePair[] {
  const src = splitSentences(source)
  const tgt = splitSentences(translation)
  const n = Math.max(src.length, tgt.length)
  if (n === 0) return []
  const pairs: SentencePair[] = []
  for (let i = 0; i < n; i++) {
    pairs.push({
      source: src[i] ?? '',
      translation: tgt[i] ?? '',
    })
  }
  return pairs
}
