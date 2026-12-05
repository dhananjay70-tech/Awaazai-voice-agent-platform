import { useEffect, useState } from 'react'
import { api } from '../../api/index.js'
import { isAbortError } from '../../api/client.js'
import { formatMs, formatScore } from '../../utils/agentTests.js'
import { ErrorAlert } from '../ui/Alert.jsx'
import Button from '../ui/Button.jsx'
import Modal from '../ui/Modal.jsx'
import { Skeleton } from '../ui/States.jsx'
import RunResult, { StatusBadge } from './RunResult.jsx'

const lines = (list) => (list?.length ? list.join(' · ') : 'None')

/** A test's current configuration and the history of its runs; `initialRunId` opens that run straight away. */
export default function TestDetailDialog({ test, agentName, initialRunId, onClose }) {
  const [state, setState] = useState({ runs: null, error: null, loading: true })
  const [selected, setSelected] = useState(initialRunId ?? null)
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    api.agentTests.runs(test.id, { limit: 50 }, { signal: controller.signal }).then(
      (page) => {
        setState({ runs: page.items, error: null, loading: false })
        setSelected((current) => current ?? page.items[0]?.id ?? null)
      },
      (error) => {
        if (!isAbortError(error)) setState({ runs: null, error, loading: false })
      },
    )
    return () => controller.abort()
  }, [test.id, attempt])

  const run = state.runs?.find((r) => r.id === selected)
  return (
    <Modal title={test.name} onClose={onClose} wide>
      <div className="page-stack" style={{ gap: 'var(--space-4)' }}>
        <dl className="kb-facts" aria-label="Test configuration">
          <div><dt>Agent</dt><dd>{agentName ?? 'Unknown'}</dd></div>
          <div><dt>Status</dt><dd><StatusBadge status={test.status} /></dd></div>
          <div><dt>Enabled</dt><dd>{test.enabled ? 'Yes' : 'No'}</dd></div>
          <div><dt>Looks for phrases in</dt><dd>{test.criteria.scope === 'any' ? 'Any reply' : 'The final reply'}{test.criteria.case_sensitive ? ' (case-sensitive)' : ''}</dd></div>
          <div><dt>AI judge</dt><dd>{test.criteria.use_judge ? 'On (extra opinion)' : 'Off'}</dd></div>
        </dl>
        {test.description && <p>{test.description}</p>}
        <section aria-label="Scenario">
          <h3 className="section-title">Scenario</h3>
          <ol className="turn-list">{test.turns.map((turn, i) => <li key={i} className="conv-msg conv-user"><p className="conv-text" dir="auto">{turn}</p></li>)}</ol>
        </section>
        <dl className="meta-list" aria-label="Expectations">
          <div><dt>Expected behaviour</dt><dd dir="auto">{test.expected_behavior || 'Not written'}</dd></div>
          <div><dt>Required</dt><dd dir="auto">{lines(test.required_phrases)}</dd></div>
          <div><dt>Forbidden</dt><dd dir="auto">{lines(test.forbidden_phrases)}</dd></div>
          <div><dt>Knowledge sources</dt><dd>{lines(test.expected_sources)}</dd></div>
          <div><dt>Tools to use</dt><dd>{lines(test.expected_tools.must_use)}</dd></div>
          <div><dt>Tools to avoid</dt><dd>{lines(test.expected_tools.must_not_use)}</dd></div>
        </dl>

        <section aria-label="Run history">
          <h3 className="section-title">Run history</h3>
          {state.loading && <Skeleton height={80} />}
          {state.error && (
            <>
              <ErrorAlert error={state.error} title="We couldn’t load the history" />
              <Button onClick={() => { setState({ runs: null, error: null, loading: true }); setAttempt((n) => n + 1) }}>Try again</Button>
            </>
          )}
          {state.runs?.length === 0 && <p className="field-hint" role="status">This test has not been run yet, so there are no results.</p>}
          {state.runs?.length > 0 && (
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr><th scope="col">When</th><th scope="col">Result</th><th scope="col">Score</th><th scope="col">Duration</th><th scope="col"><span className="sr-only">Open</span></th></tr>
                </thead>
                <tbody>
                  {state.runs.map((r) => (
                    <tr key={r.id} aria-selected={r.id === selected}>
                      <td>{new Date(r.created_at).toLocaleString()}</td>
                      <td><StatusBadge status={r.status} /></td>
                      <td>{formatScore(r.score)}</td>
                      <td>{formatMs(r.duration_ms)}</td>
                      <td><Button size="sm" onClick={() => setSelected(r.id)} aria-label={`View run from ${new Date(r.created_at).toLocaleString()}`}>View</Button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        {run && <RunResult run={run} test={test} />}
        <div className="dialog-actions"><Button onClick={onClose} autoFocus>Close</Button></div>
      </div>
    </Modal>
  )
}
