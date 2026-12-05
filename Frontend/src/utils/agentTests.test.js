import assert from 'node:assert/strict'
import test from 'node:test'
import { emptyTestForm, formatMs, formatScore, formToPayload, linesToList, summarizeRuns, testToForm, validateTestForm } from './agentTests.js'

const valid = () => ({ ...emptyTestForm('a1'), name: 'LeetCode only', turns: ['How many problems have I solved on LeetCode?'], requiredPhrases: 'LeetCode', forbiddenPhrases: 'Codeforces\nHackerRank' })

test('a complete form is valid and becomes the exact API payload', () => {
  assert.deepEqual(validateTestForm(valid()), {})
  const payload = formToPayload(valid())
  assert.equal(payload.agent_id, 'a1')
  assert.deepEqual(payload.forbidden_phrases, ['Codeforces', 'HackerRank'])
  assert.deepEqual(payload.criteria, { case_sensitive: false, scope: 'final', use_judge: false })
  assert.deepEqual(payload.expected_tools, { must_use: [], must_not_use: [] })
})

test('required fields are reported field by field', () => {
  const errors = validateTestForm({ ...emptyTestForm(''), turns: ['   '] })
  assert.ok(errors.name && errors.agentId && errors.turns)
})

test('a test needs at least one deterministic expectation; the judge alone is not enough', () => {
  const form = { ...valid(), requiredPhrases: '', forbiddenPhrases: '', useJudge: true, expectedBehavior: 'Be brief.' }
  assert.match(validateTestForm(form).expectedChecks, /cannot be the only check/)
  assert.equal(validateTestForm({ ...form, mustUseTools: 'calculator' }).expectedChecks, undefined)
})

test('the judge needs the expected behaviour written out', () => {
  assert.ok(validateTestForm({ ...valid(), useJudge: true, expectedBehavior: '' }).expectedBehavior)
})

test('limits mirror the backend', () => {
  assert.ok(validateTestForm({ ...valid(), turns: Array(11).fill('hi') }).turns)
  assert.ok(validateTestForm({ ...valid(), turns: ['x'.repeat(2001)] }).turns)
  assert.ok(validateTestForm({ ...valid(), requiredPhrases: 'x'.repeat(201) }).requiredPhrases)
  assert.ok(validateTestForm({ ...valid(), mustUseTools: 'bad name!' }).mustUseTools)
  assert.ok(validateTestForm({ ...valid(), name: 'n'.repeat(101) }).name)
})

test('lines become clean lists and back', () => {
  assert.deepEqual(linesToList('  a \n\n b\n'), ['a', 'b'])
  const form = testToForm({ id: 't', name: 'N', description: null, agent_id: 'a1', turns: ['x'], expected_behavior: '', required_phrases: ['p', 'q'], forbidden_phrases: [], expected_sources: ['S'], expected_tools: { must_use: ['t'], must_not_use: [] }, criteria: { scope: 'any', case_sensitive: true, use_judge: false }, enabled: false })
  assert.equal(form.requiredPhrases, 'p\nq')
  assert.equal(form.scope, 'any')
  assert.equal(form.enabled, false)
  assert.equal(testToForm({ ...{ name: 'N', agent_id: 'a', turns: [], required_phrases: [], forbidden_phrases: [], expected_sources: [], criteria: {}, enabled: true } }, { copy: true }).name, 'N (copy)')
})

test('scores and durations never invent values', () => {
  assert.equal(formatScore(null), '—')
  assert.equal(formatScore(0.75), '75%')
  assert.equal(formatScore(0), '0%')
  assert.equal(formatMs(null), '—')
  assert.equal(formatMs(1500), '1.5 s')
})

test('summarizing batch results counts every status', () => {
  const s = summarizeRuns([{ status: 'passed' }, { status: 'failed' }, { status: 'error' }, { status: 'passed' }])
  assert.deepEqual(s, { total: 4, passed: 2, failed: 1, error: 1, skipped: 0 })
})
