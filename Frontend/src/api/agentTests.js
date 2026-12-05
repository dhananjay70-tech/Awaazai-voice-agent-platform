// Automated agent tests. Owner-scoped; another user's test, agent or run answers 404.
//
// Test: { id, agent_id, agent_name, name, description, turns: [string], expected_behavior, required_phrases, forbidden_phrases,
//         expected_sources, expected_tools: { must_use, must_not_use }, criteria: { case_sensitive, scope: 'final'|'any', use_judge },
//         enabled, status: 'draft'|'passed'|'failed'|'error', last_run_id, last_run_at, last_score, run_count, created_at, updated_at }
// List: { items: [Test], total, limit, offset }
// Run: { id, test_id, test_name, agent_id, agent_name, status: 'running'|'passed'|'failed'|'error', score|null, transcript: [{ user, assistant, knowledge, tools }],
//        actual_response, checks: [{ id, type, label, source: 'deterministic'|'llm_judge', passed: true|false|null, detail }], failure_reasons,
//        error_code, error_message, snapshot, model, duration_ms, created_at, completed_at }
// Running a test calls the real agent pipeline and can take a while (one AI reply per scripted message).
// 422 errors carry details: [{ field, message }] (see fieldErrorsFrom). 429: hourly limit of runs reached. 409 test_running: already running.

export const TESTS_PAGE_SIZE = 20

export function agentTestsApi(client) {
  const one = (id) => `/tests/${encodeURIComponent(id)}`
  return {
    list({ q, agentId, status, dateFrom, dateTo, limit = TESTS_PAGE_SIZE, offset = 0 } = {}, options) {
      return client.get('/tests', {
        ...options,
        query: { q: q || undefined, agent_id: agentId || undefined, status: status || undefined, date_from: dateFrom || undefined, date_to: dateTo || undefined, limit, offset },
      })
    },
    get(id, options) {
      return client.get(one(id), options)
    },
    create(payload, options) {
      return client.post('/tests', payload, options)
    },
    update(id, changes, options) {
      return client.patch(one(id), changes, options)
    },
    remove(id, options) {
      return client.delete(one(id), options)
    },
    run(id, options) {
      return client.post(`${one(id)}/run`, undefined, options)
    },
    runBatch({ testIds, agentId } = {}, options) {
      return client.post('/tests/run-batch', { test_ids: testIds, agent_id: agentId }, options)
    },
    runs(id, { limit = 20, offset = 0 } = {}, options) {
      return client.get(`${one(id)}/runs`, { ...options, query: { limit, offset } })
    },
    getRun(runId, options) {
      return client.get(`/tests/runs/${encodeURIComponent(runId)}`, options)
    },
  }
}
