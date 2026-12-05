import assert from 'node:assert/strict'
import test from 'node:test'
import { buildFilters, formatCount, formatDurationMetric, formatPercent, mostUsed, NOT_AVAILABLE, toLineData, toSegments } from './analytics.js'

const metric = (value) => ({ value, available: true, reason: null })
const missing = { value: null, available: false, reason: 'No data' }

test('unavailable metrics read "Not available", never 0 or a guess', () => {
  assert.equal(formatCount(missing), NOT_AVAILABLE)
  assert.equal(formatPercent(missing), NOT_AVAILABLE)
  assert.equal(formatDurationMetric(missing), NOT_AVAILABLE)
  assert.equal(formatCount(undefined), NOT_AVAILABLE)
  assert.equal(formatCount(metric(0)), '0') // a real zero is a real number
  assert.equal(formatCount(metric(1234)), '1,234')
  assert.equal(formatPercent(metric(0.75)), '75%')
  assert.equal(formatPercent(metric(0.8333)), '83.3%')
  assert.equal(formatDurationMetric(metric(75)), '1m 15s')
})

test('presets need no dates; a custom range needs a valid one', () => {
  assert.deepEqual(buildFilters({ range: '30d' }), { filters: { range: '30d' }, error: null })
  assert.match(buildFilters({ range: 'custom', from: '', to: '2026-02-01' }).error, /both a start and an end/)
  assert.match(buildFilters({ range: 'custom', from: '2026-02-05', to: '2026-02-01' }).error, /after the start/)
  assert.match(buildFilters({ range: 'custom', from: '2020-01-01', to: '2026-02-01' }).error, /at most 366 days/)
  const ok = buildFilters({ range: 'custom', from: '2026-02-01', to: '2026-02-03' })
  assert.equal(ok.error, null)
  assert.equal(ok.filters.range, 'custom')
  assert.ok(ok.filters.dateFrom < ok.filters.dateTo) // local start of day .. local end of day, as UTC instants
})

test('activity maps to labelled line series and detects an empty period', () => {
  const activity = {
    range: { bucket: 'day' },
    series: [{ t: '2026-02-01T00:00:00+00:00', conversations: 0 }, { t: '2026-02-02T00:00:00+00:00', conversations: 5 }],
  }
  const data = toLineData(activity, [{ key: 'conversations', label: 'Conversations', color: '#0f0' }])
  assert.deepEqual(data.labels, ['Feb 1', 'Feb 2'])
  assert.deepEqual(data.series[0].values, [0, 5])
  assert.equal(data.empty, false)
  const quiet = toLineData({ range: { bucket: 'day' }, series: [{ t: '2026-02-01T00:00:00+00:00', conversations: 0 }] }, [{ key: 'conversations', label: 'C', color: '#000' }])
  assert.equal(quiet.empty, true)
  assert.deepEqual(toLineData(undefined, []).labels, [])
})

test('hourly buckets are labelled in UTC', () => {
  const data = toLineData({ range: { bucket: 'hour' }, series: [{ t: '2026-02-01T14:00:00+00:00', conversations: 1 }] }, [{ key: 'conversations', label: 'C', color: '#000' }])
  assert.deepEqual(data.labels, ['14:00'])
})

test('distribution segments drop zeros and keep the real counts', () => {
  const spec = [{ key: 'passed', label: 'Passed', color: 'g' }, { key: 'failed', label: 'Failed', color: 'r' }, { key: 'error', label: 'Error', color: 'y' }]
  assert.deepEqual(toSegments({ passed: 6, failed: 0, error: 2 }, spec).map((s) => [s.key, s.value]), [['passed', 6], ['error', 2]])
  assert.deepEqual(toSegments({ passed: 0, failed: 0, error: 0 }, spec), [])
  assert.deepEqual(toSegments(undefined, spec), [])
})

test('most-used agents are ranked and agents without conversations are left out', () => {
  assert.deepEqual(mostUsed([{ name: 'B', conversations: 3 }, { name: 'A', conversations: 9 }, { name: 'Z', conversations: 0 }]), [{ label: 'A', value: 9 }, { label: 'B', value: 3 }])
  assert.deepEqual(mostUsed(undefined), [])
})
