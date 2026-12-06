import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createAgentSession, endAgentSession, voiceHttpOrigin } from './voiceSession.js'

const AGENT = { id: 'agent-1', system_prompt: 'You are Acme support.' }
const WS_URL = 'ws://127.0.0.1:8001/voice/stream'

function fakeFetch(respond) {
  const calls = []
  const impl = async (url, init) => {
    calls.push({ url, init })
    return respond(url, init)
  }
  return { impl, calls }
}

const json = (status, body) => ({ ok: status >= 200 && status < 300, status, json: async () => body })

test('the voice service address is derived from the websocket address', () => {
  assert.equal(voiceHttpOrigin(WS_URL), 'http://127.0.0.1:8001')
  assert.equal(voiceHttpOrigin('wss://localhost:9000/voice/stream'), 'https://localhost:9000')
  assert.equal(voiceHttpOrigin('wss://voice.example.com/voice/stream'), 'https://voice.example.com')
})

test('a deployed wss:// service gets its session over https', async () => {
  const fetch = fakeFetch(() => json(200, { session_id: 'sess-1' }))
  await createAgentSession({ wsUrl: 'wss://voice.example.com/voice/stream', agent: AGENT, voiceLanguage: 'english', token: 'tok', fetchImpl: fetch.impl })
  assert.equal(fetch.calls[0].url, 'https://voice.example.com/voice/session')
})

test('the session is created with the agent, its prompt and the user token, and the session id is returned', async () => {
  const fetch = fakeFetch(() => json(200, { session_id: 'sess-9', agent_id: 'agent-1', language: 'english' }))
  const id = await createAgentSession({ wsUrl: WS_URL, agent: AGENT, voiceLanguage: 'english', token: 'tok-1', fetchImpl: fetch.impl })
  assert.deepEqual(id, { sessionId: 'sess-9', knowledgeEnabled: true, knowledgeProblem: null, historyEnabled: false, historyProblem: null })
  const [{ url, init }] = fetch.calls
  assert.equal(url, 'http://127.0.0.1:8001/voice/session')
  assert.equal(init.method, 'POST')
  assert.equal(init.headers.Authorization, 'Bearer tok-1')
  assert.deepEqual(JSON.parse(init.body), { agent_id: 'agent-1', system_prompt: 'You are Acme support.', language: 'english', voice: null })
})

test('without a token the session is still created, just without Authorization', async () => {
  const fetch = fakeFetch(() => json(200, { session_id: 's' }))
  await createAgentSession({ wsUrl: WS_URL, agent: AGENT, voiceLanguage: 'hindi', token: null, fetchImpl: fetch.impl })
  assert.equal(fetch.calls[0].init.headers.Authorization, undefined)
})

test('a refusal from the voice service is reported with its message', async () => {
  const fetch = fakeFetch(() => json(422, { error: { code: 'x', message: 'Unsupported voice' } }))
  await assert.rejects(
    createAgentSession({ wsUrl: WS_URL, agent: AGENT, voiceLanguage: 'english', token: 't', fetchImpl: fetch.impl }),
    /could not prepare this agent: Unsupported voice/,
  )
})

test('a response without a session id is an error, not a silent fallback', async () => {
  const fetch = fakeFetch(() => json(200, { nope: true }))
  await assert.rejects(createAgentSession({ wsUrl: WS_URL, agent: AGENT, voiceLanguage: 'english', token: 't', fetchImpl: fetch.impl }), /could not prepare/)
})

test('an unreachable voice service gives a clear error that does not leak the token', async () => {
  const fetch = fakeFetch(() => {
    throw new TypeError('Failed to fetch')
  })
  await assert.rejects(
    createAgentSession({ wsUrl: WS_URL, agent: AGENT, voiceLanguage: 'english', token: 'SECRET-TOKEN', fetchImpl: fetch.impl }),
    (error) => /Check that VoiceAgent is running/.test(error.message) && error.message.includes('127.0.0.1:8001') && !error.message.includes('SECRET-TOKEN'),
  )
})

test('the session reports when knowledge is not active, and why', async () => {
  const fetch = fakeFetch(() => json(200, { session_id: 's', knowledge_enabled: false, knowledge_problem: 'VoiceAgent has no BACKEND_BASE_URL' }))
  const info = await createAgentSession({ wsUrl: WS_URL, agent: AGENT, voiceLanguage: 'english', token: 't', fetchImpl: fetch.impl })
  assert.deepEqual(info, { sessionId: 's', knowledgeEnabled: false, knowledgeProblem: 'VoiceAgent has no BACKEND_BASE_URL', historyEnabled: false, historyProblem: null })
})

test('the session reports whether the conversation will be saved, and why not', async () => {
  const on = await createAgentSession({ wsUrl: WS_URL, agent: AGENT, voiceLanguage: 'english', token: 't', fetchImpl: fakeFetch(() => json(200, { session_id: 's', history_enabled: true })).impl })
  assert.equal(on.historyEnabled, true)
  const off = await createAgentSession({ wsUrl: WS_URL, agent: AGENT, voiceLanguage: 'english', token: null, fetchImpl: fakeFetch(() => json(200, { session_id: 's', history_enabled: false, history_problem: 'you are not signed in' })).impl })
  assert.deepEqual([off.historyEnabled, off.historyProblem], [false, 'you are not signed in'])
})

test('ending a conversation tells the voice service (no token is sent: it already holds it) and survives page close', async () => {
  const fetch = fakeFetch(() => json(202, { ended: true }))
  await endAgentSession({ wsUrl: WS_URL, sessionId: 'sess-9', fetchImpl: fetch.impl })
  const [{ url, init }] = fetch.calls
  assert.equal(url, 'http://127.0.0.1:8001/voice/session/end')
  assert.equal(init.method, 'POST')
  assert.deepEqual(JSON.parse(init.body), { session_id: 'sess-9' })
  assert.equal(init.keepalive, true)
  assert.equal(init.headers.Authorization, undefined)
})

test('a failure to report the end is swallowed: it only means call-ended workflows do not run', async () => {
  await endAgentSession({ wsUrl: WS_URL, sessionId: 's', fetchImpl: async () => { throw new Error('offline') } })
})
