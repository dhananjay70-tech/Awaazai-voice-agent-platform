import { Link } from 'react-router-dom'

// Voice-wave mark: five rounded bars forming a sound wave. The violet gradient is applied to
// the tile in CSS (.logo-mark), so no SVG gradient ids are needed and every instance renders alone.
const BARS = [
  { x: 4, h: 7 },
  { x: 8, h: 13 },
  { x: 12, h: 19 },
  { x: 16, h: 11 },
  { x: 20, h: 5 },
]

export function LogoGlyph({ size = 18 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" aria-hidden="true" focusable="false">
      {BARS.map((bar) => (
        <line
          key={bar.x}
          x1={bar.x}
          x2={bar.x}
          y1={12 - bar.h / 2}
          y2={12 + bar.h / 2}
          stroke="currentColor"
          strokeWidth="2.4"
          strokeLinecap="round"
        />
      ))}
    </svg>
  )
}

export default function Logo({ to = '/', compact = false }) {
  return (
    <Link to={to} className="logo" aria-label="AwaazAI home">
      <span className="logo-mark" aria-hidden="true">
        <LogoGlyph size={18} />
      </span>
      {!compact && (
        <span>
          Awaaz<span className="logo-ai">AI</span>
        </span>
      )}
    </Link>
  )
}
