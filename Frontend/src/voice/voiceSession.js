// Binds a voice conversation to a saved agent BEFORE the first turn: VoiceAgent's POST /voice/session receives the
// agent's id and prompt, plus the signed-in user's token so that, during the conversation, VoiceAgent can look up the
// knowledge attached to that agent in the Backend (which re-checks that the user owns the agent). The token is only
// ever sent to the voice service, whose address has already passed validateVoiceUrl (this machine only).

/** http(s) origin of the voice service for a ws(s):// URL, e.g. ws://127.0.0.1:8001/voice/stream -> http://127.0.0.1:8001 */
export function voiceHttpOrigin(wsUrl) {
  const url = new URL(wsUrl)
  url.protocol = url.protocol === 'wss:' ? 'https:' : 'http:'
  return url.origin
}

/** Resolves to { sessionId, knowledgeEnabled, knowledgeProblem, historyEnabled, historyProblem }: whether answers are grounded in the agent's knowledge and whether the conversation is saved. */
export async function createAgentSession({ wsUrl, agent, voiceLanguage, token, fetchImpl }) {
  const doFetch = fetchImpl ?? globalThis.fetch.bind(globalThis)
  const headers = { 'Content-Type': 'application/json', Accept: 'application/json' }
  if (token) headers.Authorization = `Bearer ${token}`
  let response
  try {
    response = await doFetch(`${voiceHttpOrigin(wsUrl)}/voice/session`, {
      method: 'POST',
      headers,
      // `voice` is the agent's saved voice_config.voice_id (a catalogue id, or null for the provider default); the
      // voice service validates it against its own allowed-voice list and falls back honestly on an unknown id.
      body: JSON.stringify({
        agent_id: agent.id,
        system_prompt: agent.system_prompt,
        language: voiceLanguage,
        voice: agent.voice_config?.voice_id || null,
      }),
    })
  } catch {
    let host = 'the voice service'
    try {
      host = new URL(wsUrl).host // identifies WHICH service failed; a hostname is not a secret
    } catch {
      // keep the generic wording
    }
    throw new Error(`Could not reach the voice service (${host}) to prepare this agent. Check that VoiceAgent is running and that VITE_VOICE_AGENT_WS_URL points at it.`)
  }
  let body = null
  try {
    body = await response.json()
  } catch {
    // an unreadable body is handled by the status check below
  }
  if (!response.ok || typeof body?.session_id !== 'string') {
    const detail = body?.error?.message
    throw new Error(`The voice service could not prepare this agent${detail ? `: ${detail}` : '.'}`)
  }
  return {
    sessionId: body.session_id,
    knowledgeEnabled: body.knowledge_enabled !== false,
    knowledgeProblem: body.knowledge_problem ?? null,
    // Will this conversation be saved to Conversations? Only an explicit `true` from the service counts.
    historyEnabled: body.history_enabled === true,
    historyProblem: body.history_problem ?? null,
  }
}

/** Tell the voice service this conversation is over so it runs the agent's "call ended" workflows (in the background). The
 * service already holds the session's token; nothing secret is sent. `keepalive` lets it finish while the page is closing.
 * Failures are ignored: they only mean those workflows do not run. */
export async function endAgentSession({ wsUrl, sessionId, fetchImpl }) {
  const doFetch = fetchImpl ?? globalThis.fetch.bind(globalThis)
  try {
    await doFetch(`${voiceHttpOrigin(wsUrl)}/voice/session/end`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ session_id: sessionId }),
      keepalive: true,
    })
  } catch {
    // best effort
  }
}
