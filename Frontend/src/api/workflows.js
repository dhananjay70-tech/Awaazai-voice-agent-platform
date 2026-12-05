// Owner-scoped workflows. Other users' workflows, agents and runs answer 404.
//
// Workflow: { id, name, description, agent_id, trigger_type: 'manual'|'call_started'|'call_ended'|'agent_action',
//             inputs: [{ name, type, description, required }], steps: [Step], on_failure: 'stop'|'continue', enabled,
//             needs_confirmation, last_execution: { id, status, trigger, started_at, duration_ms } | null, created_at, updated_at }
// Step: { id, name, action: 'tool'|'function'|'http_request'|'summarize'|'extract'|'condition', config, on_failure: null|'stop'|'continue', retries }
// Execution: { id, workflow_id|null, workflow_name, trigger, status: 'running'|'success'|'partial'|'failed'|'timed_out'|'cancelled',
//              cancel_requested, input, error_code, error_message, started_at, finished_at, duration_ms, duplicate }
// ExecutionDetail adds `result` and `steps: [{ position, step_id, name, action, status, attempts, input, output, error_code, error_message, duration_ms }]`.
// 422 errors carry details: [{ field, message }] (see fieldErrorsFrom). Running a workflow that changes data without
// `confirmed: true` answers 409 { code: 'confirmation_required' }.

export function workflowsApi(client) {
  const wf = (id) => `/workflows/${encodeURIComponent(id)}`
  return {
    catalog(options) {
      return client.get('/workflows/catalog', options)
    },
    list({ limit = 100, offset = 0, agentId } = {}, options) {
      return client.get('/workflows', { ...options, query: { limit, offset, agent_id: agentId } })
    },
    get(id, options) {
      return client.get(wf(id), options)
    },
    create(payload, options) {
      return client.post('/workflows', payload, options)
    },
    update(id, changes, options) {
      return client.patch(wf(id), changes, options)
    },
    remove(id, options) {
      return client.delete(wf(id), options)
    },
    enable(id, options) {
      return client.post(`${wf(id)}/enable`, undefined, options)
    },
    disable(id, options) {
      return client.post(`${wf(id)}/disable`, undefined, options)
    },
    duplicate(id, options) {
      return client.post(`${wf(id)}/duplicate`, undefined, options)
    },
    validate(payload, options) {
      return client.post('/workflows/validate', payload, options)
    },
    run(id, { input = {}, transcript, confirmed = false, idempotencyKey } = {}, options) {
      const body = { input, confirmed }
      if (transcript) body.transcript = transcript
      if (idempotencyKey) body.idempotency_key = idempotencyKey
      return client.post(`${wf(id)}/run`, body, options)
    },
    executions(id, { limit = 25 } = {}, options) {
      return client.get(`${wf(id)}/executions`, { ...options, query: { limit } })
    },
    execution(executionId, options) {
      return client.get(`/workflows/executions/${encodeURIComponent(executionId)}`, options)
    },
    cancel(executionId, options) {
      return client.post(`/workflows/executions/${encodeURIComponent(executionId)}/cancel`, undefined, options)
    },
  }
}
