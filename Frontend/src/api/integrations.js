// Account integrations: the user's own LLM / STT / TTS provider keys (per-user, encrypted server-side).
// Keys are sent once on connect and NEVER come back: the API only returns connection status and a label.
//
// Provider: { key, title, description, kind: 'llm'|'stt'|'tts', credentials: [{name,label,help}],
//             settings: [{name,label,help,required,default,pattern}], setup_help,
//             connection: { status: 'connected'|'invalid', account_label, validated_at, error_message } | null }
// catalog: { providers: [Provider], secrets_configured, runtime_configured }

export function integrationsApi(client) {
  const provider = (key) => `/integrations/${encodeURIComponent(key)}`
  return {
    catalog(options) {
      return client.get('/integrations', options)
    },
    connect(key, { credentials = {}, settings = {} } = {}, options) {
      return client.put(provider(key), { credentials, settings }, options)
    },
    revalidate(key, options) {
      return client.post(`${provider(key)}/validate`, undefined, options)
    },
    disconnect(key, options) {
      return client.delete(provider(key), options)
    },
  }
}
