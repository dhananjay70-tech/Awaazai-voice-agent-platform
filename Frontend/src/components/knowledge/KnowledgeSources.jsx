import { Eye, FileText, Globe, Library, Link2, Link2Off, RotateCw, Trash2, Upload } from 'lucide-react'
import { useId, useRef, useState } from 'react'
import { api } from '../../api/index.js'
import { ApiError } from '../../api/client.js'
import { ACCEPT_ATTRIBUTE, formatBytes, isAttached, isStuck, MAX_UPLOAD_BYTES, statusInfo, validateUpload, validateWebsiteUrl } from '../../utils/knowledge.js'
import Alert from '../ui/Alert.jsx'
import Button from '../ui/Button.jsx'
import { Switch } from '../ui/Field.jsx'
import ConfirmDialog from '../ui/ConfirmDialog.jsx'
import { EmptyState, ErrorState, Skeleton } from '../ui/States.jsx'
import { useToast } from '../ui/ToastContext.js'
import KnowledgeSearch from './KnowledgeSearch.jsx'
import SourceViewDialog from './SourceViewDialog.jsx'

const SETUP_CODE = 'embedding_not_configured'
const FIELD_CODES = new Set(['url_not_allowed', 'validation_error', 'knowledge_source_exists', 'website_fetch_failed'])
const isSetupError = (error) => error instanceof ApiError && error.code === SETUP_CODE

const message = (error) => (error instanceof ApiError ? error.message : 'Something went wrong. Please try again.')

function usedBy(source, agents, currentAgentId) {
  const ids = (source.agent_ids ?? []).filter((id) => id !== currentAgentId)
  const names = ids.map((id) => agents?.find((item) => item.id === id)?.name).filter(Boolean)
  const label = names.length === ids.length && names.length > 0 ? names.join(', ') : `${ids.length} agent${ids.length === 1 ? '' : 's'}`
  return ids.length === 0 ? null : label
}

function SourceRow({ source, agent, agents, busy, onView, onReprocess, onDelete, onToggle }) {
  const info = statusInfo(source.status)
  const Icon = source.kind === 'website' ? Globe : FileText
  const attached = isAttached(source, agent?.id)
  const details = [
    source.kind === 'website' ? source.url : source.content_type?.replace('application/', '').replace('text/', '').toUpperCase(),
    source.size_bytes != null && source.kind === 'file' ? formatBytes(source.size_bytes) : null,
    source.status === 'ready' ? `${source.chunk_count} section${source.chunk_count === 1 ? '' : 's'}` : null,
    !agent ? `Used by ${usedBy(source, agents) ?? 'no agents'}` : usedBy(source, agents, agent.id) && `Also used by ${usedBy(source, agents, agent.id)}`,
  ].filter(Boolean)
  return (
    <li className="agent-row kb-row">
      <span className="state-icon kb-icon">
        <Icon size={18} aria-hidden="true" />
      </span>
      <div className="agent-row-main">
        <strong className="kb-name">{source.name}</strong>
        <small className="kb-break">{details.join(' · ')}</small>
        {source.status === 'failed' && source.error_message && <small className="field-error">{source.error_message}</small>}
      </div>
      <span className={`badge ${info.tone}`} aria-label={`Status: ${info.label}`}>
        {info.working && <span className="spinner kb-spinner" aria-hidden="true" />}
        {info.label}
      </span>
      <div className="agent-row-actions">
        {agent && (
          <Button size="sm" variant={attached ? 'outline' : 'primary'} icon={attached ? Link2Off : Link2} loading={busy === 'toggle'} onClick={() => onToggle(source)}>
            {attached ? 'Detach' : 'Attach'}
          </Button>
        )}
        <Button size="sm" icon={Eye} onClick={() => onView(source)} aria-label={`View ${source.name}`}>
          View
        </Button>
        <Button size="sm" icon={RotateCw} loading={busy === 'reprocess'} disabled={info.working && !isStuck(source)} onClick={() => onReprocess(source)} aria-label={`Reprocess ${source.name}`}>
          Reprocess
        </Button>
        <Button size="sm" variant="ghost" icon={Trash2} onClick={() => onDelete(source)} aria-label={`Delete ${source.name}`}>
          Delete
        </Button>
      </div>
    </li>
  )
}

/**
 * Upload, add, inspect, search, attach and delete knowledge. `kb` is the useKnowledgeSources() result (shared with the
 * page that renders this). With `agent`, new sources are attached to that agent right away and each source gets an
 * Attach / Detach button; without it this manages the whole library.
 */
