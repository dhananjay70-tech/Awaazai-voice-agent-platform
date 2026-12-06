// GET /voice-agent/status -> { configured: bool, status: 'ok'|'not_configured'|'unavailable'|'timeout', detail|null }
// Always HTTP 200 when authenticated; the body carries the result.

export function voiceAgentApi(client) {
  return {
    status(options) {
      return client.get('/voice-agent/status', options)
    },
    // -> { status: 'ok'|..., providers: [{ provider, model, priority, configured, state, cooldown_remaining_seconds, last_failure }] }
    // Provider names and health only; the backend never forwards keys.
    llmStatus(options) {
      return client.get('/voice-agent/llm-status', options)
    },
    // -> { status: 'ok'|'not_configured'|'unavailable'|'timeout', configured, provider, model, voices: [{ id, name, provider, languages, ... }], note }
    // Always HTTP 200 when authenticated; the body carries the result. `voices` is empty unless status is 'ok'.
    voices(options) {
      return client.get('/voice-agent/voices', options)
    },
    // POST /voice-agent/voices/preview -> audio Blob (the backend proxies the voice service's TTS stream).
    // voiceId is a catalogue id; 'default' asks for the provider's own default voice. `text` is optional.
    previewVoice({ voiceId, language = 'english', text } = {}, options) {
      const body = { voice_id: voiceId, language }
      if (text) body.text = text
      return client.request('/voice-agent/voices/preview', { ...options, method: 'POST', body, responseType: 'blob' })
    },
    // POST /voice/sessions -> { session_id, ws_url, ws_token, ws_token_expires_at, knowledge_enabled, ... }
    // The Main Backend creates the session on the voice service server-to-server (the browser never calls it
    // directly) and returns the WebSocket URL plus the short-lived ticket the config message must carry.
    createSession(body, options) {
      return client.request('/voice/sessions', { ...options, method: 'POST', body })
    },
    // POST /voice/sessions/end -> { ended: bool }. Best effort: the backend answers 202 even if the voice service is down.
    endSession(sessionId, options) {
      return client.request('/voice/sessions/end', { ...options, method: 'POST', body: { session_id: sessionId } })
    },
  }
}
