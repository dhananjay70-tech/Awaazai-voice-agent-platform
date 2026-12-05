import { CalendarCheck, Copy, Eye, History, Pencil, Play, Plus, Power, Trash2, Zap } from 'lucide-react'
import { useState } from 'react'
import { api } from '../api/index.js'
import { ApiError } from '../api/client.js'
import AppointmentTemplateDialog from '../components/workflows/AppointmentTemplateDialog.jsx'
import { HistoryDialog, RunDialog, StatusBadge } from '../components/workflows/ExecutionViews.jsx'
import WorkflowEditor from '../components/workflows/WorkflowEditor.jsx'
import Alert from '../components/ui/Alert.jsx'
import Button from '../components/ui/Button.jsx'
import ConfirmDialog from '../components/ui/ConfirmDialog.jsx'
import Modal from '../components/ui/Modal.jsx'
import { EmptyState, ErrorState, Skeleton } from '../components/ui/States.jsx'
import { useToast } from '../components/ui/ToastContext.js'
import { useWorkflows } from '../hooks/useWorkflows.js'
import { ACTION_LABELS, describeTrigger, formatDuration } from '../utils/workflows.js'

const message = (error) => (error instanceof ApiError ? error.message : 'Something went wrong. Please try again.')

function ViewDialog({ workflow, agentName, onClose }) {
  return (
    <Modal title={workflow.name} onClose={onClose} wide>
      <div className="page-stack" style={{ gap: 'var(--space-3)' }}>
        <dl className="kb-facts">
          <div><dt>Agent</dt><dd>{agentName ?? 'Unknown'}</dd></div>
          <div><dt>Trigger</dt><dd>{describeTrigger(workflow)}</dd></div>
          <div><dt>Status</dt><dd><span className={`badge ${workflow.enabled ? 'badge-success' : ''}`}>{workflow.enabled ? 'Enabled' : 'Disabled'}</span></dd></div>
          <div><dt>If a step fails</dt><dd>{workflow.on_failure === 'stop' ? 'Stop' : 'Continue'}</dd></div>
          <div><dt>Asks before running</dt><dd>{workflow.needs_confirmation ? 'Yes: it changes data' : 'No'}</dd></div>
        </dl>
        {workflow.description && <p>{workflow.description}</p>}
        {workflow.inputs.length > 0 && <p className="field-hint">Inputs: {workflow.inputs.map((p) => `${p.name}${p.required ? '*' : ''} (${p.type})`).join(', ')}</p>}
        <ol className="kb-chunks" aria-label="Steps">
          {workflow.steps.map((step, index) => (
            <li key={step.id}>
              <small>
                {index + 1}. {step.name || step.id} · {ACTION_LABELS[step.action] ?? step.action}
                {step.retries ? ` · ${step.retries} retries` : ''}
              </small>
              <pre className="kb-preview">{JSON.stringify(step.config, null, 2)}</pre>
            </li>
          ))}
        </ol>
        <div className="dialog-actions">
          <Button onClick={onClose} autoFocus>
            Close
          </Button>
        </div>
      </div>
    </Modal>
  )
}

