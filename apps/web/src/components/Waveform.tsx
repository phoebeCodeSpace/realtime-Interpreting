type Props = {
  level: number
  active: boolean
}

/** Decorative waveform driven by RMS audio level. */
export function Waveform({ level, active }: Props) {
  const bars = 56
  const amp = active ? Math.min(1, level * 14 + 0.22) : 0.28

  return (
    <div className={`waveform${active ? ' active' : ''}`} aria-hidden>
      {Array.from({ length: bars }, (_, i) => {
        const mid = bars / 2
        const dist = Math.abs(i - mid) / mid
        const envelope = Math.cos(dist * Math.PI * 0.5) ** 1.15
        const wobble = 0.5 + 0.5 * Math.sin(i * 0.62 + (active ? amp * 10 : i * 0.2))
        const h = Math.max(0.12, envelope * wobble * amp)
        return (
          <span
            key={i}
            className="waveform-bar"
            style={{
              height: `${h * 100}%`,
              animationDelay: `${i * 22}ms`,
              animationDuration: active ? '0.9s' : '2.4s',
              opacity: 0.35 + envelope * 0.55,
            }}
          />
        )
      })}
    </div>
  )
}
