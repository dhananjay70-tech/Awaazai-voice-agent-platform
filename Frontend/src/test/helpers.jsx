import { act, render } from '@testing-library/react'
import { createMemoryRouter, RouterProvider } from 'react-router-dom'
import { vi } from 'vitest'
import { api, ApiError } from '../api/index.js'
import { routes } from '../app/router.jsx'
import AuthProvider from '../auth/AuthProvider.jsx'
import { session } from '../auth/session.js'
import ToastProvider from '../components/ui/Toasts.jsx'
import { emptyActivity, emptyOverview, emptyTests, emptyTools } from './analyticsFixtures.js'
import { installToolsMocks, resetTools } from './toolsMock.js'
import { installWorkflowMocks, resetWorkflows } from './workflowsMock.js'

export { makeTool, tools } from './toolsMock.js'
export { makeWorkflow, workflows } from './workflowsMock.js'

export const USER = { id: 'u1', email: 'ada@example.com', full_name: 'Ada Lovelace', is_active: true, created_at: '2026-01-01T00:00:00Z' }

export function makeAgent(overrides = {}) {
  return {
    id: 'a1',
    owner_id: 'u1',
    name: 'Alpha',
    description: 'Books appointments',
    system_prompt: 'You are a friendly receptionist.',
    language: 'en',
    voice_config: { provider: null, voice_id: null, speed: 1 },
    knowledge_strict: true,
    is_active: true,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-02T00:00:00Z',
    ...overrides,
  }
}

export const AGENTS = [
  makeAgent(),
  makeAgent({ id: 'a2', name: 'Beta', description: null, language: 'hi', is_active: false }),
  makeAgent({ id: 'a3', name: 'Gamma', description: 'Sales calls', language: 'hi-Latn' }),
]

const clone = (value) => JSON.parse(JSON.stringify(value))

export function makeSource(overrides = {}) {
  return {
    id: 's1',
    kind: 'file',
    name: 'faq.txt',
    status: 'ready',
    error_message: null,
    url: null,
    filename: 'faq.txt',
    content_type: 'text/plain',
    size_bytes: 2048,
    char_count: 900,
    chunk_count: 2,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    processed_at: '2026-01-01T00:00:05Z',
    agent_ids: [],
    ...overrides,
  }
}

/**
 * A stand-in for the Backend's knowledge endpoints that behaves like the real one: uploads and websites arrive as
 * `queued` and become `ready` (or `failed`) when the list is next fetched, attachments are stored per source, deletes
 * remove chunks, and search answers only from what is attached. Tests set `knowledge.nextStatus`/`rejectNext` to steer it.
 */
export const knowledge = { configured: true, sources: new Map(), pending: new Set(), created: 0, nextStatus: 'ready', rejectNext: null, searchResult: null }

/**
 * A stand-in for the Backend's agent endpoints that behaves like the real one: it keeps agents between calls, applies
 * a PATCH only to the fields sent, bumps updated_at, and answers a later GET with what was actually stored. Tests can
 * change a stored agent "from another tab" with changeElsewhere(), or make the server ignore fields with server.ignore.
 */
export const server = { agents: new Map(), clock: 0, ignore: [], created: 0 }

const stamp = () => `2026-02-01T00:00:${String(++server.clock).padStart(2, '0')}Z`
const notFound = () => new ApiError({ status: 404, code: 'not_found', message: 'Agent not found' })

export function changeElsewhere(id, patch) {
  Object.assign(server.agents.get(id), clone(patch), { updated_at: stamp() })
}

function resetKnowledge() {
  knowledge.configured = true
  knowledge.sources = new Map()
  knowledge.pending = new Set()
  knowledge.created = 0
  knowledge.nextStatus = 'ready'
  knowledge.rejectNext = null
  knowledge.searchResult = null
}

function settle() {
  for (const source of knowledge.sources.values()) {
    if (knowledge.pending.has(source.id)) {
      knowledge.pending.delete(source.id)
      source.status = knowledge.nextStatus
      source.error_message = source.status === 'failed' ? 'Processing failed unexpectedly. Please try again.' : null
      source.chunk_count = source.status === 'ready' ? 2 : 0
    }
  }
}

function failIfRequested() {
  if (knowledge.rejectNext) {
    const error = knowledge.rejectNext
    knowledge.rejectNext = null
    throw error
  }
}

const missing = () => new ApiError({ status: 404, code: 'not_found', message: 'Knowledge source not found' })

function resetServer() {
  server.agents = new Map(AGENTS.map((agent) => [agent.id, clone(agent)]))
  server.clock = 0
  server.ignore = []
  server.created = 0
}

