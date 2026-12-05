import { Ban, Play } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api/index.js'
import { ApiError, isAbortError } from '../../api/client.js'
import { parseTestArguments } from '../../utils/tools.js'
import { formatDuration, STATUS_LABELS, STATUS_TONES, TRIGGER_LABELS } from '../../utils/workflows.js'
import Alert, { ErrorAlert } from '../ui/Alert.jsx'
import Button from '../ui/Button.jsx'
import Field from '../ui/Field.jsx'
import Modal from '../ui/Modal.jsx'
import { Skeleton } from '../ui/States.jsx'

const POLL_MS = 1000
const MAX_POLLS = 120

export const StatusBadge = ({ status }) => <span className={`badge ${STATUS_TONES[status] ?? ''}`}>{STATUS_LABELS[status] ?? status}</span>

/** One run: its status, the first error, and every step with its (redacted, bounded) output. */
export function ExecutionView({ execution }) {
  return (
    <div className="page-stack" style={{ gap: 'var(--space-3)' }} aria-label="Execution details">
      <div className="agent-meta">
        <StatusBadge status={execution.status} />
        <small>
          {TRIGGER_LABELS[execution.trigger] ?? execution.trigger} · {formatDuration(execution.duration_ms)} · {new Date(execution.started_at).toLocaleString()}
        </small>
      </div>
      {execution.error_message && <p className="field-error">{execution.error_message}</p>}
      {execution.status === 'running' && <p className="muted">Running… {execution.cancel_requested ? 'Cancelling after the current step.' : ''}</p>}
      <ol className="kb-chunks" aria-label="Steps">
        {(execution.steps ?? []).map((step) => (
          <li key={step.position}>
            <small>
              {step.position + 1}. {step.name || step.step_id} · {step.action} · <StatusBadge status={step.status} /> {step.attempts > 1 ? `· ${step.attempts} attempts` : ''} · {formatDuration(step.duration_ms)}
            </small>
            {step.error_message && <p className="field-error">{step.error_message}</p>}
            {step.output && <pre className="kb-preview">{JSON.stringify(step.output, null, 2)}</pre>}
          </li>
        ))}
      </ol>
    </div>
  )
}

/** Polls one execution until it has finished (the run itself happens on the server, in the background). */
function useExecution(executionId) {
  const [execution, setExecution] = useState(null)
  const [error, setError] = useState(null)
  const reload = useRef(null)
  useEffect(() => {
    if (!executionId) return undefined
    const controller = new AbortController()
    let timer
    let polls = 0
    async function poll() {
      try {
        const next = await api.workflows.execution(executionId, { signal: controller.signal })
        setExecution(next)
        if (next.status === 'running' && polls++ < MAX_POLLS) timer = setTimeout(poll, POLL_MS)
      } catch (failure) {
        if (!isAbortError(failure)) setError(failure)
      }
    }
    reload.current = poll
    poll()
    return () => {
      controller.abort()
      clearTimeout(timer)
    }
  }, [executionId])
  return { execution, error, refresh: () => reload.current?.() }
}

const newKey = () => (globalThis.crypto?.randomUUID ? globalThis.crypto.randomUUID() : `run-${Date.now()}-${Math.random()}`)

