import { Eraser, Mic, Play, RotateCcw, Send, Square, StopCircle, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api } from '../../api/index.js'
import { useMicrophonePermission } from '../../hooks/useMicrophonePermission.js'
import { PLAYGROUND_STATES, playgroundStateKey, turnToEntry } from '../../voice/playgroundState.js'
import { useVoiceClient } from '../../voice/useVoiceClient.js'
import { createAgentSession, endAgentSession } from '../../voice/voiceSession.js'
import { MAX_TEXT_CHARS } from '../../voice/voiceProtocol.js'
import Alert from '../ui/Alert.jsx'
import Button from '../ui/Button.jsx'
import ConfirmDialog from '../ui/ConfirmDialog.jsx'
import Tooltip from '../ui/Tooltip.jsx'

const SEGMENT_LABELS = { receiving: 'receiving', ready: 'queued', playing: 'playing', played: 'played', skipped: 'skipped' }
const MIC_LABELS = {
  granted: { text: 'Mic allowed', tone: 'badge-success' },
  denied: { text: 'Mic blocked', tone: 'badge-error' },
  prompt: { text: 'Mic: will ask', tone: 'badge-info' },
  unknown: { text: 'Mic: checked on start', tone: '' },
}

function formatMs(value) {
  return value == null ? '-' : `${Math.round(value)} ms`
}

/**
 * Live voice test: session controls, state, transcript history and the text fallback, around the existing VoiceClient.
 * `url` must already have passed validateVoiceUrl. A session is opened explicitly (never on page load); the voice client
 * connects for each turn and closes afterwards.
 */
