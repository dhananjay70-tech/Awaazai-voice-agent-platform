// Summarises GET /voice-agent/llm-status for people. Pure functions (no React), so the wording is unit tested.
// The data holds provider names, models, states and failure categories only: never keys or provider messages.

const REASONS = {
  rate_limit: 'rate limit or quota reached',
  auth: 'credentials rejected, check its API key',
  timeout: 'timed out',
  unavailable: 'temporarily unavailable',
  model_unavailable: 'model not available',
  bad_response: 'sent an empty reply',
}

const NAMES = { gemini: 'Gemini', groq: 'Groq', openrouter: 'OpenRouter', cloudflare: 'Cloudflare' }
export const providerLabel = (id) => NAMES[id] ?? id

/** { text, tone, detail } for a { data, error, loading } resource. */
export function describeLlmProviders({ data, error, loading }) {
  if (loading) return { text: 'Checking…', tone: '', detail: null }
  if (error) return { text: 'Status unknown', tone: 'badge-warning', detail: error.message }
  if (data?.status === 'not_configured') return { text: 'Not checked', tone: 'badge-warning', detail: 'The backend has no VoiceAgent address configured.' }
  if (data?.status && data.status !== 'ok') return { text: 'Not checked', tone: 'badge-warning', detail: 'The voice service could not be reached.' }

  const configured = (data?.providers ?? []).filter((item) => item.configured)
  if (configured.length === 0) return { text: 'None configured', tone: 'badge-error', detail: 'Add GEMINI_API_KEY (or another provider key) to VoiceAgent/.env.' }
  const available = configured.filter((item) => item.state === 'available')
  const cooling = configured.filter((item) => item.state === 'cooling_down')
  const order = configured.map((item) => providerLabel(item.provider)).join(' → ')
  const coolingText = cooling
    .map((item) => `${providerLabel(item.provider)}: ${REASONS[item.last_failure] ?? 'recently failed'}${item.cooldown_remaining_seconds ? ` (retry in ${item.cooldown_remaining_seconds}s)` : ''}`)
    .join(' · ')

  if (available.length === 0) return { text: 'All unavailable', tone: 'badge-error', detail: coolingText || order }
  const tone = available.length === configured.length ? 'badge-success' : 'badge-warning'
  return { text: `${available.length} of ${configured.length} available`, tone, detail: coolingText || `Order: ${order}` }
}