/** Fresh, working defaults for every API call; a test overrides only what it cares about. */
export function resetApi() {
  resetServer()
  vi.mocked(api.auth.login).mockReset().mockResolvedValue({ access_token: 'tok', token_type: 'bearer', expires_in: 1800 })
  vi.mocked(api.auth.register).mockReset().mockResolvedValue(USER)
  vi.mocked(api.users.me).mockReset().mockResolvedValue(USER)
  vi.mocked(api.agents.list).mockReset().mockImplementation(async () => [...server.agents.values()].map(clone))
  const ALL = ['workspace:read', 'workspace:update', 'members:read', 'members:invite', 'members:manage', 'agents:read', 'agents:create', 'agents:update', 'agents:delete']
  const personal = { id: 'w-personal', name: 'Ada’s workspace', is_personal: true, role: 'owner', permissions: ALL, member_count: 1, created_at: '2026-01-01T00:00:00Z' }
  vi.mocked(api.workspaces.list).mockReset().mockResolvedValue([personal])
  vi.mocked(api.workspaces.current).mockReset().mockResolvedValue(personal)
  vi.mocked(api.workspaces.members).mockReset().mockResolvedValue([{ id: 'm1', user_id: 'u1', email: USER.email, full_name: USER.full_name, role: 'owner', status: 'active', joined_at: '2026-01-01T00:00:00Z', is_you: true }])
  vi.mocked(api.workspaces.invitations).mockReset().mockResolvedValue([])
  for (const name of ['create', 'rename', 'changeRole', 'removeMember', 'invite', 'resendInvitation', 'cancelInvitation', 'lookupInvitation', 'acceptInvitation']) vi.mocked(api.workspaces[name]).mockReset()
  vi.mocked(api.telephony.config).mockReset().mockResolvedValue({
    provider: 'plivo',
    ready: false,
    inbound_ready: false,
    checks: [{ id: 'encryption', label: 'Credential encryption', ok: false, detail: 'Set TOOLS_ENCRYPTION_KEY in Backend/.env; credentials are refused without it.' }],
    setup_checks: [
      { id: 'provider_connected', label: 'Provider connected', ok: false, detail: 'Connect and verify Plivo or Twilio first.' },
      { id: 'number_verified', label: 'Number verified', ok: false, detail: 'Import, buy, or verify a phone number.' },
      { id: 'public_url', label: 'Public HTTPS URL for webhooks', ok: false, detail: 'Set TELEPHONY_PUBLIC_BASE_URL.' },
      { id: 'voice_ws', label: 'Secure WebSocket URL for call audio', ok: false, detail: 'Set TELEPHONY_VOICE_WS_URL.' },
      { id: 'internal_secret', label: 'Backend ⇄ VoiceAgent shared secret', ok: false, detail: 'Set TELEPHONY_INTERNAL_SECRET.' },
      { id: 'agent_assigned', label: 'Agent assigned', ok: false, detail: 'Assign a voice-capable AwaazAI agent.' },
      { id: 'inbound_ready', label: 'Inbound calling ready', ok: false, detail: 'Complete the missing checks above.' },
    ],
    providers: [],
    answer_url: null,
    hangup_url: null,
    stream_status_url: null,
    stream_ws_url: null,
  })
  vi.mocked(api.telephony.connections).mockReset().mockResolvedValue([])
  vi.mocked(api.telephony.connection).mockReset().mockResolvedValue(null)
  vi.mocked(api.telephony.numbers).mockReset().mockResolvedValue([])
  vi.mocked(api.telephony.calls).mockReset().mockResolvedValue({ items: [], total: 0, limit: 10, offset: 0 })
  for (const name of ['connect', 'verify', 'disconnect', 'sync', 'search', 'buy', 'addOwnNumber', 'verifyNumber', 'testRouting', 'update', 'forget']) vi.mocked(api.telephony[name]).mockReset()
  vi.mocked(api.agentTests.list).mockReset().mockResolvedValue({ items: [], total: 0, limit: 20, offset: 0 })
  for (const name of ['get', 'create', 'update', 'remove', 'run', 'runBatch', 'runs', 'getRun']) vi.mocked(api.agentTests[name]).mockReset()
  vi.mocked(api.analytics.overview).mockReset().mockResolvedValue(emptyOverview())
  vi.mocked(api.analytics.activity).mockReset().mockResolvedValue(emptyActivity())
  vi.mocked(api.analytics.tests).mockReset().mockResolvedValue(emptyTests())
  vi.mocked(api.analytics.tools).mockReset().mockResolvedValue(emptyTools())
  vi.mocked(api.analytics.agent).mockReset()
  vi.mocked(api.conversations.list).mockReset().mockResolvedValue({ items: [], total: 0, limit: 20, offset: 0 })
  vi.mocked(api.conversations.stats).mockReset().mockResolvedValue({ total: 0, by_status: { in_progress: 0, completed: 0, failed: 0, cancelled: 0 }, by_outcome: {}, total_messages: 0, average_duration_seconds: null })
  vi.mocked(api.conversations.get).mockReset()
  vi.mocked(api.conversations.remove).mockReset().mockResolvedValue(undefined)
  vi.mocked(api.agents.get).mockReset().mockImplementation(async (id) => {
    if (!server.agents.has(id)) throw notFound()
    return clone(server.agents.get(id))
  })
  vi.mocked(api.agents.create).mockReset().mockImplementation(async (payload) => {
    const agent = makeAgent({ ...payload, id: `new-${++server.created}`, created_at: stamp(), updated_at: stamp() })
    server.agents.set(agent.id, agent)
    return clone(agent)
  })
  vi.mocked(api.agents.update).mockReset().mockImplementation(async (id, patch) => {
    const agent = server.agents.get(id)
    if (!agent) throw notFound()
    for (const [key, value] of Object.entries(patch)) if (!server.ignore.includes(key)) agent[key] = clone(value)
    agent.updated_at = stamp()
    return clone(agent)
  })
  vi.mocked(api.agents.remove).mockReset().mockImplementation(async (id) => {
    if (!server.agents.delete(id)) throw notFound()
    return null
  })
  resetKnowledge()
  resetTools()
  installToolsMocks()
  resetWorkflows()
  installWorkflowMocks()
  const addSource = (fields, agentId) => {
    const source = makeSource({ id: `ks-${++knowledge.created}`, status: 'queued', chunk_count: 0, processed_at: null, agent_ids: agentId ? [agentId] : [], ...fields })
    knowledge.sources.set(source.id, source)
    knowledge.pending.add(source.id) // finishes (ready or failed) the next time the list is fetched, like the real indexer
    return clone(source)
  }
  const find = (id) => knowledge.sources.get(id) ?? (() => { throw missing() })()
  vi.mocked(api.knowledge.status).mockReset().mockImplementation(async () => ({
    embeddings_configured: knowledge.configured,
    embedding_model: knowledge.configured ? 'gemini-embedding-001' : null,
    dimensions: 768,
    setup_hint: knowledge.configured ? null : 'Knowledge base embeddings are not configured. Set GEMINI_API_KEY in Backend/.env and restart the backend.',
  }))
  vi.mocked(api.knowledge.list).mockReset().mockImplementation(async () => {
    settle()
    return [...knowledge.sources.values()].reverse().map(clone)
  })
  vi.mocked(api.knowledge.get).mockReset().mockImplementation(async (id) => ({ ...clone(find(id)), preview: `Extracted text of ${find(id).name}` }))
  vi.mocked(api.knowledge.chunks).mockReset().mockImplementation(async (id) => {
    find(id)
    return [{ id: `${id}-c0`, chunk_index: 0, content: 'Refunds are accepted within 30 days.' }]
  })
  vi.mocked(api.knowledge.upload).mockReset().mockImplementation(async (file, { agentId } = {}) => {
    failIfRequested()
    return addSource({ name: file.name, filename: file.name, size_bytes: file.size }, agentId)
  })
  vi.mocked(api.knowledge.addWebsite).mockReset().mockImplementation(async ({ url, name, agentId }) => {
    failIfRequested()
    return addSource({ kind: 'website', name: name ?? url, url, filename: null, content_type: 'text/html', size_bytes: null }, agentId)
  })
  vi.mocked(api.knowledge.reprocess).mockReset().mockImplementation(async (id) => {
    failIfRequested()
    const source = find(id)
    source.status = 'queued'
    source.error_message = null
    knowledge.pending.add(id)
    return clone(source)
  })
  vi.mocked(api.knowledge.remove).mockReset().mockImplementation(async (id) => {
    failIfRequested()
    find(id)
    knowledge.sources.delete(id)
    return null
  })
  vi.mocked(api.knowledge.attach).mockReset().mockImplementation(async (agentId, id) => {
    failIfRequested()
    const source = find(id)
    if (!source.agent_ids.includes(agentId)) source.agent_ids.push(agentId)
    return clone(source)
  })
  vi.mocked(api.knowledge.detach).mockReset().mockImplementation(async (agentId, id) => {
    failIfRequested()
    const source = find(id)
    source.agent_ids = source.agent_ids.filter((item) => item !== agentId)
    return null
  })
  vi.mocked(api.knowledge.search).mockReset().mockImplementation(async ({ query, agentId }) => {
    failIfRequested()
    if (knowledge.searchResult) return knowledge.searchResult
    const ready = [...knowledge.sources.values()].filter((source) => source.status === 'ready' && (!agentId || source.agent_ids.includes(agentId)))
    return {
      searched_sources: ready.length,
      results: ready.length ? [{ chunk_id: 'c1', source_id: ready[0].id, source_name: ready[0].name, chunk_index: 0, content: `Answer about ${query}`, score: 0.72 }] : [],
    }
  })
  vi.mocked(api.voiceAgent.voices).mockReset().mockResolvedValue({
    status: 'ok',
    configured: true,
    provider: 'sarvam',
    model: 'bulbul:v4-flash',
    note: null,
    voices: [
      { id: 'default', name: 'Provider default', provider: 'sarvam', languages: ['english', 'hindi', 'hinglish'], is_default: true },
      { id: 'aayan_hi_conversational', name: 'Aayan', provider: 'sarvam', languages: ['hindi'], style: 'conversational' },
      { id: 'ishita_en_customer', name: 'Ishita', provider: 'sarvam', languages: ['english'], style: 'customer' },
      { id: 'simran_enhi_customer', name: 'Simran', provider: 'sarvam', languages: ['hinglish'], style: 'customer' },
    ],
  })
  vi.mocked(api.voiceAgent.previewVoice).mockReset().mockResolvedValue(new Blob(['mp3'], { type: 'audio/mpeg' }))
  vi.mocked(api.voiceAgent.status).mockReset().mockResolvedValue({ configured: true, status: 'ok', detail: null, ws_url: 'ws://127.0.0.1:8001/voice/stream' })
  vi.mocked(api.voiceAgent.createSession).mockReset().mockResolvedValue({
    session_id: 'sess-1', agent_id: null, language: 'english', voice: null,
    ws_url: 'wss://voice.test/voice/stream', ws_token: 'ticket-1', ws_token_expires_at: 1893456000,
    knowledge_enabled: false, knowledge_problem: null, history_enabled: true, history_problem: null,
  })
  vi.mocked(api.voiceAgent.endSession).mockReset().mockResolvedValue({ ended: true })
  vi.mocked(api.voiceAgent.llmStatus).mockReset().mockResolvedValue({
    status: 'ok',
    providers: [
      { provider: 'gemini', model: 'gemini-3.5-flash', priority: 1, configured: true, state: 'cooling_down', cooldown_remaining_seconds: 42, last_failure: 'rate_limit' },
      { provider: 'groq', model: 'qwen/qwen3.8-27b', priority: 2, configured: true, state: 'available', cooldown_remaining_seconds: 0, last_failure: null },
    ],
  })
  vi.mocked(api.integrations.catalog).mockReset().mockResolvedValue({
    secrets_configured: true,
    runtime_configured: true,
    providers: [
      {
        key: 'openai_llm',
        title: 'OpenAI',
        description: 'GPT language models',
        kind: 'llm',
        credentials: [{ name: 'api_key', label: 'API key', help: 'sk-...' }],
        settings: [],
        setup_help: null,
        connection: null,
      },
      {
        key: 'deepgram_stt',
        title: 'Deepgram',
        description: 'Speech-to-text',
        kind: 'stt',
        credentials: [{ name: 'api_key', label: 'API key', help: 'Token' }],
        settings: [],
        setup_help: null,
        connection: { status: 'connected', account_label: 'acct-1', validated_at: '2026-01-01T00:00:00Z', error_message: null },
      },
    ],
  })
  for (const name of ['connect', 'revalidate', 'disconnect']) vi.mocked(api.integrations[name]).mockReset()
}

export function signIn() {
  act(() => {
    session.startChecking('test-token')
    session.authenticate(USER)
  })
}

/** Render the real route table at `path`. Signed in by default. */
export function renderApp(path = '/', { signedIn = true } = {}) {
  if (signedIn) signIn()
  const router = createMemoryRouter(routes, { initialEntries: [path] })
  const utils = render(
    <AuthProvider>
      <ToastProvider>
        <RouterProvider router={router} />
      </ToastProvider>
    </AuthProvider>,
  )
  return { router, ...utils }
}
