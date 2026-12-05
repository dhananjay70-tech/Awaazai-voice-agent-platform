import { vi } from 'vitest'
import { api, ApiError } from '../api/index.js'

const clone = (value) => JSON.parse(JSON.stringify(value))

export function makeTool(overrides = {}) {
  return {
    id: 't1',
    name: 'get_weather',
    description: 'Get the weather for a city. Use when the caller asks about weather.',
    type: 'http',
    enabled: true,
    requires_confirmation: false,
    config: { method: 'GET', url: 'https://api.example.com/weather/{{city}}', query: {}, headers: {}, body: null, timeout_seconds: 8, max_response_bytes: 32768 },
    input_schema: [{ name: 'city', type: 'string', description: 'City name', required: true }],
    secret_header_names: [],
    agent_ids: [],
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

const CALCULATOR = {
  name: 'calculator', title: 'Calculator', description: 'Evaluate an arithmetic expression exactly.', output: '{expression, result}', timeout_seconds: 2, permission: 'read_only',
  input_schema: [{ name: 'expression', type: 'string', description: 'The expression', required: true }],
}
const GITHUB = {
  provider: 'github', title: 'GitHub', description: 'Read open issues and create issues in ONE repository.', needs_repo: true,
  setup_help: 'GitHub → Settings → Developer settings → Fine-grained tokens.',
  credentials: [{ name: 'token', label: 'Personal access token', help: 'Issues read/write.' }],
  actions: [
    { name: 'list_issues', title: 'List issues', description: 'List recent issues.', input_schema: [], consequential: false },
    { name: 'create_issue', title: 'Create an issue', description: 'Open a new issue.', input_schema: [{ name: 'title', type: 'string', required: true }], consequential: true },
  ],
}

/** The stand-in for the Backend's tools endpoints. Tests steer it through these fields. */
export const tools = { items: new Map(), created: 0, connection: null, secretsConfigured: true, testResult: null, history: [], failNext: null, tokenOk: 'good-token' }

export function resetTools() {
  tools.items = new Map()
  tools.created = 0
  tools.connection = null
  tools.secretsConfigured = true
  tools.testResult = null
  tools.history = []
  tools.failNext = null
}

const notFound = () => new ApiError({ status: 404, code: 'not_found', message: 'Tool not found' })
const unprocessable = (field, message) => new ApiError({ status: 422, code: 'tool_config_invalid', message: 'Fix the highlighted fields and try again.', details: [{ field, message }] })
const find = (id) => tools.items.get(id) ?? (() => { throw notFound() })()
const maybeFail = () => {
  if (tools.failNext) {
    const error = tools.failNext
    tools.failNext = null
    throw error
  }
}
function check(payload, ignoreId) {
  if ([...tools.items.values()].some((t) => t.name === payload.name && t.id !== ignoreId)) throw new ApiError({ status: 409, code: 'tool_name_conflict', message: 'You already have a tool with this name.' })
  if (payload.config?.url && /localhost|127\.0\.0\.1|169\.254/.test(payload.config.url)) throw unprocessable('config.url', 'Internal or local addresses are not allowed.')
}

export function installToolsMocks() {
  vi.mocked(api.tools.catalog).mockReset().mockImplementation(async () => ({
    http: { methods: ['GET', 'POST', 'PUT', 'PATCH', 'DELETE'], ports: [80, 443] },
    functions: [clone(CALCULATOR)],
    integrations: [{ ...clone(GITHUB), connection: tools.connection && clone(tools.connection) }],
    secrets_configured: tools.secretsConfigured,
    unsupported: ['Running your own code is not supported: Custom Function tools can only use the approved functions listed here.', 'Integrations other than the ones listed here are not available yet.'],
  }))
  vi.mocked(api.tools.list).mockReset().mockImplementation(async () => [...tools.items.values()].reverse().map(clone))
  vi.mocked(api.tools.get).mockReset().mockImplementation(async (id) => clone(find(id)))
  vi.mocked(api.tools.create).mockReset().mockImplementation(async (payload) => {
    maybeFail()
    check(payload)
    const secretNames = Object.keys(payload.secret_headers ?? {})
    if (secretNames.length && !tools.secretsConfigured) throw new ApiError({ status: 503, code: 'tools_secrets_not_configured', message: 'Secrets cannot be stored because TOOLS_ENCRYPTION_KEY is not set.' })
    const input = payload.type === 'function' ? CALCULATOR.input_schema : payload.type === 'integration' ? [] : payload.input_schema
    const tool = makeTool({ id: `tool-${++tools.created}`, ...payload, input_schema: input, secret_header_names: secretNames, agent_ids: [] })
    delete tool.secret_headers
    tools.items.set(tool.id, tool)
    return clone(tool)
  })
  vi.mocked(api.tools.update).mockReset().mockImplementation(async (id, changes) => {
    maybeFail()
    const tool = find(id)
    check({ ...tool, ...changes }, id)
    const { secret_headers: secrets, ...rest } = changes
    Object.assign(tool, rest)
    if (secrets !== undefined) tool.secret_header_names = Object.keys(secrets)
    return clone(tool)
  })
  vi.mocked(api.tools.remove).mockReset().mockImplementation(async (id) => {
    maybeFail()
    find(id)
    tools.items.delete(id)
    return null
  })
  vi.mocked(api.tools.enable).mockReset().mockImplementation(async (id) => {
    maybeFail()
    find(id).enabled = true
    return clone(find(id))
  })
  vi.mocked(api.tools.disable).mockReset().mockImplementation(async (id) => {
    maybeFail()
    find(id).enabled = false
    return clone(find(id))
  })
  vi.mocked(api.tools.validate).mockReset().mockResolvedValue({ valid: true, warnings: [] })
  vi.mocked(api.tools.test).mockReset().mockImplementation(async (id, { arguments: args, confirmed } = {}) => {
    maybeFail()
    const tool = find(id)
    if (tools.testResult) return clone(tools.testResult)
    if (tool.requires_confirmation && !confirmed) return { status: 'confirmation_required', content: '', message: 'It was NOT run.', error_code: 'confirmation_required', duration_ms: 1 }
    return { status: 'success', content: JSON.stringify({ ok: true, args }), message: null, error_code: null, duration_ms: 12 }
  })
  vi.mocked(api.tools.executions).mockReset().mockImplementation(async () => clone(tools.history))
  vi.mocked(api.tools.connect).mockReset().mockImplementation(async (provider, credentials) => {
    maybeFail()
    if (credentials.token !== tools.tokenOk) throw new ApiError({ status: 422, code: 'integration_credentials_invalid', message: 'GitHub rejected this token.' })
    tools.connection = { provider, status: 'connected', account_label: 'octocat', validated_at: '2026-02-01T00:00:00Z', error_message: null }
    return clone(tools.connection)
  })
  vi.mocked(api.tools.revalidate).mockReset().mockImplementation(async () => clone(tools.connection))
  vi.mocked(api.tools.disconnect).mockReset().mockImplementation(async () => {
    tools.connection = null
    return null
  })
  vi.mocked(api.tools.attach).mockReset().mockImplementation(async (agentId, toolId) => {
    maybeFail()
    const tool = find(toolId)
    if (!tool.agent_ids.includes(agentId)) tool.agent_ids.push(agentId)
    return clone(tool)
  })
  vi.mocked(api.tools.detach).mockReset().mockImplementation(async (agentId, toolId) => {
    maybeFail()
    const tool = find(toolId)
    tool.agent_ids = tool.agent_ids.filter((id) => id !== agentId)
    return null
  })
}