/** Test-run a workflow: inputs, a transcript for call workflows, confirmation for changes, live status, cancel. */
export function RunDialog({ workflow, onClose, onRan }) {
  const [values, setValues] = useState({})
  const [transcript, setTranscript] = useState('')
  const [busy, setBusy] = useState(false)
  const [problems, setProblems] = useState([])
  const [failure, setFailure] = useState(null)
  const [needsConfirm, setNeedsConfirm] = useState(false)
  const [executionId, setExecutionId] = useState(null)
  const key = useRef(newKey()) // one key per opened dialog: a double click can never start two runs
  const usesTranscript = JSON.stringify(workflow.steps).includes('trigger.transcript')
  const { execution, error: pollError, refresh } = useExecution(executionId)

  const start = useCallback(
    async (confirmed) => {
      setFailure(null)
      setNeedsConfirm(false)
      const { args, problems: found } = parseTestArguments(workflow.inputs, values)
      setProblems(found)
      if (found.length > 0) return
      setBusy(true)
      try {
        const started = await api.workflows.run(workflow.id, { input: args, transcript: transcript.trim() || undefined, confirmed, idempotencyKey: key.current })
        setExecutionId(started.id)
        onRan?.()
      } catch (error) {
        if (error instanceof ApiError && error.code === 'confirmation_required') setNeedsConfirm(true)
        else setFailure(error)
      } finally {
        setBusy(false)
      }
    },
    [workflow, values, transcript, onRan],
  )

  async function cancel() {
    try {
      await api.workflows.cancel(executionId)
      refresh()
    } catch (error) {
      setFailure(error)
    }
  }

  const running = execution?.status === 'running'
  return (
    <Modal title={`Test ${workflow.name}`} onClose={onClose} wide>
      <div className="page-stack" style={{ gap: 'var(--space-3)' }}>
        <p className="field-hint">
          This runs the real steps now, with the same checks as a live run. {workflow.enabled ? '' : 'The workflow is disabled, so it will not react to its trigger, but you can test it.'}
        </p>
        {!executionId && (
          <>
            {workflow.inputs.map((param) => (
              <Field key={param.name} label={`${param.name}${param.required ? ' *' : ''}`} value={values[param.name] ?? ''} onChange={(event) => setValues({ ...values, [param.name]: event.target.value })} hint={param.description || param.type} autoComplete="off" />
            ))}
            {usesTranscript && <Field as="textarea" rows={4} label="Test conversation" value={transcript} onChange={(event) => setTranscript(event.target.value)} placeholder={'user: I would like to book an appointment\nassistant: Sure, which day?'} hint="Stands in for the conversation ({{trigger.transcript}}) of a real call." />}
            {problems.length > 0 && (
              <p className="field-error" role="alert">
                {problems.join(' ')}
              </p>
            )}
            {needsConfirm && (
              <Alert tone="warning" title="This workflow changes something outside AwaazAI">
                It has not run. Confirming lets its tools and requests make real changes.
                <Button size="sm" variant="primary" onClick={() => start(true)} loading={busy} style={{ marginLeft: 8 }}>
                  Confirm and run
                </Button>
              </Alert>
            )}
            {failure && <ErrorAlert error={failure} title="The test could not be started" />}
            <div>
              <Button icon={Play} variant="primary" onClick={() => start(false)} loading={busy}>
                Run test
              </Button>
            </div>
          </>
        )}
        {executionId && !execution && !pollError && <Skeleton height={60} />}
        {pollError && <ErrorAlert error={pollError} title="We couldn’t load the run" />}
        {execution && <ExecutionView execution={execution} />}
        {failure && executionId && <ErrorAlert error={failure} title="Something went wrong" />}
        <div className="dialog-actions">
          {running && !execution.cancel_requested && (
            <Button icon={Ban} onClick={cancel}>
              Cancel run
            </Button>
          )}
          <Button onClick={onClose} autoFocus>
            Close
          </Button>
        </div>
      </div>
    </Modal>
  )
}

/** The runs of one workflow, newest first; pick one to see every step. */
export function HistoryDialog({ workflow, onClose }) {
  const [rows, setRows] = useState(null)
  const [error, setError] = useState(null)
  const [selected, setSelected] = useState(null)
  const { execution, error: detailError } = useExecution(selected)
  useEffect(() => {
    const controller = new AbortController()
    api.workflows.executions(workflow.id, { limit: 25 }, { signal: controller.signal }).then(setRows, (failure) => {
      if (!isAbortError(failure)) setError(failure)
    })
    return () => controller.abort()
  }, [workflow.id])

  return (
    <Modal title={`Runs of ${workflow.name}`} onClose={onClose} wide>
      <div className="page-stack" style={{ gap: 'var(--space-3)' }}>
        {error && <ErrorAlert error={error} title="We couldn’t load the history" />}
        {!rows && !error && <Skeleton height={80} />}
        {rows && rows.length === 0 && <p className="muted">This workflow has not run yet.</p>}
        {rows && rows.length > 0 && (
          <ul className="row-list" aria-label="Runs">
            {rows.map((row) => (
              <li className="agent-row" key={row.id}>
                <div className="agent-row-main">
                  <strong>
                    <StatusBadge status={row.status} /> {TRIGGER_LABELS[row.trigger] ?? row.trigger}
                  </strong>
                  <small>
                    {new Date(row.started_at).toLocaleString()} · {formatDuration(row.duration_ms)}
                    {row.error_message ? ` · ${row.error_message}` : ''}
                  </small>
                </div>
                <Button size="sm" onClick={() => setSelected(row.id)} aria-label={`Show run from ${new Date(row.started_at).toLocaleString()}`}>
                  Details
                </Button>
              </li>
            ))}
          </ul>
        )}
        {detailError && <ErrorAlert error={detailError} title="We couldn’t load this run" />}
        {execution && <ExecutionView execution={execution} />}
        <p className="field-hint">Outputs are shortened, and secrets and the conversation text are never stored.</p>
        <div className="dialog-actions">
          <Button onClick={onClose} autoFocus>
            Close
          </Button>
        </div>
      </div>
    </Modal>
  )
}
