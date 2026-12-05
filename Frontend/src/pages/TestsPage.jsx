import { ChevronLeft, ChevronRight, FlaskConical, Play, Plus, RotateCw, Search } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { api } from '../api/index.js'
import { ApiError, isAbortError } from '../api/client.js'
import RunResult, { StatusBadge } from '../components/tests/RunResult.jsx'
import TestDetailDialog from '../components/tests/TestDetailDialog.jsx'
import TestFormDialog from '../components/tests/TestFormDialog.jsx'
import Alert from '../components/ui/Alert.jsx'
import Button from '../components/ui/Button.jsx'
import ConfirmDialog from '../components/ui/ConfirmDialog.jsx'
import Modal from '../components/ui/Modal.jsx'
import { EmptyState, ErrorState, Skeleton } from '../components/ui/States.jsx'
import { useToast } from '../components/ui/ToastContext.js'
import { MAX_RUN_ALL, formatScore, STATUS_LABELS, summarizeRuns } from '../utils/agentTests.js'
import { dayEnd, dayStart } from '../utils/conversations.js'
import { formatDateTime } from '../utils/format.js'

const PAGE_SIZE = 20
const NO_FILTERS = { q: '', agentId: '', status: '', dateFrom: '', dateTo: '' }
const message = (error) => (error instanceof ApiError ? error.message : 'Something went wrong. Please try again.')

