import assert from 'node:assert/strict'
import { test } from 'node:test'
import { describeLlmProviders } from './llmStatus.js'

const p = (provider, state = 'available', extra = {}) => ({ provider, configured: true, state, cooldown_remaining_seconds: 0, last_failure: null, ...extra })

test('all providers healthy shows the fallback order', () => {
  const info = describeLlmProviders({ data: { status: 'ok', providers: [p('gemini'), p('groq'), p('openrouter'), p('cloudflare')] } })
  assert.deepEqual(info, { text: '4 of 4 available', tone: 'badge-success', detail: 'Order: Gemini → Groq → OpenRouter → Cloudflare' })
})

test('a cooling provider is named with a plain reason and the time left', () => {
  const info = describeLlmProviders({
    data: { status: 'ok', providers: [p('gemini', 'cooling_down', { last_failure: 'rate_limit', cooldown_remaining_seconds: 42 }), p('groq'), p('cloudflare', 'not_configured', { configured: false })] },
  })
  assert.equal(info.text, '1 of 2 available')
  assert.equal(info.tone, 'badge-warning')
  assert.equal(info.detail, 'Gemini: rate limit or quota reached (retry in 42s)')
})

test('authentication problems tell the owner to check the key without showing any key', () => {
  const info = describeLlmProviders({ data: { status: 'ok', providers: [p('groq', 'cooling_down', { last_failure: 'auth' }), p('gemini')] } })
  assert.match(info.detail, /Groq: credentials rejected, check its API key/)
})

test('everything cooling down and nothing configured are different errors', () => {
  const cooling = describeLlmProviders({ data: { status: 'ok', providers: [p('gemini', 'cooling_down', { last_failure: 'timeout' })] } })
  assert.deepEqual([cooling.text, cooling.tone], ['All unavailable', 'badge-error'])
  const none = describeLlmProviders({ data: { status: 'ok', providers: [p('groq', 'not_configured', { configured: false })] } })
  assert.deepEqual([none.text, none.tone], ['None configured', 'badge-error'])
})

test('loading, request errors and an unreachable voice service never claim a provider count', () => {
  assert.equal(describeLlmProviders({ loading: true }).text, 'Checking…')
  assert.equal(describeLlmProviders({ error: new Error('boom') }).text, 'Status unknown')
  assert.equal(describeLlmProviders({ data: { status: 'unavailable', providers: [] } }).text, 'Not checked')
  assert.equal(describeLlmProviders({ data: { status: 'not_configured', providers: [] } }).text, 'Not checked')
})
