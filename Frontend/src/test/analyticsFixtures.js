// Response shapes of the analytics endpoints, built from plain numbers so tests state exactly what the Backend "returned".

export const metric = (value) => ({ value, available: true, reason: null })
export const missing = (reason) => ({ value: null, available: false, reason })

const RANGE = { from: '2026-02-01T00:00:00+00:00', to: '2026-02-08T00:00:00+00:00', bucket: 'day', timezone: 'UTC' }

export function emptyOverview() {
  return {
    range: RANGE,
    kpis: {
      agents_total: metric(0), agents_active: metric(0), conversations: metric(0), messages: metric(0),
      avg_duration_seconds: missing('No finished conversation with a measured duration in this period.'),
      total_duration_seconds: missing('No finished conversation with a measured duration in this period.'),
      tests_executed: metric(0), test_pass_rate: missing('No tests have been run in this period.'),
      tool_executions: metric(0), tool_success_rate: missing('No completed tool executions in this period.'),
    },
    conversations: { count: metric(0), messages: metric(0), by_status: { in_progress: 0, completed: 0, failed: 0, cancelled: 0 }, avg_duration_seconds: missing('x'), with_duration: 0 },
    tests: { executed: metric(0), distribution: { passed: 0, failed: 0, error: 0 }, defined: 0, pass_rate: missing('No tests have been run in this period.') },
    tools: { executions: metric(0), distribution: { success: 0, error: 0, confirmation_required: 0 }, by_source: {}, success_rate: missing('x') },
    agents: [],
  }
}

export function sampleOverview() {
  const o = emptyOverview()
  o.kpis = {
    agents_total: metric(3), agents_active: metric(2), conversations: metric(12), messages: metric(84),
    avg_duration_seconds: metric(75), total_duration_seconds: metric(900),
    tests_executed: metric(8), test_pass_rate: metric(0.75), tool_executions: metric(5), tool_success_rate: metric(0.8),
  }
  o.conversations = { ...o.conversations, count: metric(12), messages: metric(84), with_duration: 10, by_status: { in_progress: 0, completed: 10, failed: 2, cancelled: 0 } }
  o.tests = { executed: metric(8), distribution: { passed: 6, failed: 1, error: 1 }, defined: 4, pass_rate: metric(0.75) }
  o.tools = { executions: metric(6), distribution: { success: 4, error: 1, confirmation_required: 1 }, by_source: { agent: 5, test: 1 }, success_rate: metric(0.8) }
  o.agents = [
    { agent_id: 'a1', name: 'Guru Ji', conversations: 9, messages: 70, test_runs: 6, test_passed: 5, tool_calls: 4 },
    { agent_id: 'a2', name: 'Sales', conversations: 3, messages: 14, test_runs: 2, test_passed: 1, tool_calls: 0 },
  ]
  return o
}

export function sampleActivity() {
  const days = ['2026-02-01', '2026-02-02', '2026-02-03', '2026-02-04']
  const conversations = [0, 5, 0, 7]
  return {
    range: RANGE,
    series: days.map((d, i) => ({
      t: `${d}T00:00:00+00:00`, conversations: conversations[i], messages: conversations[i] * 7, test_runs: i === 3 ? 8 : 0, test_passed: i === 3 ? 6 : 0,
      test_failed: i === 3 ? 1 : 0, test_error: i === 3 ? 1 : 0, tool_calls: 0, tool_success: 0, tool_error: 0,
    })),
  }
}

export function sampleTests() {
  return {
    range: RANGE, ...sampleOverview().tests,
    by_agent: [{ agent_id: 'a1', name: 'Guru Ji', runs: 6, passed: 5, pass_rate: 0.8333 }],
    recent_failures: [{ run_id: 'r9', status: 'failed', error_code: null, at: '2026-02-04T10:00:00+00:00', test: 'LeetCode only', agent: 'Guru Ji' }],
  }
}

export function sampleTools() {
  return {
    range: RANGE, ...sampleOverview().tools,
    by_tool: [{ tool: 'calculator', total: 4, success: 4, error: 0 }],
    recent_errors: [{ id: 'x1', tool: 'send_sms', error_code: 'timeout', at: '2026-02-04T09:00:00+00:00', source: 'agent', agent: 'Guru Ji' }],
  }
}

export function emptyActivity() {
  return { range: RANGE, series: sampleActivity().series.map((p) => ({ t: p.t, conversations: 0, messages: 0, test_runs: 0, test_passed: 0, test_failed: 0, test_error: 0, tool_calls: 0, tool_success: 0, tool_error: 0 })) }
}

export function emptyTests() {
  return { range: RANGE, ...emptyOverview().tests, by_agent: [], recent_failures: [] }
}

export function emptyTools() {
  return { range: RANGE, ...emptyOverview().tools, by_tool: [], recent_errors: [] }
}
