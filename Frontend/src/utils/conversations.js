// Display and export helpers for conversation history. Pure functions: nothing here invents data. A missing value is shown as such.

export const STATUS_LABELS = { in_progress: 'In progress', completed: 'Completed', failed: 'Failed', cancelled: 'Cancelled' }
export const STATUS_TONE = { in_progress: 'badge-accent', completed: 'badge-success', failed: 'badge-error', cancelled: 'badge-warning' }
export const OUTCOME_LABELS = { resolved: 'Resolved', unresolved: 'Unresolved', escalated: 'Escalated', abandoned: 'Abandoned' }

/** The first 8 characters of the id, which is what a person can read out or search for. */
export function shortRef(id) {
  return typeof id === 'string' ? id.slice(0, 8) : '—'
}

/** 75 -> "1m 15s", 3700 -> "1h 1m", 0 -> "0s", null -> "—" (a conversation still in progress has no duration yet). */
export function formatSeconds(seconds) {
  if (seconds == null || !Number.isFinite(seconds)) return '—'
  const total = Math.max(0, Math.round(seconds))
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = total % 60
  if (h) return `${h}h ${m}m`
  if (m) return `${m}m ${s}s`
  return `${s}s`
}

/** Plain-language reason for an error code stored on a conversation (codes are short machine words, never messages). */
export function describeError(code) {
  if (!code) return null
  const known = {
    interrupted: 'The voice service stopped reporting, so this conversation was closed as interrupted.',
    llm_timeout: 'The AI provider did not answer in time.',
    llm_provider_error: 'The AI provider failed to answer.',
    llm_bad_response: 'The AI provider returned an unusable answer.',
    internal_error: 'An unexpected error occurred on the voice service.',
  }
  return known[code] ?? `Error code: ${code}`
}

/** True when some of the conversation could not be saved (the voice service counted dropped writes). */
export function unsavedWrites(conversation) {
  const n = conversation?.metadata?.unsaved_writes
  return Number.isInteger(n) && n > 0 ? n : 0
}

const roleLabel = (role) => (role === 'user' ? 'User' : 'Assistant')

/** The transcript as plain text, in the order it was spoken. Only saved messages are included. */
export function transcriptText(conversation, messages) {
  const head = [
    `Conversation ${conversation.id}`,
    `Agent: ${conversation.agent_name ?? '-'}`,
    `Status: ${STATUS_LABELS[conversation.status] ?? conversation.status}`,
    `Started: ${conversation.started_at ?? '-'}`,
    `Ended: ${conversation.ended_at ?? '-'}`,
    '',
  ]
  const lines = [...messages].sort((a, b) => a.sequence_number - b.sequence_number).map((m) => `[${m.timestamp}] ${roleLabel(m.role)}: ${m.content}`)
  return `${head.join('\n')}${lines.join('\n')}\n`
}

/** The same export as JSON, matching the Backend's export endpoint. */
export function transcriptJson(conversation, messages) {
  const record = Object.fromEntries(Object.entries(conversation).filter(([key]) => !['messages', 'tool_calls', 'workflow_runs'].includes(key)))
  return JSON.stringify({ conversation: record, messages: [...messages].sort((a, b) => a.sequence_number - b.sequence_number) }, null, 2)
}

export function exportFilename(conversation, extension) {
  return `conversation-${shortRef(conversation.id)}.${extension}`
}

/** Turn a yyyy-mm-dd value from <input type="date"> into the start / end of that LOCAL day as an ISO instant. */
export function dayStart(value) {
  if (!value) return undefined
  const d = new Date(`${value}T00:00:00`)
  return Number.isNaN(d.getTime()) ? undefined : d.toISOString()
}

export function dayEnd(value) {
  if (!value) return undefined
  const d = new Date(`${value}T23:59:59.999`)
  return Number.isNaN(d.getTime()) ? undefined : d.toISOString()
}
