import { Play } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { api } from '../../api/index.js'
import { isAbortError } from '../../api/client.js'
import { parseTestArguments, summary, typeLabel } from '../../utils/tools.js'
import Alert, { ErrorAlert } from '../ui/Alert.jsx'
import Button from '../ui/Button.jsx'
import Field from '../ui/Field.jsx'
import Modal from '../ui/Modal.jsx'
import { Skeleton } from '../ui/States.jsx'

const TONE = { success: 'badge-success', error: 'badge-danger', confirmation_required: 'badge-warning' }
const LABEL = { success: 'Success', error: 'Failed', confirmation_required: 'Needs confirmation' }

function TestPanel({ tool, onRan }) {
  const [values, setValues] = useState({})
  const [running, setRunning] = useState(false)
  const [result, setResult] = useState(null)
  const [problems, setProblems] = useState([])
  const [failure, setFailure] = useState(null)

  async function run(confirmed) {
    setFailure(null)
    const { args, problems: found } = parseTestArguments(tool.input_schema, values)
    setProblems(found)
    if (found.length > 0) return
    setRunning(true)
    try {
      setResult(await api.tools.test(tool.id, { arguments: args, confirmed }))
      onRan()
    } catch (error) {
      setResult(null)
      setFailure(error)
    } finally {
      setRunning(false)
    }
  }

  return (
    <section className="page-stack" style={{ gap: 'var(--space-3)' }} aria-label="Test this tool">
      <h3 className="section-title">Test this tool</h3>
      <p className="field-hint">
        {tool.type === 'http' ? 'This sends a real request to the API with the same protections and limits as an agent call.' : 'This runs the tool once with the values below.'}
        {tool.enabled ? '' : ' The tool is disabled, so agents cannot use it, but you can still test it.'}
      </p>
      {tool.input_schema.map((param) => (
        <Field key={param.name} label={`${param.name}${param.required ? ' *' : ''}`} value={values[param.name] ?? ''} onChange={(event) => setValues({ ...values, [param.name]: event.target.value })}
          placeholder={param.enum ? param.enum.join(' | ') : param.type} hint={param.description || undefined} autoComplete="off" />
      ))}
      {problems.length > 0 && (
        <p className="field-error" role="alert">
          {problems.join(' ')}
        </p>
      )}
      <div>
        <Button icon={Play} onClick={() => run(false)} loading={running}>
          Run test
        </Button>
      </div>
      {failure && <ErrorAlert error={failure} title="The test could not be run" />}
      {result && (
        <div className="page-stack" style={{ gap: 'var(--space-2)' }} aria-label="Test result">
          <div className="agent-meta">
            <span className={`badge ${TONE[result.status]}`}>{LABEL[result.status]}</span>
            <small>{result.duration_ms} ms</small>
          </div>
          {result.status === 'confirmation_required' && (
            <Alert tone="warning" title="This action changes something outside AwaazAI">
              It has not been run.
              <Button size="sm" variant="primary" onClick={() => run(true)} loading={running} style={{ marginLeft: 8 }}>
                Confirm and run
              </Button>
            </Alert>
          )}
          {result.status === 'error' && <p className="field-error">{result.message}</p>}
          {result.content && <pre className="kb-preview">{result.content}</pre>}
        </div>
      )}
    </section>
  )
}

function History({ tool, refreshKey }) {
  const [rows, setRows] = useState(null)
  const [error, setError] = useState(null)
  useEffect(() => {
    const controller = new AbortController()
    api.tools.executions(tool.id, { limit: 10 }, { signal: controller.signal }).then(setRows, (failure) => {
      if (!isAbortError(failure)) setError(failure)
    })
    return () => controller.abort()
  }, [tool.id, refreshKey])
  if (error) return <ErrorAlert error={error} title="We couldn’t load the history" />
  if (!rows) return <Skeleton height={60} />
  return (
    <section className="page-stack" style={{ gap: 'var(--space-2)' }} aria-label="Execution history">
      <h3 className="section-title">Recent runs</h3>
      {rows.length === 0 ? (
        <p className="muted">This tool has not been run yet.</p>
      ) : (
        <ul className="row-list">
          {rows.map((row) => (
            <li className="agent-row" key={row.id}>
              <div className="agent-row-main">
                <strong>
                  <span className={`badge ${TONE[row.status] ?? ''}`}>{LABEL[row.status] ?? row.status}</span> {row.source === 'agent' ? 'Agent call' : 'Test'} · {row.duration_ms} ms
                </strong>
                <small className="kb-break">
                  {new Date(row.created_at).toLocaleString()} · {Object.keys(row.arguments).length ? JSON.stringify(row.arguments) : 'no arguments'}
                  {row.result_preview ? ` → ${row.result_preview}` : ''}
                </small>
              </div>
            </li>
          ))}
        </ul>
      )}
      <p className="field-hint">Secrets and sensitive values are removed from this history.</p>
    </section>
  )
}

/** Everything about one tool: configuration (no secret values), assigned agents, a safe test and its recent runs. */
export default function ToolDetailDialog({ tool, agents, onClose }) {
  const [refreshKey, setRefreshKey] = useState(0)
  const bump = useCallback(() => setRefreshKey((value) => value + 1), [])
  const names = tool.agent_ids.map((id) => agents?.find((agent) => agent.id === id)?.name).filter(Boolean)
  return (
    <Modal title={tool.name} onClose={onClose} wide>
      <div className="page-stack" style={{ gap: 'var(--space-4)' }}>
        <dl className="kb-facts">
          <div><dt>Type</dt><dd>{typeLabel(tool.type)}</dd></div>
          <div><dt>Status</dt><dd><span className={`badge ${tool.enabled ? 'badge-success' : ''}`}>{tool.enabled ? 'Enabled' : 'Disabled'}</span></dd></div>
          <div><dt>Does</dt><dd className="kb-break">{summary(tool)}</dd></div>
          <div><dt>Asks before running</dt><dd>{tool.requires_confirmation ? 'Yes' : 'No'}</dd></div>
          <div><dt>Used by</dt><dd>{names.length ? names.join(', ') : tool.agent_ids.length ? `${tool.agent_ids.length} agents` : 'No agents'}</dd></div>
          {tool.type === 'http' && <div><dt>Limits</dt><dd>{tool.config.timeout_seconds}s · {tool.config.max_response_bytes} bytes</dd></div>}
          {tool.secret_header_names.length > 0 && <div><dt>Secret headers</dt><dd>{tool.secret_header_names.join(', ')} (values hidden)</dd></div>}
        </dl>
        <p>{tool.description}</p>
        {tool.input_schema.length > 0 && (
          <ul className="kb-chunks" aria-label="Input parameters">
            {tool.input_schema.map((param) => (
              <li key={param.name}>
                <small>
                  {param.name} · {param.type}
                  {param.required ? ' · required' : ''}
                </small>
                <p>{param.description || 'No description.'}</p>
              </li>
            ))}
          </ul>
        )}
        <TestPanel tool={tool} onRan={bump} />
        <History tool={tool} refreshKey={refreshKey} />
        <div className="dialog-actions">
          <Button onClick={onClose} autoFocus>
            Close
          </Button>
        </div>
      </div>
    </Modal>
  )
}
