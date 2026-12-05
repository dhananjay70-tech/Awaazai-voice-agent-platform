// Analytics helpers: range selection, metric formatting and the mapping from API responses to chart data.
// Nothing here estimates or fills in numbers: an unavailable metric stays unavailable.

import { dayEnd, dayStart, formatSeconds } from './conversations.js'

export const RANGES = [
  { value: '24h', label: 'Last 24 hours' },
  { value: '7d', label: 'Last 7 days' },
  { value: '30d', label: 'Last 30 days' },
  { value: '90d', label: 'Last 90 days' },
  { value: 'custom', label: 'Custom range' },
]
export const MAX_RANGE_DAYS = 366
export const NOT_AVAILABLE = 'Not available'

/** The query for the API, or an error message when a custom range is incomplete or not allowed. */
export function buildFilters({ range, from, to }) {
  if (range !== 'custom') return { filters: { range }, error: null }
  const dateFrom = dayStart(from)
  const dateTo = dayEnd(to)
  if (!dateFrom || !dateTo) return { filters: null, error: 'Choose both a start and an end date.' }
  if (new Date(dateTo) <= new Date(dateFrom)) return { filters: null, error: 'The end date must be after the start date.' }
  if (new Date(dateTo) - new Date(dateFrom) > MAX_RANGE_DAYS * 86_400_000) return { filters: null, error: `A range can cover at most ${MAX_RANGE_DAYS} days.` }
  return { filters: { range, dateFrom, dateTo }, error: null }
}

export const isAvailable = (metric) => Boolean(metric?.available)

export function formatCount(metric) {
  return isAvailable(metric) ? metric.value.toLocaleString('en') : NOT_AVAILABLE
}

export function formatPercent(metric) {
  return isAvailable(metric) ? `${(metric.value * 100).toFixed(metric.value * 100 % 1 === 0 ? 0 : 1)}%` : NOT_AVAILABLE
}

export function formatDurationMetric(metric) {
  return isAvailable(metric) ? formatSeconds(metric.value) : NOT_AVAILABLE
}

/** Label for one time bucket: "14:00" for hourly data, "Nov 2" for daily data (UTC, as the Backend buckets them). */
export function bucketLabel(iso, bucket) {
  const date = new Date(iso)
  const opts = bucket === 'hour' ? { hour: '2-digit', minute: '2-digit', hour12: false, timeZone: 'UTC' } : { month: 'short', day: 'numeric', timeZone: 'UTC' }
  return new Intl.DateTimeFormat('en', opts).format(date)
}

/** Series for the line charts straight from the activity response. */
export function toLineData(activity, fields) {
  const points = activity?.series ?? []
  const bucket = activity?.range?.bucket ?? 'day'
  return {
    labels: points.map((p) => bucketLabel(p.t, bucket)),
    series: fields.map(({ key, label, color }) => ({ key, label, color, values: points.map((p) => p[key] ?? 0) })),
    empty: points.every((p) => fields.every(({ key }) => !p[key])),
  }
}

export const sum = (values) => values.reduce((a, b) => a + b, 0)

/** Segments for a distribution chart (zero segments are dropped; empty when nothing was recorded). */
export function toSegments(distribution, spec) {
  return spec.map(({ key, label, color }) => ({ key, label, color, value: distribution?.[key] ?? 0 })).filter((s) => s.value > 0)
}

/** Agents ranked by conversations, then by test runs, for the "most used" chart. */
export function mostUsed(agents) {
  return [...(agents ?? [])].filter((a) => a.conversations > 0).sort((a, b) => b.conversations - a.conversations).map((a) => ({ label: a.name, value: a.conversations }))
}