export default function TestsPage() {
  const toast = useToast()
  const [searchParams] = useSearchParams()
  const [filters, setFilters] = useState(() => ({ ...NO_FILTERS, agentId: searchParams.get('agent') ?? '' })) // the agent studio links here
  const [query, setQuery] = useState('')
  const [offset, setOffset] = useState(0)
  const [state, setState] = useState({ list: null, error: null, loading: true })
  const [agents, setAgents] = useState([])
  const [attempt, setAttempt] = useState(0)
  const [dialog, setDialog] = useState(null) // { type: 'form' | 'detail' | 'result' | 'delete', ... }
  const [running, setRunning] = useState(() => new Set())
  const [batch, setBatch] = useState(null) // { done, total, current } while "Run all" is going
  const [lastBatch, setLastBatch] = useState(null)
  const [deleteBusy, setDeleteBusy] = useState(false)
  const [deleteError, setDeleteError] = useState(null)
  const cancelBatch = useRef(false)

  useEffect(() => {
    const timer = setTimeout(() => setQuery(filters.q.trim()), 300)
    return () => clearTimeout(timer)
  }, [filters.q])
  useEffect(() => {
    api.agents.list({ limit: 100, offset: 0 }).then(setAgents, () => setAgents([]))
  }, [])

  const params = useMemo(
    () => ({ q: query, agentId: filters.agentId, status: filters.status, dateFrom: dayStart(filters.dateFrom), dateTo: dayEnd(filters.dateTo), limit: PAGE_SIZE, offset }),
    [query, filters.agentId, filters.status, filters.dateFrom, filters.dateTo, offset],
  )
  useEffect(() => {
    const controller = new AbortController()
    api.agentTests.list(params, { signal: controller.signal }).then(
      (list) => setState({ list, error: null, loading: false }),
      (error) => {
        if (!isAbortError(error)) setState({ list: null, error, loading: false })
      },
    )
    return () => controller.abort()
  }, [params, attempt])

  const refresh = () => setAttempt((n) => n + 1)
  const change = (patch) => {
    setFilters((current) => ({ ...current, ...patch }))
    setOffset(0)
  }
  const agentName = (id) => agents.find((a) => a.id === id)?.name
  const list = state.list
  const filtered = Boolean(query || filters.agentId || filters.status || filters.dateFrom || filters.dateTo)
  const busy = running.size > 0 || batch !== null

  async function runOne(test, { quiet = false } = {}) {
    setRunning((current) => new Set(current).add(test.id))
    try {
      const run = await api.agentTests.run(test.id)
      if (!quiet) setDialog({ type: 'result', test, run })
      return run
    } catch (error) {
      if (!quiet) toast.error(message(error))
      throw error
    } finally {
      setRunning((current) => {
        const next = new Set(current)
        next.delete(test.id)
        return next
      })
      refresh()
    }
  }

  async function runAll() {
    // Every enabled test that matches the current filters (not just the visible page), one after another.
    let tests = []
    try {
      for (let start = 0; ; start += 100) {
        const page = await api.agentTests.list({ ...params, limit: 100, offset: start })
        tests = tests.concat(page.items)
        if (start + 100 >= page.total) break
      }
    } catch (error) {
      toast.error(message(error))
      return
    }
    tests = tests.filter((t) => t.enabled)
    if (tests.length === 0) {
      toast.error('There are no enabled tests to run.')
      return
    }
    const truncated = tests.length > MAX_RUN_ALL
    tests = tests.slice(0, MAX_RUN_ALL)
    cancelBatch.current = false
    const results = []
    let stopReason = null
    for (let i = 0; i < tests.length; i += 1) {
      if (cancelBatch.current) {
        stopReason = 'Stopped before the remaining tests were run.'
        break
      }
      setBatch({ done: i, total: tests.length, current: tests[i].name })
      try {
        const run = await runOne(tests[i], { quiet: true })
        results.push({ test: tests[i], status: run.status, run })
      } catch (error) {
        results.push({ test: tests[i], status: 'error', message: message(error) })
        if (error instanceof ApiError && error.status === 429) {
          stopReason = error.message
          break
        }
      }
    }
    setBatch(null)
    setLastBatch({ ...summarizeRuns(results), planned: tests.length, truncated, stopReason, results })
    refresh()
  }

  async function confirmDelete() {
    setDeleteBusy(true)
    setDeleteError(null)
    try {
      await api.agentTests.remove(dialog.test.id)
      toast.success(`“${dialog.test.name}” deleted.`)
      setDialog(null)
      refresh()
    } catch (error) {
      setDeleteError(message(error))
    } finally {
      setDeleteBusy(false)
    }
  }

  return (
    <div className="page-stack">
      <div className="page-intro">
        <div>
          <h2>Tests</h2>
          <p>Check that an agent behaves as expected. Each run talks to the real agent (its saved prompt, knowledge and tools) and saves exactly what happened.</p>
        </div>
        <div className="conv-actions">
          <Button icon={RotateCw} onClick={refresh}>Refresh</Button>
          <Button icon={Play} onClick={runAll} disabled={busy || !list || list.total === 0}>Run all tests</Button>
          <Button variant="primary" icon={Plus} onClick={() => setDialog({ type: 'form' })} disabled={agents.length === 0}>Create test</Button>
        </div>
      </div>

      {agents.length === 0 && !state.loading && (
        <Alert tone="info" title="Create an agent first">Tests run against one of your agents, and you do not have any yet.</Alert>
      )}
      <Alert tone="info" title="Runs use the real agent">
        A run makes real AI calls (counted against your hourly limit) and, if the agent has tools, can run them. A test that cannot be completed is shown as Error, never as Passed.
      </Alert>

      {batch && (
        <div className="card page-stack" role="status" aria-live="polite" style={{ gap: 'var(--space-2)' }}>
          <strong>Running test {batch.done + 1} of {batch.total}: {batch.current}</strong>
          <progress max={batch.total} value={batch.done} aria-label="Progress of the batch" />
          <div><Button size="sm" onClick={() => { cancelBatch.current = true }}>Stop after this test</Button></div>
        </div>
      )}
      {lastBatch && !batch && (
        <Alert tone={lastBatch.failed + lastBatch.error > 0 ? 'warning' : 'success'} title="Run all finished">
          {lastBatch.passed} passed, {lastBatch.failed} failed, {lastBatch.error} error{lastBatch.error === 1 ? '' : 's'} of {lastBatch.total} run.
          {lastBatch.truncated && ` Only the first ${MAX_RUN_ALL} enabled tests were run; run again for the rest.`}
          {lastBatch.stopReason && ` ${lastBatch.stopReason}`}
        </Alert>
      )}

      <form className="toolbar" role="search" aria-label="Filter tests" onSubmit={(e) => e.preventDefault()}>
        <label className="search">
          <Search size={16} aria-hidden="true" />
          <input className="input" type="search" placeholder="Search by name or description" aria-label="Search tests" value={filters.q} onChange={(e) => change({ q: e.target.value })} maxLength={100} />
        </label>
        <select className="select" aria-label="Agent" value={filters.agentId} onChange={(e) => change({ agentId: e.target.value })}>
          <option value="">All agents</option>
          {agents.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        <select className="select" aria-label="Status" value={filters.status} onChange={(e) => change({ status: e.target.value })}>
          <option value="">Any status</option>
          {['draft', 'passed', 'failed', 'error'].map((s) => <option key={s} value={s}>{STATUS_LABELS[s]}</option>)}
        </select>
        <label className="conv-date">Last run from <input className="input" type="date" aria-label="Last run from" value={filters.dateFrom} onChange={(e) => change({ dateFrom: e.target.value })} /></label>
        <label className="conv-date">to <input className="input" type="date" aria-label="Last run to" value={filters.dateTo} onChange={(e) => change({ dateTo: e.target.value })} /></label>
      </form>

      {state.loading && !list && <Skeleton height={200} />}
      {state.error && <ErrorState error={state.error} title="We couldn’t load your tests" onRetry={refresh} />}

      {list && list.items.length === 0 && (
        filtered ? (
          <EmptyState icon={FlaskConical} title="No tests match" actions={<Button onClick={() => { setFilters(NO_FILTERS); setQuery(''); setOffset(0) }}>Clear filters</Button>}>
            Nothing matches the current search and filters.
          </EmptyState>
        ) : (
          <EmptyState icon={FlaskConical} title="No tests yet" actions={agents.length > 0 ? <Button variant="primary" icon={Plus} onClick={() => setDialog({ type: 'form' })}>Create test</Button> : undefined}>
            A test is a scripted conversation plus what the agent must (and must not) say. Create one to check an agent after you change its prompt.
          </EmptyState>
        )
      )}

      {list && list.items.length > 0 && (
        <section className="card page-stack" aria-label="Test cases" style={{ gap: 'var(--space-3)' }}>
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Test</th>
                  <th scope="col">Agent</th>
                  <th scope="col">Status</th>
                  <th scope="col">Last run</th>
                  <th scope="col">Score</th>
                  <th scope="col"><span className="sr-only">Actions</span></th>
                </tr>
              </thead>
              <tbody>
                {list.items.map((t) => {
                  const isRunning = running.has(t.id)
                  return (
                    <tr key={t.id}>
                      <td>
                        <button type="button" className="link-button" onClick={() => setDialog({ type: 'detail', test: t })} aria-label={`View ${t.name}`}>{t.name}</button>
                        {!t.enabled && <span className="badge" style={{ marginLeft: 8 }}>Disabled</span>}
                        {t.description && <small className="muted" style={{ display: 'block' }}>{t.description}</small>}
                      </td>
                      <td>{t.agent_name ?? 'Unknown agent'}</td>
                      <td>{isRunning ? <span className="badge badge-accent">Running…</span> : <StatusBadge status={t.status} />}</td>
                      <td>{t.last_run_at ? formatDateTime(t.last_run_at) : 'Never run'}</td>
                      <td>{formatScore(t.last_score)}</td>
                      <td>
                        <div className="conv-actions">
                          <Button size="sm" icon={Play} loading={isRunning} disabled={busy && !isRunning} onClick={() => runOne(t).catch(() => {})} aria-label={`Run ${t.name}`}>Run</Button>
                          <Button size="sm" onClick={() => setDialog({ type: 'form', test: t })} aria-label={`Edit ${t.name}`}>Edit</Button>
                          <Button size="sm" onClick={() => setDialog({ type: 'form', copyOf: t })} aria-label={`Duplicate ${t.name}`}>Duplicate</Button>
                          <Button size="sm" variant="danger" onClick={() => { setDeleteError(null); setDialog({ type: 'delete', test: t }) }} aria-label={`Delete ${t.name}`}>Delete</Button>
                        </div>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          <nav className="conv-pager" aria-label="Pagination">
            <small role="status">Showing {offset + 1}–{offset + list.items.length} of {list.total}</small>
            <div className="conv-actions">
              <Button size="sm" icon={ChevronLeft} disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>Previous</Button>
              <Button size="sm" disabled={offset + PAGE_SIZE >= list.total} onClick={() => setOffset(offset + PAGE_SIZE)}>Next <ChevronRight size={16} aria-hidden="true" /></Button>
            </div>
          </nav>
        </section>
      )}

      {dialog?.type === 'form' && (
        <TestFormDialog
          agents={agents}
          test={dialog.test}
          copyOf={dialog.copyOf}
          defaultAgentId={filters.agentId || undefined}
          onClose={() => setDialog(null)}
          onSaved={(saved, { created }) => {
            toast.success(created ? `“${saved.name}” created.` : `“${saved.name}” saved.`)
            setDialog(null)
            refresh()
          }}
        />
      )}
      {dialog?.type === 'detail' && <TestDetailDialog test={dialog.test} agentName={agentName(dialog.test.agent_id) ?? dialog.test.agent_name} onClose={() => setDialog(null)} />}
      {dialog?.type === 'result' && (
        <Modal title={`Result: ${dialog.test.name}`} onClose={() => setDialog(null)} wide>
          <div className="page-stack" style={{ gap: 'var(--space-4)' }}>
            <RunResult run={dialog.run} test={dialog.test} />
            <div className="dialog-actions"><Button onClick={() => setDialog(null)} autoFocus>Close</Button></div>
          </div>
        </Modal>
      )}
      <ConfirmDialog open={dialog?.type === 'delete'} title={`Delete “${dialog?.test?.name ?? ''}”?`} confirmLabel="Delete test" busy={deleteBusy} error={deleteError} onConfirm={confirmDelete} onCancel={() => setDialog(null)}>
        The test and its whole run history are permanently removed. This can’t be undone.
      </ConfirmDialog>
    </div>
  )
}
