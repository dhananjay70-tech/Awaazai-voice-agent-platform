// Read-only analytics, aggregated by the Backend (UTC) from stored conversations, test runs and tool executions.
//
// Every metric is { value, available, reason }: when available is false there is no data behind it and `reason` says what is missing
// (never zero or an estimate). `range` is '24h' | '7d' | '30d' | '90d' | 'custom' (custom also needs dateFrom and dateTo as ISO instants).
// overview: { range: { from, to, bucket: 'hour'|'day', timezone: 'UTC' }, kpis: {...metrics}, conversations, tests, tools, agents: [{ agent_id, name, conversations, messages, test_runs, test_passed, tool_calls }] }
// activity: { range, series: [{ t, conversations, messages, test_runs, test_passed, test_failed, test_error, tool_calls, tool_success, tool_error }] }

function params({ range = '7d', dateFrom, dateTo, agentId } = {}) {
  return { range, date_from: range === 'custom' ? dateFrom : undefined, date_to: range === 'custom' ? dateTo : undefined, agent_id: agentId || undefined }
}

export function analyticsApi(client) {
  return {
    overview(filters, options) {
      return client.get('/analytics/overview', { ...options, query: params(filters) })
    },
    activity(filters, options) {
      return client.get('/analytics/activity', { ...options, query: params(filters) })
    },
    tests(filters, options) {
      return client.get('/analytics/tests', { ...options, query: params(filters) })
    },
    tools(filters, options) {
      return client.get('/analytics/tools', { ...options, query: params(filters) })
    },
    agent(agentId, filters, options) {
      return client.get(`/analytics/agents/${encodeURIComponent(agentId)}`, { ...options, query: params({ ...filters, agentId: undefined }) })
    },
  }
}
