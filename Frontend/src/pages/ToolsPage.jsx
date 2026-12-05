import { Code2, Eye, Globe, Pencil, Plug, Plus, Power, Trash2, Wrench } from 'lucide-react'
import { useCallback, useState } from 'react'
import { api } from '../api/index.js'
import { ApiError } from '../api/client.js'
import IntegrationsPanel from '../components/tools/IntegrationsPanel.jsx'
import ToolDetailDialog from '../components/tools/ToolDetailDialog.jsx'
import ToolFormDialog from '../components/tools/ToolFormDialog.jsx'
import Alert from '../components/ui/Alert.jsx'
import Button from '../components/ui/Button.jsx'
import ConfirmDialog from '../components/ui/ConfirmDialog.jsx'
import { EmptyState, ErrorState, Skeleton } from '../components/ui/States.jsx'
import { useToast } from '../components/ui/ToastContext.js'
import { useResource } from '../hooks/useResource.js'
import { useTools } from '../hooks/useTools.js'
import { summary, typeLabel } from '../utils/tools.js'

const message = (error) => (error instanceof ApiError ? error.message : 'Something went wrong. Please try again.')

function TypeCards({ catalog, onCreate }) {
  const connected = catalog.integrations.filter((p) => p.connection?.status === 'connected')
  const cards = [
    { type: 'http', icon: Globe, text: 'Call an API from the conversation, for example to look up an order.', status: 'Available', tone: 'badge-success' },
    { type: 'function', icon: Code2, text: `Run an approved built-in function: ${catalog.functions.map((f) => f.title.toLowerCase()).join(', ')}. Your own code cannot be run.`, status: `${catalog.functions.length} functions available`, tone: 'badge-success' },
    { type: 'integration', icon: Plug, text: 'Use a connected business application.', status: connected.length ? `${connected.map((p) => p.title).join(', ')} connected` : 'Connect an app below first', tone: connected.length ? 'badge-success' : 'badge-warning' },
  ]
  return (
    <div className="source-grid">
      {cards.map(({ type, icon: Icon, text, status, tone }) => (
        <section className="card source-card" key={type} aria-label={typeLabel(type)}>
          <span className="state-icon">
            <Icon size={22} aria-hidden="true" />
          </span>
          <h3>{typeLabel(type)}</h3>
          <p>{text}</p>
          <span className={`badge ${tone}`}>{status}</span>
          <Button size="sm" icon={Plus} onClick={() => onCreate(type)}>
            Create
          </Button>
        </section>
      ))}
    </div>
  )
}

function ToolRow({ tool, agents, busy, onView, onEdit, onToggle, onDelete }) {
  const names = tool.agent_ids.map((id) => agents?.find((agent) => agent.id === id)?.name).filter(Boolean)
  const assigned = tool.agent_ids.length === 0 ? 'Not assigned to any agent' : names.length === tool.agent_ids.length ? `Used by ${names.join(', ')}` : `Used by ${tool.agent_ids.length} agent${tool.agent_ids.length === 1 ? '' : 's'}`
  return (
    <li className="agent-row kb-row">
      <span className="state-icon kb-icon">
        <Wrench size={18} aria-hidden="true" />
      </span>
      <div className="agent-row-main">
        <strong className="kb-name">{tool.name}</strong>
        <small className="kb-break">{tool.description}</small>
        <small className="kb-break">
          {typeLabel(tool.type)} · {summary(tool)} · {assigned}
        </small>
      </div>
      <span className={`badge ${tool.enabled ? 'badge-success' : ''}`} aria-label={`Status: ${tool.enabled ? 'Enabled' : 'Disabled'}`}>
        {tool.enabled ? 'Enabled' : 'Disabled'}
      </span>
      <div className="agent-row-actions">
        <Button size="sm" icon={Eye} onClick={() => onView(tool)} aria-label={`View ${tool.name}`}>
          View
        </Button>
        <Button size="sm" icon={Pencil} onClick={() => onEdit(tool)} aria-label={`Edit ${tool.name}`}>
          Edit
        </Button>
        <Button size="sm" icon={Power} loading={busy === 'toggle'} onClick={() => onToggle(tool)} aria-label={`${tool.enabled ? 'Disable' : 'Enable'} ${tool.name}`}>
          {tool.enabled ? 'Disable' : 'Enable'}
        </Button>
        <Button size="sm" variant="ghost" icon={Trash2} onClick={() => onDelete(tool)} aria-label={`Delete ${tool.name}`}>
          Delete
        </Button>
      </div>
    </li>
  )
}