function WorkflowRow({ workflow, agentName, busy, handlers }) {
  const last = workflow.last_execution
  return (
    <li className="agent-row kb-row">
      <span className="state-icon kb-icon">
        <Zap size={18} aria-hidden="true" />
      </span>
      <div className="agent-row-main">
        <strong className="kb-name">{workflow.name}</strong>
        <small className="kb-break">{workflow.description || 'No description'}</small>
        <small className="kb-break">
          {agentName ?? 'Unknown agent'} · Trigger: {describeTrigger(workflow)} · {workflow.steps.length} step{workflow.steps.length === 1 ? '' : 's'} ·{' '}
          {last ? (
            <>
              Last run: <StatusBadge status={last.status} /> {new Date(last.started_at).toLocaleString()} ({formatDuration(last.duration_ms)})
            </>
          ) : (
            'Never run'
          )}
        </small>
      </div>
      <span className={`badge ${workflow.enabled ? 'badge-success' : ''}`} aria-label={`Status: ${workflow.enabled ? 'Enabled' : 'Disabled'}`}>
        {workflow.enabled ? 'Enabled' : 'Disabled'}
      </span>
      <div className="agent-row-actions">
        <Button size="sm" icon={Eye} onClick={() => handlers.view(workflow)} aria-label={`View ${workflow.name}`}>View</Button>
        <Button size="sm" icon={Pencil} onClick={() => handlers.edit(workflow)} aria-label={`Edit ${workflow.name}`}>Edit</Button>
        <Button size="sm" icon={Play} onClick={() => handlers.run(workflow)} aria-label={`Test ${workflow.name}`}>Test</Button>
        <Button size="sm" icon={History} onClick={() => handlers.history(workflow)} aria-label={`History of ${workflow.name}`}>History</Button>
        <Button size="sm" icon={Copy} loading={busy === 'duplicate'} onClick={() => handlers.duplicate(workflow)} aria-label={`Duplicate ${workflow.name}`}>Duplicate</Button>
        <Button size="sm" icon={Power} loading={busy === 'toggle'} onClick={() => handlers.toggle(workflow)} aria-label={`${workflow.enabled ? 'Disable' : 'Enable'} ${workflow.name}`}>{workflow.enabled ? 'Disable' : 'Enable'}</Button>
        <Button size="sm" variant="ghost" icon={Trash2} onClick={() => handlers.remove(workflow)} aria-label={`Delete ${workflow.name}`}>Delete</Button>
      </div>
    </li>
  )
}

