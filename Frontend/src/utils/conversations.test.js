import assert from 'node:assert/strict'
import test from 'node:test'
import { describeError, exportFilename, formatSeconds, shortRef, transcriptJson, transcriptText, unsavedWrites } from './conversations.js'

const conversation = { id: 'abcdef12-0000-0000-0000-000000000000', agent_name: 'Asha', status: 'completed', started_at: '2026-01-01T10:00:00Z', ended_at: '2026-01-01T10:01:00Z', metadata: {} }
const messages = [
  { sequence_number: 2, role: 'assistant', timestamp: '2026-01-01T10:00:05Z', content: 'नमस्ते! Kaise help karoon?' },
  { sequence_number: 1, role: 'user', timestamp: '2026-01-01T10:00:02Z', content: 'Hello, मुझे help चाहिए' },
]

test('formatSeconds reads naturally and never invents a duration', () => {
  assert.equal(formatSeconds(null), '—')
  assert.equal(formatSeconds(0), '0s')
  assert.equal(formatSeconds(75), '1m 15s')
  assert.equal(formatSeconds(3700), '1h 1m')
})

test('shortRef is the first 8 characters', () => {
  assert.equal(shortRef(conversation.id), 'abcdef12')
  assert.equal(shortRef(undefined), '—')
})

test('the TXT transcript is chronological and keeps Hindi, Hinglish and English intact', () => {
  const text = transcriptText(conversation, messages)
  assert.ok(text.indexOf('User: Hello, मुझे help चाहिए') < text.indexOf('Assistant: नमस्ते! Kaise help karoon?'))
  assert.match(text, /^Conversation abcdef12-/)
  assert.match(text, /Status: Completed/)
})

test('the JSON export carries the record and the sorted messages only', () => {
  const parsed = JSON.parse(transcriptJson({ ...conversation, messages, tool_calls: [], workflow_runs: [] }, messages))
  assert.deepEqual(parsed.messages.map((m) => m.sequence_number), [1, 2])
  assert.equal(parsed.conversation.id, conversation.id)
  assert.equal('messages' in parsed.conversation, false)
  assert.equal(exportFilename(conversation, 'txt'), 'conversation-abcdef12.txt')
})

test('error codes are explained and unknown ones are shown as codes, not as invented prose', () => {
  assert.match(describeError('llm_timeout'), /did not answer in time/)
  assert.equal(describeError('weird_code'), 'Error code: weird_code')
  assert.equal(describeError(null), null)
})

test('unsavedWrites reports only real counts', () => {
  assert.equal(unsavedWrites({ metadata: { unsaved_writes: 3 } }), 3)
  assert.equal(unsavedWrites({ metadata: {} }), 0)
  assert.equal(unsavedWrites({ metadata: { unsaved_writes: 'x' } }), 0)
})
