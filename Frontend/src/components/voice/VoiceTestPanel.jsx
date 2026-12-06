import { useVoiceServiceStatus, describeVoiceStatus } from './voiceStatus.js'
import { DEFAULT_VOICE_URL, isLoopbackVoiceUrl, validateVoiceUrl } from '../../voice/voiceProtocol.js'
import Alert from '../ui/Alert.jsx'
import LivePlayground from './LivePlayground.jsx'

/**
 * Everything around a voice test: the local-only warnings, the backend's view of the voice service, and the live
 * playground. `voiceLanguage` is a VoiceAgent mode ('english' | 'hindi' | 'hinglish') or null when none applies.
 * `compact` is the narrow right-hand studio panel: same facts, shorter wording.
 *
 * The WebSocket address comes from the backend (GET /voice-agent/status -> ws_url, derived from VOICE_AGENT_BASE_URL)
 * so the frontend needs no voice-service env var; VITE_VOICE_AGENT_WS_URL remains an explicit override (e.g. a tunnel).
 */
export default function VoiceTestPanel({ agentName, languageText, voiceLanguage, unsupportedMessage, agentNote, agent = null, compact = false }) {
  const serviceStatus = useVoiceServiceStatus()
  const envUrl = import.meta.env.VITE_VOICE_AGENT_WS_URL
  // Wait for the backend's ws_url before rendering: the URL must not change under an open session (it would
  // recreate the voice client). An env override or a settled status check (even a failed one) resolves it.
  const urlResolved = Boolean(envUrl) || serviceStatus.data !== null || (!serviceStatus.loading && Boolean(serviceStatus.error))
  const voiceUrl = envUrl || serviceStatus.data?.ws_url || DEFAULT_VOICE_URL
  const urlCheck = validateVoiceUrl(voiceUrl)
  const status = describeVoiceStatus(serviceStatus)
  const canTest = urlCheck.ok && Boolean(voiceLanguage)
  const isLocal = urlCheck.ok && isLoopbackVoiceUrl(urlCheck.url)
  const whereItRuns = isLocal
    ? 'the voice service on your own machine, which has no authentication and is not allowed outside localhost'
    : 'the deployed voice service'

  return (
    <div className="page-stack" style={compact ? { gap: 'var(--space-3)' } : undefined}>
      {agent && compact && (
        <Alert tone="info" title="Test with the saved agent">
          Each conversation is created through the backend and connects to {whereItRuns} with a short-lived ticket. Answers use the saved prompt, attached knowledge and the agent’s enabled, attached tools.
        </Alert>
      )}
      {agent && !compact && (
        <Alert tone="info" title="Test with the saved agent">
          Sessions are created through the backend, then the browser connects to {whereItRuns}{isLocal ? ', which has no authentication and is not allowed outside localhost' : ''} presenting a short-lived ticket. Each conversation starts from the agent’s saved prompt and
          searches its attached knowledge for every question and can use its enabled, attached tools.
        </Alert>
      )}
      {!agent && compact && (
        <Alert tone="warning" title="Test: saved settings not applied">
          The voice service ignores this agent’s saved prompt and voice settings{isLocal ? ' and only runs on your own machine' : ''}.
        </Alert>
      )}
      {!agent && !compact && (
        <Alert tone="warning" title="Test: saved agent settings are not applied">
          Sessions are created through the backend, then the browser connects to {whereItRuns}{isLocal ? ', which has no authentication and is not allowed outside localhost' : ''} presenting a short-lived ticket. It does not use an agent’s saved instructions or voice settings yet,
          so replies show how voice conversations work, not how a specific agent would answer.
        </Alert>
      )}
      {agentNote}
      {!urlCheck.ok && (
        <Alert tone="error" title="Voice connection disabled">
          {urlCheck.reason}
        </Alert>
      )}
      {urlCheck.ok && !voiceLanguage && (
        <Alert tone="error" title="This language isn’t supported by the voice service">
          {unsupportedMessage}
        </Alert>
      )}
      {canTest && !status.ok && !serviceStatus.loading && (
        <Alert tone="warning" title="The backend can’t reach the voice service" meta={compact ? undefined : 'You can still try: connecting reports a clear error if it isn’t running.'}>
          {status.detail ?? (isLocal ? 'Start the VoiceAgent service on port 8001.' : 'Check that the VoiceAgent service is deployed and reachable, and that the backend’s VOICE_AGENT_BASE_URL points at it.')}
        </Alert>
      )}
      {canTest && urlResolved && (
        <LivePlayground key={`${agent?.id ?? 'general'}:${voiceLanguage}`} url={urlCheck.url} agent={agent} voiceLanguage={voiceLanguage} agentName={agentName} languageText={languageText} compact={compact} />
      )}
    </div>
  )
}
