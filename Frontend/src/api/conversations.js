// Owner-scoped conversation history. Other users' conversations answer 404.
//
// Conversation: { id, session_id, agent_id|null, agent_name|null, status: 'in_progress'|'completed'|'failed'|'cancelled',
//                 started_at, ended_at|null, duration_seconds|null, message_count, outcome: 'resolved'|'unresolved'|'escalated'|'abandoned'|null,
//                 error_code|null, summary|null, has_recording, metadata, created_at, updated_at }
// List: { items: [Conversation], total, limit, offset }
// Detail adds: messages: [{ id, sequence_number, role: 'user'|'assistant', content, timestamp, message_type, metadata }],
//              tool_calls: [{ message_sequence, name, status }], workflow_runs: [{ id, workflow_name, trigger, status, started_at, duration_ms, error_code }]
// Stats: { total, by_status, by_outcome, total_messages, average_duration_seconds|null }

export const CONVERSATIONS_PAGE_SIZE = 20

export function conversationsApi(client) {
  const one = (id) => `/conversations/${encodeURIComponent(id)}`
  return {
    list({ q, agentId, status, outcome, dateFrom, dateTo, sort = 'recent', limit = CONVERSATIONS_PAGE_SIZE, offset = 0 } = {}, options) {
      return client.get('/conversations', {
        ...options,
        query: { q: q || undefined, agent_id: agentId || undefined, status: status || undefined, outcome: outcome || undefined, date_from: dateFrom || undefined, date_to: dateTo || undefined, sort, limit, offset },
      })
    },
    stats(options) {
      return client.get('/conversations/stats', options)
    },
    get(id, options) {
      return client.get(one(id), options)
    },
    remove(id, options) {
      return client.delete(one(id), options)
    },
  }
}
