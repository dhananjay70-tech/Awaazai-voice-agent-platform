import { vi } from 'vitest'
import { api, ApiError } from '../api/index.js'
import { tools } from './toolsMock.js'

const clone = (value) => JSON.parse(JSON.stringify(value))

export function makeWorkflow(overrides = {}) {
  return {
    id: 'w1',
    name: 'summarize_call',
    description: 'Summarize every call.',
    agent_id: 'a1',
    trigger_type: 'call_ended',
    inputs: [],
    steps: [{ id: 'sum', name: 'Summarize', action: 'summarize', config: { text: '{{trigger.transcript}}', max_words: 120 }, on_failure: null, retries: 0 }],
    on_failure: 'stop',
    enabled: false,
    needs_confirmation: false,
    last_execution: null,
    created_at: '2026-01-01T00:00:00Z',
    updated_at: '2026-01-01T00:00:00Z',
    ...overrides,
  }
}

/** The stand-in for the Backend's workflow endpoints. Tests steer it through these fields. */
export const workflows = { items: new Map(), executions: new Map(), keys: new Map(), created: 0, runStatus: 'success', failNext: null, needsConfirmation: false }

export function resetWorkflows() {
  workflows.items = new Map()
  workflows.executions = new Map()
  workflows.keys = new Map()
  workflows.created = 0
  workflows.runStatus = 'success'
  workflows.failNext = null
  workflows.needsConfirmation = false
}

const notFound = () => new ApiError({ status: 404, code: 'not_found', message: 'Workflow not found' })
const invalid = (field, message) => new ApiError({ status: 422, code: 'workflow_invalid', message: 'Fix the highlighted fields and try again.', details: [{ field, message }] })
const find = (id) => workflows.items.get(id) ?? (() => { throw notFound() })()
const maybeFail = () => {
  if (workflows.failNext) {
    const error = workflows.failNext
    workflows.failNext = null
    throw error
  }
}

function check(payload, ignoreId) {
  if ([...workflows.items.values()].some((w) => w.name === payload.name && w.id !== ignoreId)) throw new ApiError({ status: 409, code: 'workflow_name_conflict', message: 'You already have a workflow with this name.' })
  payload.steps.forEach((step, index) => {
    if (!['tool', 'function', 'http_request', 'summarize', 'extract', 'condition'].includes(step.action)) throw invalid(`steps[${index}].action`, 'Unsupported step type.')
    if (step.action === 'http_request' && /localhost|127\.0\.0\.1/.test(step.config.url)) throw invalid(`steps[${index}].config.url`, 'Internal or local addresses are not allowed.')
    if (step.action === 'tool') {
      const tool = [...tools.items.values()].find((t) => t.name === step.config.tool)
      if (!tool) throw invalid(`steps[${index}].config.tool`, 'Choose one of your tools.')
      if (!tool.agent_ids.includes(payload.agent_id)) throw invalid(`steps[${index}].config.tool`, `“${tool.name}” is not attached to this workflow’s agent. Attach it in the agent’s Tools tab.`)
    }
  })
}

const confirms = (workflow) =>
  workflows.needsConfirmation || workflow.steps.some((s) => s.action === 'tool' && [...tools.items.values()].some((t) => t.name === s.config.tool && t.requires_confirmation)) || workflow.steps.some((s) => s.action === 'http_request' && s.config.method !== 'GET')

const withLast = (workflow) => {
  const runs = [...workflows.executions.values()].filter((e) => e.workflow_id === workflow.id)
  const last = runs[runs.length - 1]
  return { ...clone(workflow), needs_confirmation: confirms(workflow), last_execution: last ? { id: last.id, status: last.status, trigger: last.trigger, started_at: last.started_at, duration_ms: last.duration_ms } : null }
}

const detail = (execution) => clone(execution)

