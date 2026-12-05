// Small, dependency-free SVG/HTML charts. Each one draws only the data it is given, labels it for screen readers (role="img" plus a
// hidden data table) and shows an explicit empty message instead of an empty frame.

const W = 640
const H = 200
const PAD = { left: 36, right: 12, top: 12, bottom: 26 }

function niceMax(max) {
  if (max <= 4) return 4
  const pow = 10 ** Math.floor(Math.log10(max))
  return Math.ceil(max / pow) * pow
}

export function ChartCard({ title, note, children }) {
  return (
    <section className="card chart-card" aria-label={title}>
      <h3 className="section-title">{title}</h3>
      {note && <p className="field-hint">{note}</p>}
      {children}
    </section>
  )
}

export function ChartEmpty({ children }) {
  return (
    <p className="chart-empty" role="status">
      {children}
    </p>
  )
}

function Legend({ items }) {
  return (
    <ul className="chart-legend" aria-hidden="true">
      {items.map((item) => (
        <li key={item.key ?? item.label}>
          <span className="chart-swatch" style={{ background: item.color }} />
          {item.label}
          {item.value != null && <strong>{item.value}</strong>}
        </li>
      ))}
    </ul>
  )
}

/** Lines over time. `series`: [{ key, label, color, values }], `labels`: x labels (same length). */
export function LineChart({ labels, series, ariaLabel, emptyText = 'Nothing recorded in this period.', empty = false }) {
  if (!labels.length || empty) return <ChartEmpty>{emptyText}</ChartEmpty>
  const max = niceMax(Math.max(1, ...series.flatMap((s) => s.values)))
  const innerW = W - PAD.left - PAD.right
  const innerH = H - PAD.top - PAD.bottom
  const x = (i) => PAD.left + (labels.length === 1 ? innerW / 2 : (i / (labels.length - 1)) * innerW)
  const y = (v) => PAD.top + innerH - (v / max) * innerH
  const every = Math.max(1, Math.ceil(labels.length / 7))
  return (
    <figure className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={ariaLabel} preserveAspectRatio="xMidYMid meet">
        {[0, 0.25, 0.5, 0.75, 1].map((f) => (
          <g key={f}>
            <line x1={PAD.left} x2={W - PAD.right} y1={y(max * f)} y2={y(max * f)} className="chart-grid" />
            <text x={PAD.left - 6} y={y(max * f) + 4} textAnchor="end" className="chart-axis">
              {Math.round(max * f)}
            </text>
          </g>
        ))}
        {labels.map((label, i) =>
          i % every === 0 ? (
            <text key={i} x={x(i)} y={H - 6} textAnchor="middle" className="chart-axis">
              {label}
            </text>
          ) : null,
        )}
        {series.map((s) => (
          <g key={s.key}>
            <polyline fill="none" stroke={s.color} strokeWidth="2" strokeLinejoin="round" points={s.values.map((v, i) => `${x(i)},${y(v)}`).join(' ')} />
            {labels.length <= 31 && s.values.map((v, i) => <circle key={i} cx={x(i)} cy={y(v)} r="2.5" fill={s.color} />)}
          </g>
        ))}
      </svg>
      <Legend items={series} />
      <table className="sr-only">
        <caption>{ariaLabel}</caption>
        <thead>
          <tr>
            <th scope="col">Period (UTC)</th>
            {series.map((s) => <th key={s.key} scope="col">{s.label}</th>)}
          </tr>
        </thead>
        <tbody>
          {labels.map((label, i) => (
            <tr key={i}>
              <th scope="row">{label}</th>
              {series.map((s) => <td key={s.key}>{s.values[i]}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </figure>
  )
}

/** A ranked horizontal bar list: items [{ label, value }]. */
export function BarList({ items, ariaLabel, emptyText = 'Nothing recorded in this period.' }) {
  if (!items.length) return <ChartEmpty>{emptyText}</ChartEmpty>
  const max = Math.max(...items.map((i) => i.value), 1)
  return (
    <ol className="bar-list" aria-label={ariaLabel}>
      {items.map((item) => (
        <li key={item.label}>
          <span className="bar-label" title={item.label}>{item.label}</span>
          <span className="bar-track" aria-hidden="true"><span className="bar-fill" style={{ width: `${(item.value / max) * 100}%` }} /></span>
          <span className="bar-value">{item.value}</span>
        </li>
      ))}
    </ol>
  )
}

/** Several measures per group (e.g. per agent): groups [{ label, values: { key: number } }], keys [{ key, label, color }]. */
export function GroupedBars({ groups, keys, ariaLabel, emptyText = 'Nothing recorded in this period.' }) {
  if (!groups.length) return <ChartEmpty>{emptyText}</ChartEmpty>
  const max = Math.max(1, ...groups.flatMap((g) => keys.map((k) => g.values[k.key] ?? 0)))
  return (
    <div className="grouped" role="group" aria-label={ariaLabel}>
      <Legend items={keys} />
      <ul className="grouped-list">
        {groups.map((g) => (
          <li key={g.label}>
            <span className="bar-label" title={g.label}>{g.label}</span>
            <span className="grouped-bars">
              {keys.map((k) => (
                <span key={k.key} className="grouped-row">
                  <span className="bar-track" aria-hidden="true"><span className="bar-fill" style={{ width: `${((g.values[k.key] ?? 0) / max) * 100}%`, background: k.color }} /></span>
                  <span className="bar-value">{g.values[k.key] ?? 0} <span className="sr-only">{k.label}</span></span>
                </span>
              ))}
            </span>
          </li>
        ))}
      </ul>
    </div>
  )
}

/** Share of a total: segments [{ label, value, color }]. */
export function Donut({ segments, ariaLabel, centerLabel, emptyText = 'Nothing recorded in this period.' }) {
  const total = segments.reduce((a, s) => a + s.value, 0)
  if (!total) return <ChartEmpty>{emptyText}</ChartEmpty>
  const R = 52
  const C = 2 * Math.PI * R
  // each arc starts where the previous one ended
  const arcs = segments.map((s, i) => ({ ...s, length: (s.value / total) * C, start: segments.slice(0, i).reduce((acc, p) => acc + (p.value / total) * C, 0) }))
  return (
    <figure className="chart donut">
      <svg viewBox="0 0 140 140" role="img" aria-label={`${ariaLabel}: ${segments.map((s) => `${s.label} ${s.value}`).join(', ')}`}>
        <g transform="rotate(-90 70 70)">
          {arcs.map((s) => (
            <circle key={s.label} cx="70" cy="70" r={R} fill="none" stroke={s.color} strokeWidth="16" strokeDasharray={`${s.length} ${C - s.length}`} strokeDashoffset={-s.start} />
          ))}
        </g>
        <text x="70" y="68" textAnchor="middle" className="donut-total">{total}</text>
        <text x="70" y="86" textAnchor="middle" className="chart-axis">{centerLabel}</text>
      </svg>
      <Legend items={segments.map((s) => ({ ...s, value: `${s.value} (${Math.round((s.value / total) * 100)}%)` }))} />
    </figure>
  )
}