export default function WorkflowsPage() {
  const toast = useToast()
  const { workflows, catalog, agents, tools, toolsCatalog, loading, error, reload, upsert, removeLocal } = useWorkflows()
  const [editor, setEditor] = useState(null) // { workflow?, initial? }
  const [template, setTemplate] = useState(false)
  const [viewing, setViewing] = useState(null)
  const [running, setRunning] = useState(null)
  const [history, setHistory] = useState(null)
  const [deleting, setDeleting] = useState(null)
  const [deleteBusy, setDeleteBusy] = useState(false)
  const [deleteError, setDeleteError] = useState(null)
  const [busy, setBusy] = useState({})
  const agentName = (id) => agents?.find((agent) => agent.id === id)?.name

  const act = async (workflow, kind, action, success) => {
    setBusy((current) => ({ ...current, [workflow.id]: kind }))
    try {
      const result = await action()
      upsert(result)
      toast.success(success(result))
    } catch (failure) {
      toast.error(message(failure))
    } finally {
      setBusy((current) => ({ ...current, [workflow.id]: null }))
    }
  }

  const handlers = {
    view: setViewing,
    edit: (workflow) => setEditor({ workflow }),
    run: setRunning,
    history: setHistory,
    duplicate: (workflow) => act(workflow, 'duplicate', () => api.workflows.duplicate(workflow.id), (copy) => `Created “${copy.name}” (disabled).`),
    toggle: (workflow) => act(workflow, 'toggle', () => (workflow.enabled ? api.workflows.disable(workflow.id) : api.workflows.enable(workflow.id)), (saved) => `“${saved.name}” ${saved.enabled ? 'enabled' : 'disabled'}.`),
    remove: (workflow) => {
      setDeleteError(null)
      setDeleting(workflow)
    },
  }

  async function confirmDelete() {
    setDeleteBusy(true)
    setDeleteError(null)
    try {
      await api.workflows.remove(deleting.id)
      removeLocal(deleting.id)
      toast.success(`“${deleting.name}” deleted. Its run history is kept.`)
      setDeleting(null)
    } catch (failure) {
      setDeleteError(message(failure))
    } finally {
      setDeleteBusy(false)
    }
  }

  const ready = Boolean(catalog && agents && tools)
  return (
    <div className="page-stack">
      <div className="page-intro">
        <div>
          <h2>Workflows</h2>
          <p>Automate what happens when a call starts or ends, or when an agent decides to act, using your tools and the AI model.</p>
        </div>
        <Button variant="primary" icon={Plus} disabled={!ready} onClick={() => setEditor({})}>
          Create workflow
        </Button>
      </div>

      {loading && <Skeleton height={120} />}
      {error && <ErrorState error={error} title="We couldn’t load your workflows" onRetry={reload} />}

      {ready && (
        <>
          {agents.length === 0 && <Alert tone="info" title="Create an agent first">A workflow belongs to an agent. Create one on the Agents page, then come back.</Alert>}
          <Alert tone="info" title="What is and isn’t supported">
            {catalog.unsupported.join(' ')}
          </Alert>
          <section className="card source-card" aria-label="Appointment booking template">
            <span className="state-icon">
              <CalendarCheck size={22} aria-hidden="true" />
            </span>
            <h3>Template: book an appointment</h3>
            <p>Checks availability with your scheduling service, asks the caller to confirm, books, and confirms only after the service does. Needs your own scheduling API as HTTP API tools.</p>
            <span className={`badge ${catalog.templates.appointment.available ? 'badge-success' : 'badge-warning'}`}>
              {catalog.templates.appointment.available ? 'Ready to configure' : 'Needs a scheduling tool'}
            </span>
            <Button size="sm" icon={Plus} disabled={agents.length === 0} onClick={() => setTemplate(true)}>
              Create from template
            </Button>
          </section>
        </>
      )}

      {workflows && (
        <section className="card page-stack" aria-labelledby="wf-list" style={{ gap: 'var(--space-4)' }}>
          <h3 className="section-title" id="wf-list">
            Your workflows
          </h3>
          {workflows.length === 0 ? (
            <EmptyState icon={Zap} title="No workflows yet">
              Create one above, or start from the appointment template. A new workflow stays disabled until you test it and enable it.
            </EmptyState>
          ) : (
            <ul className="row-list kb-list" aria-label="Your workflows">
              {workflows.map((workflow) => (
                <WorkflowRow key={workflow.id} workflow={workflow} agentName={agentName(workflow.agent_id)} busy={busy[workflow.id]} handlers={handlers} />
              ))}
            </ul>
          )}
        </section>
      )}

      {template && ready && (
        <AppointmentTemplateDialog
          catalog={catalog}
          agents={agents}
          tools={tools}
          onClose={() => setTemplate(false)}
          onContinue={(initial) => {
            setTemplate(false)
            setEditor({ initial })
          }}
        />
      )}
      {editor && ready && (
        <WorkflowEditor
          workflow={editor.workflow}
          initial={editor.initial}
          agents={agents}
          tools={tools}
          toolsCatalog={toolsCatalog}
          catalog={catalog}
          onClose={() => setEditor(null)}
          onSaved={(saved) => {
            upsert(saved)
            setEditor(null)
          }}
        />
      )}
      {viewing && <ViewDialog workflow={workflows?.find((item) => item.id === viewing.id) ?? viewing} agentName={agentName(viewing.agent_id)} onClose={() => setViewing(null)} />}
      {running && <RunDialog workflow={running} onClose={() => setRunning(null)} onRan={reload} />}
      {history && <HistoryDialog workflow={history} onClose={() => setHistory(null)} />}
      <ConfirmDialog open={Boolean(deleting)} title={`Delete “${deleting?.name ?? ''}”?`} confirmLabel="Delete workflow" busy={deleteBusy} error={deleteError} onConfirm={confirmDelete} onCancel={() => setDeleting(null)}>
        It will stop running. Its run history is kept without the link to the workflow. This can’t be undone.
      </ConfirmDialog>
    </div>
  )
}