export function installWorkflowMocks() {
  vi.mocked(api.workflows.catalog).mockReset().mockImplementation(async () => {
    const httpTools = [...tools.items.values()].filter((t) => t.type === 'http').map((t) => t.name)
    return {
      triggers: [
        { type: 'manual', description: 'Run it yourself, to test. Nothing starts it automatically.' },
        { type: 'call_started', description: 'Runs when a conversation with the agent starts.' },
        { type: 'call_ended', description: 'Runs after a conversation ends. Never delays the caller.' },
        { type: 'agent_action', description: 'The agent can run it during a conversation when its description fits.' },
      ],
      actions: ['tool', 'function', 'http_request', 'summarize', 'extract', 'condition'].map((name) => ({ name, title: name, description: name, config: '' })),
      operators: ['equals', 'not_equals', 'contains', 'greater_than', 'less_than', 'exists', 'not_exists'],
      limits: { max_steps: 20, max_seconds: 60, max_retries: 2 },
      llm_configured: true,
      unsupported: ['Email, SMS, calendar and CRM actions are not built in. To reach one, add an HTTP API tool for its API and use it in a “Run a tool” step.', 'A workflow cannot start another workflow.'],
      templates: { appointment: { http_tools: httpTools, available: httpTools.length > 0, requirement: httpTools.length ? null : 'Create at least one HTTP API tool for your scheduling service (a tool to check availability and one to book) on the Tools page first.' } },
    }
  })
  vi.mocked(api.workflows.list).mockReset().mockImplementation(async ({ agentId } = {}) => [...workflows.items.values()].filter((w) => !agentId || w.agent_id === agentId).reverse().map(withLast))
  vi.mocked(api.workflows.get).mockReset().mockImplementation(async (id) => withLast(find(id)))
  vi.mocked(api.workflows.create).mockReset().mockImplementation(async (payload) => {
    maybeFail()
    check(payload)
    const workflow = makeWorkflow({ ...payload, id: `wf-${++workflows.created}`, last_execution: null })
    workflows.items.set(workflow.id, workflow)
    return withLast(workflow)
  })
  vi.mocked(api.workflows.update).mockReset().mockImplementation(async (id, payload) => {
    maybeFail()
    const workflow = find(id)
    check({ ...workflow, ...payload }, id)
    Object.assign(workflow, clone(payload))
    return withLast(workflow)
  })
  vi.mocked(api.workflows.remove).mockReset().mockImplementation(async (id) => {
    maybeFail()
    find(id)
    workflows.items.delete(id)
    for (const run of workflows.executions.values()) if (run.workflow_id === id) run.workflow_id = null
    return null
  })
  vi.mocked(api.workflows.enable).mockReset().mockImplementation(async (id) => {
    maybeFail()
    find(id).enabled = true
    return withLast(find(id))
  })
  vi.mocked(api.workflows.disable).mockReset().mockImplementation(async (id) => {
    maybeFail()
    find(id).enabled = false
    return withLast(find(id))
  })
  vi.mocked(api.workflows.duplicate).mockReset().mockImplementation(async (id) => {
    maybeFail()
    const source = find(id)
    const copy = makeWorkflow({ ...clone(source), id: `wf-${++workflows.created}`, name: `${source.name}_copy`, enabled: false })
    workflows.items.set(copy.id, copy)
    return withLast(copy)
  })
  vi.mocked(api.workflows.validate).mockReset().mockResolvedValue({ valid: true })
  vi.mocked(api.workflows.run).mockReset().mockImplementation(async (id, { input, confirmed, idempotencyKey } = {}) => {
    maybeFail()
    const workflow = find(id)
    if (confirms(workflow) && !confirmed) throw new ApiError({ status: 409, code: 'confirmation_required', message: 'This workflow changes something outside AwaazAI. Confirm to run it.' })
    const existing = idempotencyKey && workflows.keys.get(`${id}:${idempotencyKey}`)
    if (existing) return { ...detail(workflows.executions.get(existing)), duplicate: true }
    const failed = workflows.runStatus !== 'success'
    const execution = {
      id: `ex-${workflows.executions.size + 1}`, workflow_id: id, workflow_name: workflow.name, agent_id: workflow.agent_id, trigger: 'manual', status: workflows.runStatus, cancel_requested: false, input: input ?? {},
      error_code: failed ? 'http_error' : null, error_message: failed ? `Step “${workflow.steps[0].id}” failed: The API answered HTTP 500.` : null,
      started_at: '2026-02-01T10:00:00Z', finished_at: '2026-02-01T10:00:01Z', duration_ms: 1000, duplicate: false, result: failed ? null : { steps: {}, ended_early: false },
      steps: workflow.steps.map((s, position) => ({ position, step_id: s.id, name: s.name, action: s.action, status: failed && position === 0 ? 'failed' : failed ? 'skipped' : 'success', attempts: 1, input: { config: s.config }, output: failed ? null : { summary: 'A short summary.' }, error_code: failed && position === 0 ? 'http_error' : null, error_message: failed && position === 0 ? 'The API answered HTTP 500.' : null, duration_ms: 12 })),
    }
    workflows.executions.set(execution.id, execution)
    if (idempotencyKey) workflows.keys.set(`${id}:${idempotencyKey}`, execution.id)
    return { ...detail(execution) }
  })
  vi.mocked(api.workflows.executions).mockReset().mockImplementation(async (id) => [...workflows.executions.values()].filter((e) => e.workflow_id === id).reverse().map(detail))
  vi.mocked(api.workflows.execution).mockReset().mockImplementation(async (id) => {
    const execution = workflows.executions.get(id)
    if (!execution) throw new ApiError({ status: 404, code: 'not_found', message: 'Execution not found' })
    return detail(execution)
  })
  vi.mocked(api.workflows.cancel).mockReset().mockImplementation(async (id) => {
    const execution = workflows.executions.get(id)
    execution.cancel_requested = true
    return detail(execution)
  })
}