export default function KnowledgeSources({ kb, agent, agents }) {
  const toast = useToast()
  const fileInput = useRef(null)
  const urlId = useId()
  const [uploading, setUploading] = useState(false)
  const [uploadError, setUploadError] = useState(null)
  const [url, setUrl] = useState('')
  const [urlError, setUrlError] = useState(null) // { text, field } field: true only when the address itself is the problem
  const [setupProblem, setSetupProblem] = useState(false)
  const [addingUrl, setAddingUrl] = useState(false)
  const [rowBusy, setRowBusy] = useState({})
  const [viewing, setViewing] = useState(null)
  const [deleting, setDeleting] = useState(null)
  const [deleteBusy, setDeleteBusy] = useState(false)
  const [deleteError, setDeleteError] = useState(null)
  const [strict, setStrict] = useState(agent?.knowledge_strict !== false) // grounding is strict unless explicitly turned off
  const [strictBusy, setStrictBusy] = useState(false)
  const { sources, loading, error, reload, upsert, removeLocal, setup } = kb
  const notConfigured = setupProblem || setup?.embeddings_configured === false

  async function onFileChosen(event) {
    const file = event.target.files?.[0]
    event.target.value = '' // so choosing the same file again still fires
    if (!file) return
    const problem = validateUpload(file)
    if (problem) {
      setUploadError(problem)
      return
    }
    setUploadError(null)
    setUploading(true)
    try {
      const source = await api.knowledge.upload(file, { agentId: agent?.id })
      upsert(source)
      toast.success(`“${source.name}” uploaded. Indexing has started.`)
    } catch (failure) {
      if (isSetupError(failure)) setSetupProblem(true)
      else setUploadError(message(failure))
    } finally {
      setUploading(false)
    }
  }

  async function addWebsite(event) {
    event.preventDefault()
    const problem = validateWebsiteUrl(url)
    if (problem) {
      setUrlError({ text: problem, field: true })
      return
    }
    setUrlError(null)
    setAddingUrl(true)
    try {
      const source = await api.knowledge.addWebsite({ url: url.trim(), agentId: agent?.id })
      upsert(source)
      setUrl('')
      toast.success('Website added. Fetching and indexing has started.')
    } catch (failure) {
      if (isSetupError(failure)) setSetupProblem(true)
      else setUrlError({ text: message(failure), field: failure instanceof ApiError && FIELD_CODES.has(failure.code) })
    } finally {
      setAddingUrl(false)
    }
  }

  async function run(source, action, task, successText) {
    setRowBusy((current) => ({ ...current, [source.id]: action }))
    try {
      const updated = await task()
      if (updated) upsert(updated)
      if (successText) toast.success(successText)
    } catch (failure) {
      toast.error(message(failure))
    } finally {
      setRowBusy((current) => ({ ...current, [source.id]: null }))
    }
  }

  async function changeStrict(next) {
    setStrictBusy(true)
    try {
      await api.agents.update(agent.id, { knowledge_strict: next })
      setStrict(next)
      toast.success(next ? `${agent.name} now answers only from its attached knowledge.` : `${agent.name} may now use general knowledge too.`)
    } catch (failure) {
      toast.error(message(failure))
    } finally {
      setStrictBusy(false)
    }
  }

  const reprocess = (source) => run(source, 'reprocess', () => api.knowledge.reprocess(source.id), `Indexing “${source.name}” again.`)
  const toggle = (source) => {
    const attached = isAttached(source, agent.id)
    return run(
      source,
      'toggle',
      async () => {
        if (attached) {
          await api.knowledge.detach(agent.id, source.id)
          return { ...source, agent_ids: source.agent_ids.filter((id) => id !== agent.id) }
        }
        return api.knowledge.attach(agent.id, source.id)
      },
      attached ? `“${source.name}” is no longer used by ${agent.name}.` : `${agent.name} can now use “${source.name}”.`,
    )
  }

  async function confirmDelete() {
    setDeleteBusy(true)
    setDeleteError(null)
    try {
      await api.knowledge.remove(deleting.id)
      removeLocal(deleting.id)
      toast.success(`“${deleting.name}” deleted.`)
      setDeleting(null)
    } catch (failure) {
      setDeleteError(message(failure))
    } finally {
      setDeleteBusy(false)
    }
  }

  const attached = agent ? (sources ?? []).filter((item) => isAttached(item, agent.id)) : []
  const others = agent ? (sources ?? []).filter((item) => !isAttached(item, agent.id)) : (sources ?? [])
  const renderRows = (items, label) => (
    <ul className="row-list kb-list" aria-label={label}>
      {items.map((source) => (
        <SourceRow
          key={source.id}
          source={source}
          agent={agent}
          agents={agents}
          busy={rowBusy[source.id]}
          onView={setViewing}
          onReprocess={reprocess}
          onDelete={(item) => {
            setDeleteError(null)
            setDeleting(item)
          }}
          onToggle={toggle}
        />
      ))}
    </ul>
  )

  return (
    <div className="page-stack">
      {notConfigured && (
        <Alert tone="warning" title="Knowledge base setup needed">
          Embeddings are not configured, so nothing can be indexed yet. Add GEMINI_API_KEY=your-key to Backend/.env (the same Gemini key VoiceAgent uses), then restart the backend and reload this page.
        </Alert>
      )}
      <div className="source-grid">
        <section className="card source-card" aria-labelledby="src-docs">
          <span className="state-icon">
            <FileText size={22} aria-hidden="true" />
          </span>
          <h3 id="src-docs">Documents</h3>
          <p>PDF, TXT and CSV files such as FAQs, policies and price lists. Up to {formatBytes(MAX_UPLOAD_BYTES)} each.</p>
          <input ref={fileInput} type="file" accept={ACCEPT_ATTRIBUTE} onChange={onFileChosen} hidden aria-label="Choose a document to upload" data-testid="kb-file-input" />
          <Button variant="primary" icon={Upload} loading={uploading} disabled={notConfigured} onClick={() => fileInput.current?.click()}>
            {uploading ? 'Uploading…' : 'Upload document'}
          </Button>
          {uploadError && (
            <p className="field-error" role="alert">
              {uploadError}
            </p>
          )}
        </section>
        <section className="card source-card" aria-labelledby="src-web">
          <span className="state-icon">
            <Globe size={22} aria-hidden="true" />
          </span>
          <h3 id="src-web">Websites</h3>
          <p>A public web page. Its text is fetched and indexed; private and internal addresses are blocked.</p>
          <form className="kb-inline-form" onSubmit={addWebsite} noValidate>
            <label className="sr-only" htmlFor={urlId}>
              Website address
            </label>
            <input id={urlId} className="input" type="url" inputMode="url" placeholder="https://example.com/faq" value={url} onChange={(event) => setUrl(event.target.value)} aria-invalid={urlError?.field ? 'true' : undefined} disabled={notConfigured} />
            <Button type="submit" variant="primary" icon={Globe} loading={addingUrl} disabled={notConfigured}>
              Add website
            </Button>
          </form>
          {urlError && (
            <p className="field-error" role="alert">
              {urlError.text}
            </p>
          )}
        </section>
      </div>

      <section className="card page-stack" aria-labelledby="src-list" style={{ gap: 'var(--space-4)' }}>
        <h3 className="section-title" id="src-list">
          {agent ? `Knowledge for ${agent.name}` : 'Sources'}
        </h3>
        {loading && <Skeleton height={72} />}
        {error && <ErrorState error={error} title="We couldn’t load your knowledge sources" onRetry={reload} />}
        {sources && sources.length === 0 && (
          <EmptyState icon={Library} title="No knowledge sources yet">
            Upload a document or add a website above. Each source shows its status here while it is indexed.
          </EmptyState>
        )}
        {agent && (
          <div className="page-stack" style={{ gap: 'var(--space-1)' }}>
            <Switch label="Use only attached knowledge" checked={strict} disabled={strictBusy} onChange={changeStrict} />
            <p className="field-hint">
              {strict
                ? 'On: answers come only from the sources attached to this agent. If the answer is not in them, the agent says it cannot verify it.'
                : 'Off: when the attached sources do not answer a question, the agent may use general knowledge and says that it is not from your documents.'}
            </p>
          </div>
        )}
        {agent && sources?.length > 0 && (
          <>
            {attached.length === 0 ? <p className="muted">{agent.name} has no knowledge attached yet. Attach a source below, or upload a new one.</p> : renderRows(attached, `Sources used by ${agent.name}`)}
            {others.length > 0 && (
              <>
                <h4 className="kb-subtitle">Other sources you can attach</h4>
                {renderRows(others, 'Other sources')}
              </>
            )}
          </>
        )}
        {!agent && sources?.length > 0 && renderRows(sources, 'Knowledge sources')}
      </section>

      <KnowledgeSearch agent={agent} disabled={!sources || sources.length === 0} />

      <SourceViewDialog source={viewing} onClose={() => setViewing(null)} />
      <ConfirmDialog open={Boolean(deleting)} title={`Delete “${deleting?.name ?? ''}”?`} confirmLabel="Delete source" busy={deleteBusy} error={deleteError} onConfirm={confirmDelete} onCancel={() => setDeleting(null)}>
        This removes the source and all its indexed text. Agents using it will stop seeing it. This can’t be undone.
      </ConfirmDialog>
    </div>
  )
}
