import assert from 'node:assert/strict'
import { test } from 'node:test'
import {
  agentKnowledgeCounts,
  formatBytes,
  hasWork,
  isAttached,
  isStuck,
  MAX_UPLOAD_BYTES,
  scorePercent,
  statusInfo,
  upsertSource,
  validateUpload,
  validateWebsiteUrl,
} from './knowledge.js'

const file = (name, size) => ({ name, size })

test('only PDF, TXT and CSV files within the size limit pass', () => {
  for (const name of ['a.pdf', 'b.TXT', 'c.Csv', 'my.notes.txt']) assert.equal(validateUpload(file(name, 100)), null, name)
  for (const name of ['a.exe', 'b.docx', 'c', '.pdf', 'd.pdf.exe', 'e.html']) assert.match(validateUpload(file(name, 100)), /Only PDF, TXT and CSV/, name)
  assert.match(validateUpload(file('a.txt', 0)), /empty/)
  assert.equal(validateUpload(file('a.txt', MAX_UPLOAD_BYTES)), null)
  assert.match(validateUpload(file('a.txt', MAX_UPLOAD_BYTES + 1)), /limit is 10\.0 MB/)
  assert.match(validateUpload(null), /Choose a file/)
})

test('website addresses must be http(s) without credentials', () => {
  assert.equal(validateWebsiteUrl(' https://example.com/faq '), null)
  assert.equal(validateWebsiteUrl('http://example.com'), null)
  assert.match(validateWebsiteUrl(''), /Enter a web address/)
  assert.match(validateWebsiteUrl('example.com'), /full web address/)
  assert.match(validateWebsiteUrl('ftp://example.com'), /http:\/\/ and https:\/\//)
  assert.match(validateWebsiteUrl('file:///etc/passwd'), /http:\/\/ and https:\/\//)
  assert.match(validateWebsiteUrl('javascript:alert(1)'), /http:\/\/ and https:\/\//)
  assert.match(validateWebsiteUrl('https://user:pw@example.com'), /user name or password/)
})

test('statuses know whether work is still going on', () => {
  assert.deepEqual(['queued', 'processing', 'ready', 'failed'].map((s) => statusInfo(s).working), [true, true, false, false])
  assert.equal(statusInfo('mystery').label, 'mystery')
  assert.equal(hasWork([{ status: 'ready' }, { status: 'processing' }]), true)
  assert.equal(hasWork([{ status: 'ready' }, { status: 'failed' }]), false)
  assert.equal(hasWork(null), false)
})

test('agent attachment helpers', () => {
  const sources = [
    { id: '1', status: 'ready', agent_ids: ['a'] },
    { id: '2', status: 'processing', agent_ids: ['a', 'b'] },
    { id: '3', status: 'ready', agent_ids: [] },
  ]
  assert.equal(isAttached(sources[0], 'a'), true)
  assert.equal(isAttached(sources[0], 'b'), false)
  assert.equal(isAttached(sources[0], undefined), false)
  assert.deepEqual(agentKnowledgeCounts(sources, 'a'), { total: 2, ready: 1 })
  assert.deepEqual(agentKnowledgeCounts(sources, 'b'), { total: 1, ready: 0 })
  assert.deepEqual(agentKnowledgeCounts(null, 'a'), { total: 0, ready: 0 })
})

test('upsert replaces by id and puts new sources first', () => {
  const list = [{ id: '1', v: 1 }, { id: '2', v: 1 }]
  assert.deepEqual(upsertSource(list, { id: '2', v: 2 }), [{ id: '1', v: 1 }, { id: '2', v: 2 }])
  assert.deepEqual(upsertSource(list, { id: '3', v: 1 }).map((s) => s.id), ['3', '1', '2'])
  assert.deepEqual(upsertSource(null, { id: '1' }), [{ id: '1' }])
  assert.equal(list.length, 2, 'the input is not mutated')
})

test('sizes and scores are formatted for people', () => {
  assert.equal(formatBytes(512), '512 B')
  assert.equal(formatBytes(2048), '2.0 KB')
  assert.equal(formatBytes(150 * 1024), '150 KB')
  assert.equal(formatBytes(10 * 1024 * 1024), '10.0 MB')
  assert.equal(formatBytes(null), '')
  assert.equal(scorePercent(0.7249), '72%')
  assert.equal(scorePercent(1.4), '100%')
  assert.equal(scorePercent(-1), '0%')
})

test('a source that has been working for over ten minutes counts as stuck, so it can be reprocessed', () => {
  const now = Date.parse('2026-01-01T01:00:00Z')
  const at = (iso, status) => ({ status, updated_at: iso })
  assert.equal(isStuck(at('2026-01-01T00:55:00Z', 'processing'), now), false)
  assert.equal(isStuck(at('2026-01-01T00:40:00Z', 'processing'), now), true)
  assert.equal(isStuck(at('2026-01-01T00:40:00Z', 'queued'), now), true)
  assert.equal(isStuck(at('2026-01-01T00:40:00Z', 'ready'), now), false)
  assert.equal(isStuck({ status: 'processing' }, now), false)
})
