import { Copy, Download, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api } from '../../api/index.js'
import { ApiError, isAbortError } from '../../api/client.js'
import { formatDateTime } from '../../utils/format.js'
import {
  describeError, exportFilename, formatSeconds, OUTCOME_LABELS, shortRef, STATUS_LABELS, STATUS_TONE, transcriptJson, transcriptText, unsavedWrites,
} from '../../utils/conversations.js'
import Alert, { ErrorAlert } from '../ui/Alert.jsx'
import Button from '../ui/Button.jsx'
import ConfirmDialog from '../ui/ConfirmDialog.jsx'
import Modal from '../ui/Modal.jsx'
import { Skeleton } from '../ui/States.jsx'
import { useToast } from '../ui/ToastContext.js'

function download(filename, type, content) {
  const url = URL.createObjectURL(new Blob([content], { type: `${type};charset=utf-8` }))
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.append(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

const time = (value) => (value ? new Date(value).toLocaleTimeString('en', { hour: '2-digit', minute: '2-digit', second: '2-digit' }) : '—')

/** One conversation: facts, summary, errors, tool calls, workflow runs and the transcript in the order it was spoken. */
export default function ConversationDetail({ id, onClose, onDeleted }) {
  const toast = useToast()
  const [state, setState] = useState({ data: null, error: null, loading: true })
  const [attempt, setAttempt] = useState(0)
  const [confirming, setConfirming] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const [deleteError, setDeleteError] = useState(null)

  useEffect(() => {
    const controller = new AbortController()
    api.conversations.get(id, { signal: controller.signal }).then(
      (data) => setState({ data, error: null, loading: false }),
      (error) => {
        if (!isAbortError(error)) setState({ data: null, error, loading: false })
      },
    )
    return () => controller.abort()
  }, [id, attempt])

  // A conversation that is still going keeps filling in: refresh it quietly.
  const live = state.data?.status === 'in_progress'
  useEffect(() => {
    if (!live) return undefined
    const timer = setInterval(() => setAttempt((n) => n + 1), 8000)
    return () => clearInterval(timer)
  }, [live])

  const c = state.data
  const messages = c?.messages ?? []

  async function copy() {
    try {
      await navigator.clipboard.writeText(transcriptText(c, messages))
      toast.success('Transcript copied.')
    } catch {
      toast.error('Could not copy. Your browser blocked clipboard access; use Download instead.')
    }
  }

  async function remove() {
    setDeleting(true)
    setDeleteError(null)
    try {
      await api.conversations.remove(id)
      toast.success('Conversation deleted.')
      onDeleted()
    } catch (failure) {
      setDeleteError(failure instanceof ApiError ? failure.message : 'Could not delete. Please try again.')
    } finally {
      setDeleting(false)
    }
  }

  return (
    <Modal title={c ? `Conversation ${shortRef(c.id)}` : 'Conversation'} onClose={onClose} wide>
      <div className="page-stack" style={{ gap: 'var(--space-4)' }}>
        {state.loading && !c && <Skeleton height={160} />}
        {state.error && !c && (
          <>
            <ErrorAlert error={state.error} title="We couldn’t load this conversation" />
            <div className="dialog-actions">
              <Button onClick={() => { setState({ data: null, error: null, loading: true }); setAttempt((n) => n + 1) }}>Try again</Button>
              <Button onClick={onClose}>Close</Button>
            </div>
          </>
        )}
        {c && (
          <>
            <dl className="kb-facts">
              <div><dt>Agent</dt><dd>{c.agent_name ?? 'No agent'}</dd></div>
              <div><dt>Status</dt><dd><span className={`badge ${STATUS_TONE[c.status] ?? ''}`}>{STATUS_LABELS[c.status] ?? c.status}</span></dd></div>
              <div><dt>Started</dt><dd>{formatDateTime(c.started_at)}</dd></div>
              <div><dt>Ended</dt><dd>{c.ended_at ? formatDateTime(c.ended_at) : '—'}</dd></div>
              <div><dt>Duration</dt><dd>{formatSeconds(c.duration_seconds)}</dd></div>
              <div><dt>Messages</dt><dd>{c.message_count}</dd></div>
              <div><dt>Outcome</dt><dd>{c.outcome ? OUTCOME_LABELS[c.outcome] : 'Not determined'}</dd></div>
              <div><dt>Recording</dt><dd>{c.has_recording ? 'Available' : 'None'}</dd></div>
            </dl>

            {live && <Alert tone="info" title="This conversation is still in progress">The transcript updates as the call continues.</Alert>}
            {c.error_code && <Alert tone="error" title="This conversation ended with an error">{describeError(c.error_code)}</Alert>}
            {unsavedWrites(c) > 0 && (
              <Alert tone="warning" title="Part of this conversation could not be saved">
                {unsavedWrites(c)} update{unsavedWrites(c) === 1 ? '' : 's'} could not be written, so the transcript below may be missing messages.
              </Alert>
            )}
            {c.summary && (
              <section aria-label="Summary">
                <h3 className="section-title">Summary</h3>
                <p className="conv-text" dir="auto">{c.summary}</p>
                <p className="field-hint">Generated by the AI from the saved transcript; it may contain mistakes.</p>
              </section>
            )}

            {c.tool_calls.length > 0 && (
              <section aria-label="Tool calls">
                <h3 className="section-title">Tool calls</h3>
                <ul className="row-list">
                  {c.tool_calls.map((call, index) => (
                    <li key={`${call.message_sequence}-${index}`} className="conv-line">
                      <code>{call.name}</code>
                      <span className={`badge ${call.status === 'success' ? 'badge-success' : call.status === 'confirmation_required' ? 'badge-warning' : 'badge-error'}`}>
                        {call.status === 'success' ? 'Succeeded' : call.status === 'confirmation_required' ? 'Waiting for confirmation' : 'Failed'}
                      </span>
                      <small>message {call.message_sequence}</small>
                    </li>
                  ))}
                </ul>
              </section>
            )}

            {c.workflow_runs.length > 0 && (
              <section aria-label="Workflow runs">
                <h3 className="section-title">Workflow runs</h3>
                <ul className="row-list">
                  {c.workflow_runs.map((run) => (
                    <li key={run.id} className="conv-line">
                      <strong>{run.workflow_name}</strong>
                      <small>{run.trigger.replace('_', ' ')}</small>
                      <span className={`badge ${run.status === 'success' ? 'badge-success' : run.status === 'running' ? 'badge-accent' : 'badge-error'}`}>{run.status}</span>
                    </li>
                  ))}
                </ul>
              </section>
            )}

            <section aria-label="Transcript">
              <div className="conv-head">
                <h3 className="section-title">Transcript</h3>
                <div className="conv-actions">
                  <Button size="sm" icon={Copy} onClick={copy} disabled={messages.length === 0}>Copy</Button>
                  <Button size="sm" icon={Download} onClick={() => download(exportFilename(c, 'txt'), 'text/plain', transcriptText(c, messages))} disabled={messages.length === 0}>TXT</Button>
                  <Button size="sm" icon={Download} onClick={() => download(exportFilename(c, 'json'), 'application/json', transcriptJson(c, messages))} disabled={messages.length === 0}>JSON</Button>
                </div>
              </div>
              {messages.length === 0 ? (
                <p className="field-hint" role="status">
                  {c.status === 'in_progress' ? 'Nothing has been said yet.' : 'No messages were saved for this conversation.'}
                </p>
              ) : (
                <ol className="conv-transcript" aria-label="Messages">
                  {messages.map((m) => (
                    <li key={m.id} className={`conv-msg conv-${m.role}`}>
                      <span className="conv-meta">
                        {m.role === 'user' ? 'User' : 'Assistant'} · <time dateTime={m.timestamp}>{time(m.timestamp)}</time>
                      </span>
                      <p className="conv-text" dir="auto">{m.content}</p>
                    </li>
                  ))}
                </ol>
              )}
            </section>

            <div className="dialog-actions">
              <Button variant="danger" icon={Trash2} onClick={() => { setDeleteError(null); setConfirming(true) }}>Delete</Button>
              <Button onClick={onClose} autoFocus>Close</Button>
            </div>
            <ConfirmDialog open={confirming} title="Delete this conversation?" confirmLabel="Delete conversation" busy={deleting} error={deleteError} onConfirm={remove} onCancel={() => setConfirming(false)}>
              The transcript and its messages are permanently removed. This can’t be undone.
            </ConfirmDialog>
          </>
        )}
      </div>
    </Modal>
  )
}
