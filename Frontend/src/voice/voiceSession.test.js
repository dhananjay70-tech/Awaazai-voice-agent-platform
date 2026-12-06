import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createAgentSession, endAgentSession } from './voiceSession.js'

const AGENT = { id: 'agent-1', system_prompt: 'You are Acme support.' }

function fakeClient(respond) {
  const calls = []
  return {
    calls,
    createSession: async (body) => {
      calls.push({ method: 'create', body })
      return respond(body)
    },
    endSession: async (sessionId) => {
      calls.push({ method: 'end', sessionId })
      return { ended: true }
    },
  }
}

const sessionData = (overrides = {}) => ({
  session_id: 'sess-9',
  agent_id: 'agent-1',
  language: 'english',
  voice: null,
  ws_url: 'wss://voice.example.com/voice/stream',
  ws_token: 'ticket-abc',
  ws_token_expires_at: 1893456000,
  knowledge_enabled: true,
  knowledge_problem: null,
  history_enabled: true,
  history_problem: null,
  ...overrides,
})

test('the session is created through the backend with the agent id and language, and id, ticket and ws url are returned', async () => {
  const client = fakeClient(() => sessionData())
  const info = await createAgentSession({ agent: AGENT, voiceLanguage: 'english', client })
  assert.deepEqual(client.calls, [{ method: 'create', body: { language: 'english', agent_id: 'agent-1' } }])
  assert.deepEqual(info, {
    sessionId: 'sess-9',
    sessionToken: 'ticket-abc',
    wsUrl: 'wss://voice.example.com/voice/stream',
    knowledgeEnabled: true,
    knowledgeProblem: null,
    historyEnabled: true,
    historyProblem: null,
  })
})

test('a general session (no agent) sends only the language', async () => {
  const client = fakeClient(() => sessionData({ agent_id: null }))
  const info = await createAgentSession({ agent: null, voiceLanguage: 'hinglish', client })
  assert.deepEqual(client.calls[0].body, { language: 'hinglish' })
  assert.equal(info.sessionId, 'sess-9')
})

test('an agent without an id is treated as a general session', async () => {
  const client = fakeClient(() => sessionData({ agent_id: null }))
  await createAgentSession({ agent: { system_prompt: 'x' }, voiceLanguage: 'hindi', client })
  assert.deepEqual(client.calls[0].body, { language: 'hindi' })
})

test('backend errors surface their message', async () => {
  const client = {
    createSession: async () => { throw new Error('The voice service is not available') },
    endSession: async () => ({}),
  }
  await assert.rejects(createAgentSession({ agent: AGENT, voiceLanguage: 'english', client }), /voice service is not available/)
})

test('an incomplete session response is refused', async () => {
  for (const missing of ['session_id', 'ws_token', 'ws_url']) {
    const client = fakeClient(() => {
      const data = sessionData()
      delete data[missing]
      return data
    })
    await assert.rejects(createAgentSession({ agent: AGENT, voiceLanguage: 'english', client }), /incomplete voice session/)
  }
})

test('knowledge/history flags are only trusted when explicit', async () => {
  const client = fakeClient(() => sessionData({ knowledge_enabled: false, knowledge_problem: 'no token', history_enabled: false, history_problem: 'off' }))
  const info = await createAgentSession({ agent: AGENT, voiceLanguage: 'english', client })
  assert.equal(info.knowledgeEnabled, false)
  assert.equal(info.knowledgeProblem, 'no token')
  assert.equal(info.historyEnabled, false)
  assert.equal(info.historyProblem, 'off')
})

test('endAgentSession forwards the session id and swallows failures', async () => {
  const client = fakeClient(() => sessionData())
  await endAgentSession({ sessionId: 'sess-9', client })
  assert.deepEqual(client.calls, [{ method: 'end', sessionId: 'sess-9' }])

  const failing = { createSession: async () => ({}), endSession: async () => { throw new Error('offline') } }
  await endAgentSession({ sessionId: 's', client: failing }) // must not throw
})
