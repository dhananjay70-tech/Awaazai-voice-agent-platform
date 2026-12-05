import { formatMs, formatScore, STATUS_HELP, STATUS_LABELS, STATUS_TONES } from '../../utils/agentTests.js'
import Alert from '../ui/Alert.jsx'

export const StatusBadge = ({ status }) => (
  <span className={`badge ${STATUS_TONES[status] ?? ''}`} title={STATUS_HELP[status]}>
    {STATUS_LABELS[status] ?? status}
  </span>
)

const checkClass = (passed) => (passed === true ? 'check-pass' : passed === false ? 'check-fail' : 'check-skip')
const checkWord = (passed) => (passed === true ? 'Passed' : passed === false ? 'Failed' : 'Not evaluated')

/** One persisted run: outcome, each check (labelled by who decided it), expected vs actual, and what was tested. */
export default function RunResult({ run, test }) {
  const snap = run.snapshot ?? {}
  return (
    <div className="page-stack" style={{ gap: 'var(--space-4)' }} aria-label="Run result">
      <div className="agent-meta">
        <StatusBadge status={run.status} />
        <small>
          Score {formatScore(run.score)} · {formatMs(run.duration_ms)} · {new Date(run.created_at).toLocaleString()}
          {run.model ? ` · ${run.model}` : ''}
        </small>
      </div>

      {run.status === 'error' && (
        <Alert tone="error" title="The test could not be completed">
          {run.error_message ?? 'No further detail was recorded.'} This is an error, not a pass or a fail of the agent.
        </Alert>
      )}
      {run.status === 'running' && <Alert tone="info" title="Still running">This run has not finished yet.</Alert>}
      {run.status === 'failed' && run.failure_reasons.length > 0 && (
        <Alert tone="warning" title="Why it failed">
          {run.failure_reasons.join(' ')}
        </Alert>
      )}

      {(test?.expected_behavior || snap.test?.expected_behavior) && (
        <section aria-label="Expected behaviour">
          <h3 className="section-title">Expected behaviour</h3>
          <p className="conv-text" dir="auto">{test?.expected_behavior ?? snap.test.expected_behavior}</p>
        </section>
      )}

      {run.checks.length > 0 && (
        <section aria-label="Checks">
          <h3 className="section-title">Checks</h3>
          <ul className="check-list">
            {run.checks.map((check) => (
              <li key={check.id} className={checkClass(check.passed)}>
                <span>
                  <strong>{checkWord(check.passed)}</strong> · {check.label}
                  {check.source === 'llm_judge' && <span className="badge" style={{ marginLeft: 8 }}>AI judge</span>}
                </span>
                <small className="muted" dir="auto">{check.detail}</small>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section aria-label="Conversation">
        <h3 className="section-title">What the agent actually said</h3>
        {run.transcript.length === 0 ? (
          <p className="field-hint" role="status">The agent never replied, so there is no response to show.</p>
        ) : (
          <ol className="turn-list">
            {run.transcript.map((turn, index) => (
              <li key={index}>
                <div className="conv-msg conv-user"><span className="conv-meta">User</span><p className="conv-text" dir="auto">{turn.user}</p></div>
                <div className="conv-msg conv-assistant" style={{ marginTop: 'var(--space-2)' }}>
                  <span className="conv-meta">Agent</span>
                  <p className="conv-text" dir="auto">{turn.assistant}</p>
                  {(turn.knowledge?.sources?.length > 0 || turn.tools?.calls?.length > 0) && (
                    <small className="muted">
                      {turn.knowledge?.sources?.length > 0 && <>Sources: {turn.knowledge.sources.join(', ')}. </>}
                      {turn.tools?.calls?.length > 0 && <>Tools: {turn.tools.calls.map((c) => `${c.name} (${c.status})`).join(', ')}.</>}
                    </small>
                  )}
                </div>
              </li>
            ))}
          </ol>
        )}
      </section>

      {snap.agent && (
        <section aria-label="What was tested">
          <h3 className="section-title">What was tested</h3>
          <dl className="kb-facts">
            <div><dt>Agent</dt><dd>{snap.agent.name}</dd></div>
            <div><dt>Prompt fingerprint</dt><dd><code>{snap.agent.system_prompt_sha256?.slice(0, 12)}</code></dd></div>
            <div><dt>Knowledge attached</dt><dd>{snap.knowledge_sources?.length ? snap.knowledge_sources.join(', ') : 'None'}</dd></div>
            <div><dt>Tools enabled</dt><dd>{snap.enabled_tools?.length ? snap.enabled_tools.join(', ') : 'None'}</dd></div>
          </dl>
        </section>
      )}
    </div>
  )
}
