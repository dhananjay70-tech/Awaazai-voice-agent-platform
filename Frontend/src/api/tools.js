// Owner-scoped tools. The server owns secrets: they are sent when saving and never come back (only the NAMES of secret
// headers do). Other users' tools answer 404.
//
// Tool: { id, name, description, type: 'http'|'function'|'integration', enabled, requires_confirmation, config,
//         input_schema: [{ name, type, description, required, enum? }], secret_header_names: [name], agent_ids: [agentId],
//         created_at, updated_at }
// catalog: { http, functions: [spec], integrations: [{ provider, title, description, credentials, actions, needs_repo,
//            setup_help, connection: { status, account_label, validated_at, error_message } | null }],
//            secrets_configured, unsupported: [text] }
// A test/run result: { status: 'success'|'error'|'confirmation_required', content, message, error_code, duration_ms }
// 422 errors carry details: [{ field, message }] (see fieldErrorsFrom).

export function toolsApi(client) {
  const tool = (id) => `/tools/${encodeURIComponent(id)}`
  const agentTool = (agentId, toolId) => `/agents/${encodeURIComponent(agentId)}/tools/${encodeURIComponent(toolId)}`
  return {
    catalog(options) {
      return client.get('/tools/catalog', options)
    },
    list({ limit = 100, offset = 0 } = {}, options) {
      return client.get('/tools', { ...options, query: { limit, offset } })
    },
    get(id, options) {
      return client.get(tool(id), options)
    },
    create(payload, options) {
      return client.post('/tools', payload, options)
    },
    update(id, changes, options) {
      return client.patch(tool(id), changes, options)
    },
    remove(id, options) {
      return client.delete(tool(id), options)
    },
    enable(id, options) {
      return client.post(`${tool(id)}/enable`, undefined, options)
    },
    disable(id, options) {
      return client.post(`${tool(id)}/disable`, undefined, options)
    },
    validate(payload, options) {
      return client.post('/tools/validate', payload, options)
    },
    test(id, { arguments: args = {}, confirmed = false } = {}, options) {
      return client.post(`${tool(id)}/test`, { arguments: args, confirmed }, options)
    },
    executions(id, { limit = 10 } = {}, options) {
      return client.get(`${tool(id)}/executions`, { ...options, query: { limit } })
    },
    connect(provider, credentials, options) {
      return client.put(`/tools/integrations/${encodeURIComponent(provider)}`, { credentials }, options)
    },
    revalidate(provider, options) {
      return client.post(`/tools/integrations/${encodeURIComponent(provider)}/validate`, undefined, options)
    },
    disconnect(provider, options) {
      return client.delete(`/tools/integrations/${encodeURIComponent(provider)}`, options)
    },
    attach(agentId, toolId, options) {
      return client.put(agentTool(agentId, toolId), undefined, options)
    },
    detach(agentId, toolId, options) {
      return client.delete(agentTool(agentId, toolId), options)
    },
  }
}
