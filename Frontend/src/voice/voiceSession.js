// Browser voice sessions go through the Main Backend, never directly to the voice service: POST /voice/sessions
// (authenticated, workspace-checked) makes the backend create the session server-to-server and returns the
// WebSocket URL plus a short-lived ticket. The ticket travels in the WS config message as `session_token`; the
// voice service refuses sessions created this way without it. The user's bearer token is attached by the API
// client and is only forwarded server-to-server — it is never sent to the voice service from the browser.

/**
 * Create a voice session via the backend. `agent` may be null (a general, unbound session).
 * `client` is the voiceAgent API group (api.voiceAgent). Resolves to
 * { sessionId, sessionToken, wsUrl, knowledgeEnabled, knowledgeProblem, historyEnabled, historyProblem }.
 */
export async function createAgentSession({ agent = null, voiceLanguage, client }) {
  const body = { language: voiceLanguage }
  if (agent?.id) body.agent_id = agent.id
  let data
  try {
    data = await client.createSession(body)
  } catch (error) {
    throw new Error(error?.message || 'Could not reach the backend to prepare this voice session.', { cause: error })
  }
  if (typeof data?.session_id !== 'string' || typeof data?.ws_token !== 'string' || typeof data?.ws_url !== 'string') {
    throw new Error('The backend returned an incomplete voice session. Try again.')
  }
  return {
    sessionId: data.session_id,
    sessionToken: data.ws_token,
    wsUrl: data.ws_url,
    knowledgeEnabled: data.knowledge_enabled !== false,
    knowledgeProblem: data.knowledge_problem ?? null,
    // Will this conversation be saved to Conversations? Only an explicit `true` counts.
    historyEnabled: data.history_enabled === true,
    historyProblem: data.history_problem ?? null,
  }
}

/** Tell the backend this conversation is over so VoiceAgent runs the agent's "call ended" workflows. Failures are
 * ignored: they only mean those workflows do not run, and sessions expire on their own TTL anyway. */
export async function endAgentSession({ sessionId, client }) {
  try {
    await client.endSession(sessionId)
  } catch {
    // best effort
  }
}