export default function ToolsPage() {
  const toast = useToast()
  const { tools, catalog, loading, error, reload, upsert, removeLocal, setCatalog } = useTools()
  const fetchAgents = useCallback((signal) => api.agents.list({ limit: 100, offset: 0 }, { signal }), [])
  const { data: agents } = useResource(fetchAgents)
  const [editor, setEditor] = useState(null) // { tool?, type? }
  const [viewing, setViewing] = useState(null)
  const [deleting, setDeleting] = useState(null)
  const [deleteBusy, setDeleteBusy] = useState(false)
  const [deleteError, setDeleteError] = useState(null)
  const [busy, setBusy] = useState({})

  async function toggle(tool) {
    setBusy((current) => ({ ...current, [tool.id]: 'toggle' }))
    try {
      const saved = await (tool.enabled ? api.tools.disable(tool.id) : api.tools.enable(tool.id))
      upsert(saved)
      toast.success(`“${saved.name}” ${saved.enabled ? 'enabled' : 'disabled'}.`)
    } catch (failure) {
      toast.error(message(failure))
    } finally {
      setBusy((current) => ({ ...current, [tool.id]: null }))
    }
  }

  async function confirmDelete() {
    setDeleteBusy(true)
    setDeleteError(null)
    try {
      await api.tools.remove(deleting.id)
      removeLocal(deleting.id)
      toast.success(`“${deleting.name}” deleted.`)
      setDeleting(null)
    } catch (failure) {
      setDeleteError(message(failure))
    } finally {
      setDeleteBusy(false)
    }
  }

  return (
    <div className="page-stack">
      <div className="page-intro">
        <div>
          <h2>Tools</h2>
          <p>Actions an agent can take during a conversation, such as calling an API. Attach a tool to an agent in its Tools tab.</p>
        </div>
        <Button variant="primary" icon={Plus} disabled={!catalog} onClick={() => setEditor({})}>
          Add tool
        </Button>
      </div>

      {loading && <Skeleton height={120} />}
      {error && <ErrorState error={error} title="We couldn’t load your tools" onRetry={reload} />}

      {catalog && (
        <>
          {!catalog.secrets_configured && (
            <Alert tone="warning" title="Secrets cannot be stored yet">
              Secret headers and integration credentials are encrypted on the server, which needs TOOLS_ENCRYPTION_KEY in Backend/.env. Tools without secrets work now.
            </Alert>
          )}
          <Alert tone="info" title="What is and isn’t supported">
            {catalog.unsupported.join(' ')}
          </Alert>
          <TypeCards catalog={catalog} onCreate={(type) => setEditor({ type })} />
          <IntegrationsPanel catalog={catalog} onCatalogChange={setCatalog} />
        </>
      )}

      {tools && (
        <section className="card page-stack" aria-labelledby="tool-list" style={{ gap: 'var(--space-4)' }}>
          <h3 className="section-title" id="tool-list">
            Your tools
          </h3>
          {tools.length === 0 ? (
            <EmptyState icon={Wrench} title="No tools yet">
              Create a tool above. Agents can only use tools that are enabled and attached to them.
            </EmptyState>
          ) : (
            <ul className="row-list kb-list" aria-label="Your tools">
              {tools.map((tool) => (
                <ToolRow key={tool.id} tool={tool} agents={agents} busy={busy[tool.id]} onView={setViewing} onEdit={(item) => setEditor({ tool: item })} onToggle={toggle}
                  onDelete={(item) => { setDeleteError(null); setDeleting(item) }} />
              ))}
            </ul>
          )}
        </section>
      )}

      {editor && catalog && (
        <ToolFormDialog
          tool={editor.tool}
          initialType={editor.type}
          catalog={catalog}
          onClose={() => setEditor(null)}
          onSaved={(saved) => {
            upsert(saved)
            setEditor(null)
          }}
        />
      )}
      {viewing && <ToolDetailDialog tool={tools?.find((item) => item.id === viewing.id) ?? viewing} agents={agents} onClose={() => setViewing(null)} />}
      <ConfirmDialog open={Boolean(deleting)} title={`Delete “${deleting?.name ?? ''}”?`} confirmLabel="Delete tool" busy={deleteBusy} error={deleteError} onConfirm={confirmDelete} onCancel={() => setDeleting(null)}>
        Agents using it will stop being able to call it. Its run history is kept without the link to the tool. This can’t be undone.
      </ConfirmDialog>
    </div>
  )
}