export default function LivePlayground({ url, voiceLanguage, agentName, languageText, agent = null, compact = false }) {
  const [session, setSession] = useState('closed') // closed | open | ended
  const [mode, setMode] = useState('speak')
  const [typed, setTyped] = useState('')
  const [lastText, setLastText] = useState('')
  const [history, setHistory] = useState([])
  const [confirmClear, setConfirmClear] = useState(false)
  const modeRef = useRef('speak')
  const lastTextRef = useRef('')
  const nextId = useRef(1)
  const logRef = useRef(null)

  // Every conversation is created through the Main Backend (POST /voice/sessions), which binds it to the agent when
  // one is selected and returns the WebSocket URL plus a short-lived session ticket. The browser never calls the
  // voice service's session API directly, and the signed-in token is only forwarded server-to-server.
  const [grounding, setGrounding] = useState(null) // what the voice service said about knowledge when it prepared the session
  const prepareSession = async (language) => {
    const info = await createAgentSession({ agent, voiceLanguage: language, client: api.voiceAgent })
    if (agent) setGrounding(info)
    return { sessionId: info.sessionId, sessionToken: info.sessionToken }
  }
  const reportCallEnd = (sessionId) => endAgentSession({ sessionId, client: api.voiceAgent }) // ending triggers the agent's call-ended workflows

  const { state, busy, speaking, start, stop, cancel, sendText, newConversation } = useVoiceClient(url, {
    prepareSession,
    endSession: reportCallEnd,
    onTurnComplete: (finished) => {
      const entry = turnToEntry(finished, { mode: modeRef.current, typedText: lastTextRef.current })
      if (entry) setHistory((current) => [...current, { id: nextId.current++, ...entry }])
    },
  })
  const micPermission = useMicrophonePermission()

  const key = playgroundStateKey({ session, phase: state.phase, mode, speaking, error: state.error })
  const info = PLAYGROUND_STATES[key]
  const mic = MIC_LABELS[micPermission]
  const recording = session === 'open' && mode === 'speak' && (state.phase === 'listening' || state.phase === 'connecting')
  const open = session === 'open'
  const segmentIndexes = Object.keys(state.segments).map(Number).sort((a, b) => a - b)
  const inProgress = busy && state.phase !== 'done'

  // Keep the newest message in view.
  useEffect(() => {
    const log = logRef.current
    if (log) log.scrollTop = log.scrollHeight
  }, [history, state.replyText, state.partial, state.finals])

  function startSession() {
    setGrounding(null)
    if (session === 'ended') setHistory([]) // a new session starts with a clean transcript
    newConversation()
    setSession('open')
  }

  function endSession() {
    newConversation() // stops any turn and sound, and forgets the server-side conversation
    setSession('ended')
  }

  function talk() {
    modeRef.current = 'speak'
    setMode('speak')
    start(voiceLanguage)
  }

  function submitText(text) {
    modeRef.current = 'text'
    setMode('text')
    lastTextRef.current = text
    setLastText(text)
    sendText(text, voiceLanguage)
  }

  function handleSend(event) {
    event.preventDefault()
    if (!typed.trim() || busy) return
    submitText(typed)
    setTyped('')
  }

  function retry() {
    if (mode === 'text' && lastText) submitText(lastText)
    else talk()
  }

  function clearTranscript() {
    setHistory([])
    setConfirmClear(false)
    newConversation()
    if (session === 'ended') setSession('closed')
  }

  const permissionDenied = key === 'permission-denied'
  const liveUser = mode === 'text' ? lastText : [...state.finals, state.partial].filter(Boolean).join(' ')

  return (
    <section className={`playground${compact ? ' is-compact' : ''}`} aria-label="Live voice playground">
      <header className="playground-head">
        <div className="playground-title">
          <strong>{agentName}</strong>
          <span className="muted">{languageText}</span>
        </div>
        <div className="playground-badges">
          <span className={`badge ${info.tone}`} role="status" aria-live="polite">
            <span className="dot" aria-hidden="true" />
            <span className="sr-only">Session state: </span>
            {info.label}
          </span>
          <span className={`badge ${mic.tone}`}>{mic.text}</span>
        </div>
      </header>

      <div className="playground-log" ref={logRef} role="log" aria-label="Conversation transcript" aria-live="polite">
        {history.length === 0 && !inProgress && <p className="muted playground-empty">{open ? 'Your conversation will appear here.' : info.detail}</p>}
        {history.map((entry) => (
          <div className="turn" key={entry.id}>
            {entry.user && (
              <div className="bubble bubble-user">
                <small>You</small>
                {entry.user}
              </div>
            )}
            {entry.agent && (
              <div className="bubble bubble-agent">
                <small>Agent</small>
                {entry.agent}
                {entry.audioComplete === false && <em className="bubble-note">Speech failed part-way; the text is complete.</em>}
              </div>
            )}
          </div>
        ))}
        {inProgress && (
          <div className="turn" aria-label="Current turn">
            {liveUser && (
              <div className="bubble bubble-user bubble-partial">
                <small>You</small>
                {liveUser}
              </div>
            )}
            {state.replyText && (
              <div className="bubble bubble-agent">
                <small>Agent</small>
                {state.replyText}
              </div>
            )}
          </div>
        )}
        {key === 'ended' && <p className="muted playground-empty">Conversation ended. The transcript above is kept until you clear it.</p>}
      </div>

      <div className="playground-footer">
        <p className="playground-detail" aria-live="polite">
          {info.detail}
        </p>

        {permissionDenied && (
          <Alert tone="error" title="Microphone access is blocked">
            Allow the microphone for this site in your browser’s address-bar settings, then press Talk again. You can still type a message.
          </Alert>
        )}
        {state.error && state.error.code !== 'permission_denied' && (
          <Alert
            tone="error"
            title={key === 'disconnected' ? 'Disconnected' : state.error.stage === 'client' ? 'Connection problem' : `Error in ${state.error.stage}`}
            meta={`${state.error.code}${state.error.requestId ? ` · Request ID: ${state.error.requestId}` : ''}`}
          >
            {state.error.message}
          </Alert>
        )}
        {state.warnings.map((warning, index) => (
          <Alert key={index} tone="warning" title={`Warning (${warning.stage})`} meta={warning.code}>
            {warning.message}
          </Alert>
        ))}

        {!open ? (
          <div className="playground-actions">
            <Button variant="primary" icon={Play} onClick={startSession}>
              {session === 'ended' ? 'Start new session' : 'Start session'}
            </Button>
            {history.length > 0 && (
              <Button variant="ghost" icon={Eraser} onClick={() => setConfirmClear(true)}>
                Clear transcript
              </Button>
            )}
          </div>
        ) : (
          <>
            <div className="playground-actions">
              {recording ? (
                <button type="button" className="mic-button is-recording" onClick={stop}>
                  <Square size={16} aria-hidden="true" /> Stop
                </button>
              ) : (
                <button type="button" className="mic-button" onClick={talk} disabled={busy}>
                  <Mic size={16} aria-hidden="true" /> Talk
                </button>
              )}
              {(state.error || state.phase === 'error') && (
                <Button icon={RotateCcw} onClick={retry}>
                  Retry
                </Button>
              )}
              <Button icon={X} onClick={cancel} disabled={!busy && !speaking}>
                Cancel turn
              </Button>
              <Tooltip text="Clear transcript" side="bottom">
                <Button variant="ghost" icon={Eraser} aria-label="Clear transcript" onClick={() => setConfirmClear(true)} disabled={history.length === 0 && !busy} />
              </Tooltip>
              <Button variant="ghost" icon={StopCircle} onClick={endSession}>
                End session
              </Button>
            </div>
            <form className="text-form" onSubmit={handleSend}>
              <div className="field">
                <label className="field-label" htmlFor={`typed-${compact ? 'c' : 'f'}`}>
                  Or type a message
                </label>
                <input
                  id={`typed-${compact ? 'c' : 'f'}`}
                  className="input"
                  value={typed}
                  maxLength={MAX_TEXT_CHARS}
                  onChange={(event) => setTyped(event.target.value)}
                  disabled={busy}
                  autoComplete="off"
                />
              </div>
              <Button type="submit" icon={Send} disabled={busy || !typed.trim()}>
                Send
              </Button>
            </form>
          </>
        )}

        {segmentIndexes.length > 0 && (
          <ul className="segments" aria-label="Spoken sentences">
            {segmentIndexes.map((index) => (
              <li key={index} className={`badge ${state.segments[index] === 'playing' ? 'badge-accent' : state.segments[index] === 'played' ? 'badge-success' : ''}`}>
                Sentence {index + 1}: {SEGMENT_LABELS[state.segments[index]]}
              </li>
            ))}
          </ul>
        )}
        {grounding && !grounding.knowledgeEnabled && (
          <Alert tone="warning" title="This agent’s knowledge is not being used">
            Answers will come from the prompt alone, so the agent may ask you for details that are in your documents. Cause: {grounding.knowledgeProblem}.
          </Alert>
        )}
        {grounding && !grounding.historyEnabled && (
          <Alert tone="warning" title="This conversation will not be saved">
            It will not appear on the Conversations page. Cause: {grounding.historyProblem ?? 'the voice service did not confirm that it can save it'}.
          </Alert>
        )}
        {state.knowledge && state.phase === 'done' && grounding?.knowledgeEnabled !== false && (
          <p className="field-hint" role="status">
            {state.knowledge.enabled === false
              ? 'Knowledge was not used for this answer.'
              : state.knowledge.passages > 0
                ? `Answered using ${state.knowledge.passages} passage${state.knowledge.passages === 1 ? '' : 's'} from the agent’s knowledge.`
                : state.knowledge.searched_sources > 0
                  ? 'The agent’s knowledge was searched but nothing relevant was found.'
                  : state.knowledge.attached_sources > 0
                    ? 'This agent has sources attached, but none are ready (still processing or failed), so the answer could not be checked against them.'
                    : 'This agent has no ready knowledge sources attached.'}
          </p>
        )}
        {state.knowledge && state.phase === 'done' && state.knowledge.sources?.length > 0 && (
          <div className="field-hint" aria-label="Sources used for this answer">
            Sources:
            <ul>
              {state.knowledge.sources.map((source) => (
                <li key={source.name}>
                  {source.name}
                  {source.sections?.length > 0 && ` · ${source.sections.join(', ')}`}
                </li>
              ))}
            </ul>
          </div>
        )}
        {state.tools && state.phase === 'done' && (state.tools.calls?.length > 0 || state.tools.ok === false) && (
          <p className="field-hint" role="status" aria-label="Tools used for this answer">
            {state.tools.calls?.length > 0
              ? `Tools used: ${state.tools.calls.map((call) => `${call.name} (${call.status === 'success' ? 'ran' : call.status === 'confirmation_required' ? 'waiting for your confirmation' : 'failed'})`).join(', ')}.`
              : 'The agent’s tools could not be used for this answer.'}
          </p>
        )}
        {state.metrics && !compact && (
          <dl className="metric-grid" aria-label="Timings for the last turn">
            <div>
              <dt>First text</dt>
              <dd>{formatMs(state.metrics.firstTextMs)}</dd>
            </div>
            <div>
              <dt>First audio</dt>
              <dd>{formatMs(state.metrics.firstAudioMs)}</dd>
            </div>
            <div>
              <dt>Transcript</dt>
              <dd>{formatMs(state.metrics.transcriptMs)}</dd>
            </div>
            <div>
              <dt>Total</dt>
              <dd>{formatMs(state.metrics.totalMs)}</dd>
            </div>
          </dl>
        )}
      </div>

      <ConfirmDialog open={confirmClear} title="Clear this conversation?" confirmLabel="Clear" onConfirm={clearTranscript} onCancel={() => setConfirmClear(false)}>
        The transcript is removed from this screen and the next turn starts a fresh conversation. Nothing is saved anywhere.
      </ConfirmDialog>
    </section>
  )
}
