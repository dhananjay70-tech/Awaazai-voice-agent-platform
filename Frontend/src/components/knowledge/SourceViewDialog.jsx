import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { api } from '../../api/index.js'
import { isAbortError } from '../../api/client.js'
import { formatBytes, statusInfo } from '../../utils/knowledge.js'
import Button from '../ui/Button.jsx'
import { ErrorAlert } from '../ui/Alert.jsx'
import { Skeleton } from '../ui/States.jsx'

const PAGE = 10

/** What the system actually read from a source: its details, the extracted text and the indexed sections. */
function Body({ source }) {
  const [detail, setDetail] = useState(null)
  const [chunks, setChunks] = useState(null)
  const [more, setMore] = useState(false)
  const [loadingMore, setLoadingMore] = useState(false)
  const [error, setError] = useState(null)

  useEffect(() => {
    const controller = new AbortController()
    Promise.all([
      api.knowledge.get(source.id, { signal: controller.signal }),
      api.knowledge.chunks(source.id, { limit: PAGE, offset: 0 }, { signal: controller.signal }),
    ]).then(
      ([loaded, firstChunks]) => {
        setDetail(loaded)
        setChunks(firstChunks)
        setMore(firstChunks.length === PAGE)
      },
      (failure) => {
        if (!isAbortError(failure)) setError(failure)
      },
    )
    return () => controller.abort()
  }, [source.id])

  const loadMore = useCallback(async () => {
    setLoadingMore(true)
    try {
      const next = await api.knowledge.chunks(source.id, { limit: PAGE, offset: chunks.length })
      setChunks((current) => [...current, ...next])
      setMore(next.length === PAGE)
    } catch (failure) {
      setError(failure)
    } finally {
      setLoadingMore(false)
    }
  }, [source.id, chunks])

  if (error) return <ErrorAlert error={error} title="We couldn’t load this source" />
  if (!detail || !chunks) return <Skeleton height={120} />
  const info = statusInfo(detail.status)
  return (
    <div className="page-stack" style={{ gap: 'var(--space-3)' }}>
      <dl className="kb-facts">
        <div><dt>Status</dt><dd><span className={`badge ${info.tone}`}>{info.label}</span></dd></div>
        {detail.url && <div><dt>Address</dt><dd className="kb-break">{detail.url}</dd></div>}
        {detail.size_bytes != null && <div><dt>Size</dt><dd>{formatBytes(detail.size_bytes)}</dd></div>}
        <div><dt>Text</dt><dd>{detail.char_count.toLocaleString()} characters</dd></div>
        <div><dt>Indexed sections</dt><dd>{detail.chunk_count}</dd></div>
      </dl>
      {detail.error_message && <p className="field-error">{detail.error_message}</p>}
      <h3 className="section-title">Extracted text</h3>
      {detail.preview ? <pre className="kb-preview">{detail.preview}{detail.char_count > detail.preview.length ? '…' : ''}</pre> : <p className="muted">No text is stored for this source.</p>}
      <h3 className="section-title">Indexed sections</h3>
      {chunks.length === 0 ? (
        <p className="muted">Nothing is indexed yet.</p>
      ) : (
        <ol className="kb-chunks" aria-label="Indexed sections">
          {chunks.map((chunk) => (
            <li key={chunk.id}>
              <small>Section {chunk.chunk_index + 1}</small>
              <p>{chunk.content}</p>
            </li>
          ))}
        </ol>
      )}
      {more && (
        <div>
          <Button size="sm" onClick={loadMore} loading={loadingMore}>
            Show more sections
          </Button>
        </div>
      )}
    </div>
  )
}

export default function SourceViewDialog({ source, onClose }) {
  const ref = useRef(null)
  const titleId = useId()

  useEffect(() => {
    const dialog = ref.current
    if (dialog && source && !dialog.open) dialog.showModal()
  }, [source])

  return (
    <dialog
      ref={ref}
      className="dialog kb-dialog"
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault()
        onClose()
      }}
      onClick={(event) => {
        if (event.target === ref.current) onClose()
      }}
    >
      {source && (
        <div className="dialog-body">
          <h2 className="dialog-title" id={titleId}>
            {source.name}
          </h2>
          <Body source={source} />
          <div className="dialog-actions">
            <Button onClick={onClose} autoFocus>
              Close
            </Button>
          </div>
        </div>
      )}
    </dialog>
  )
}
