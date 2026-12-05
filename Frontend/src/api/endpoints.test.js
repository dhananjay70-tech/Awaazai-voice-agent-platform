import assert from 'node:assert/strict'
import { test } from 'node:test'
import { agentsApi } from './agents.js'
import { authApi } from './auth.js'
import { knowledgeApi } from './knowledge.js'
import { usersApi } from './users.js'
import { voiceAgentApi } from './voiceAgent.js'

// A recording stand-in for the client: endpoint modules only decide method, path, body and options.
function recorder() {
  const calls = []
  const record = (method) => (...args) => {
    calls.push({ method, args })
    return Promise.resolve(null)
  }
  return { calls, client: { get: record('get'), post: record('post'), put: record('put'), patch: record('patch'), delete: record('delete') } }
}

test('login and register are public and use the documented bodies', async () => {
  const { client, calls } = recorder()
  const auth = authApi(client)
  await auth.login({ email: 'a@b.co', password: 'secret' })
  await auth.register({ email: 'a@b.co', password: 'secret123', fullName: 'Ada' })
  await auth.register({ email: 'a@b.co', password: 'secret123', fullName: '' })
  assert.deepEqual(calls[0].args, ['/auth/login', { email: 'a@b.co', password: 'secret' }, { auth: false }])
  assert.deepEqual(calls[1].args[1], { email: 'a@b.co', password: 'secret123', full_name: 'Ada' })
  assert.equal(calls[1].args[2].auth, false)
  assert.deepEqual(calls[2].args[1], { email: 'a@b.co', password: 'secret123' }) // blank name is omitted
})

test('users.me and voice status use the protected paths', async () => {
  const { client, calls } = recorder()
  await usersApi(client).me()
  await voiceAgentApi(client).status()
  await voiceAgentApi(client).llmStatus()
  assert.equal(calls[0].args[0], '/users/me')
  assert.equal(calls[1].args[0], '/voice-agent/status')
  assert.equal(calls[2].args[0], '/voice-agent/llm-status')
})

test('agents API targets the owner-scoped endpoints', async () => {
  const { client, calls } = recorder()
  const agents = agentsApi(client)
  await agents.list({ limit: 10, offset: 20 })
  await agents.get('abc')
  await agents.create({ name: 'A' })
  await agents.update('abc', { name: 'B' })
  await agents.remove('abc')
  assert.deepEqual(calls.map((c) => [c.method, c.args[0]]), [
    ['get', '/agents'],
    ['get', '/agents/abc'],
    ['post', '/agents'],
    ['patch', '/agents/abc'],
    ['delete', '/agents/abc'],
  ])
  assert.deepEqual(calls[0].args[1].query, { limit: 10, offset: 20 })
  assert.deepEqual(calls[3].args[1], { name: 'B' })
})

test('agent ids are encoded so they cannot alter the path', async () => {
  const { client, calls } = recorder()
  await agentsApi(client).get('../users/me')
  assert.equal(calls[0].args[0], '/agents/..%2Fusers%2Fme')
})

test('knowledge API targets the owner-scoped endpoints and encodes ids', async () => {
  const { client, calls } = recorder()
  const knowledge = knowledgeApi(client)
  await knowledge.list({ agentId: 'a1', q: 'faq' })
  await knowledge.get('s/1')
  await knowledge.chunks('s1', { limit: 5, offset: 10 })
  await knowledge.reprocess('s1')
  await knowledge.remove('s1')
  await knowledge.attach('a1', 's1')
  await knowledge.detach('a1', 's1')
  assert.deepEqual(calls.map((c) => [c.method, c.args[0]]), [
    ['get', '/knowledge/sources'],
    ['get', '/knowledge/sources/s%2F1'],
    ['get', '/knowledge/sources/s1/chunks'],
    ['post', '/knowledge/sources/s1/reprocess'],
    ['delete', '/knowledge/sources/s1'],
    ['put', '/agents/a1/knowledge/s1'],
    ['delete', '/agents/a1/knowledge/s1'],
  ])
  assert.deepEqual(calls[0].args[1].query, { limit: 200, offset: 0, agent_id: 'a1', q: 'faq' })
  assert.deepEqual(calls[2].args[1].query, { limit: 5, offset: 10 })
})

test('knowledge upload sends a multipart form with the file and the optional agent', async () => {
  const { client, calls } = recorder()
  const knowledge = knowledgeApi(client)
  const file = new File(['hello'], 'faq.txt', { type: 'text/plain' })
  await knowledge.upload(file, { agentId: 'a1' })
  await knowledge.upload(file)
  const [first, second] = calls.map((c) => c.args[1])
  assert.ok(first instanceof FormData)
  assert.equal(first.get('file').name, 'faq.txt')
  assert.equal(first.get('agent_id'), 'a1')
  assert.equal(second.has('agent_id'), false)
  assert.equal(calls[0].args[0], '/knowledge/sources/upload')
})

test('adding a website and searching send only the fields that are set', async () => {
  const { client, calls } = recorder()
  const knowledge = knowledgeApi(client)
  await knowledge.addWebsite({ url: 'https://example.com' })
  await knowledge.addWebsite({ url: 'https://example.com', name: 'Docs', agentId: 'a1' })
  await knowledge.search({ query: 'refunds' })
  await knowledge.search({ query: 'refunds', agentId: 'a1', topK: 3 })
  assert.deepEqual(calls[0].args, ['/knowledge/sources/website', { url: 'https://example.com' }, undefined])
  assert.deepEqual(calls[1].args[1], { url: 'https://example.com', name: 'Docs', agent_id: 'a1' })
  assert.deepEqual(calls[2].args[1], { query: 'refunds' })
  assert.deepEqual(calls[3].args[1], { query: 'refunds', agent_id: 'a1', top_k: 3 })
})
