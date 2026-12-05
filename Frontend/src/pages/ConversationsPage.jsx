import { ChevronLeft, ChevronRight, MessagesSquare, RotateCw, Search } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api/index.js'
import { isAbortError } from '../api/client.js'
import ConversationDetail from '../components/conversations/ConversationDetail.jsx'
import Button from '../components/ui/Button.jsx'
import { EmptyState, ErrorState, Skeleton } from '../components/ui/States.jsx'
import { formatDateTime } from '../utils/format.js'
import { dayEnd, dayStart, formatSeconds, OUTCOME_LABELS, shortRef, STATUS_LABELS, STATUS_TONE, unsavedWrites } from '../utils/conversations.js'

const PAGE_SIZE = 20
const NO_FILTERS = { q: '', agentId: '', status: '', outcome: '', dateFrom: '', dateTo: '', sort: 'recent' }
const hasFilters = (f) => Boolean(f.q || f.agentId || f.status || f.outcome || f.dateFrom || f.dateTo)

export default function ConversationsPage() {
  const [filters, setFilters] = useState(NO_FILTERS)
  const [query, setQuery] = useState('') // the debounced search text actually sent
  const [offset, setOffset] = useState(0)
  const [state, setState] = useState({ list: null, error: null, loading: true })
  const [stats, setStats] = useState(null)
  const [agents, setAgents] = useState([])
  const [attempt, setAttempt] = useState(0)
  const [openId, setOpenId] = useState(null)
  const quiet = useRef(false) // background refreshes keep the table on screen

  useEffect(() => {
    const timer = setTimeout(() => setQuery(filters.q.trim()), 300)
    return () => clearTimeout(timer)
  }, [filters.q])

  useEffect(() => {
    api.agents.list({ limit: 100, offset: 0 }).then(setAgents, () => setAgents([])) // the filter just has fewer choices if this fails
  }, [])

  const params = useMemo(
    () => ({ q: query, agentId: filters.agentId, status: filters.status, outcome: filters.outcome, dateFrom: dayStart(filters.dateFrom), dateTo: dayEnd(filters.dateTo), sort: filters.sort, limit: PAGE_SIZE, offset }),
    [query, filters.agentId, filters.status, filters.outcome, filters.dateFrom, filters.dateTo, filters.sort, offset],
  )

  useEffect(() => {
    const controller = new AbortController()
    const options = { signal: controller.signal }
    const silent = quiet.current
    quiet.current = false
    if (!silent) setState((current) => ({ ...current, error: null, loading: true }))
    Promise.all([api.conversations.list(params, options), api.conversations.stats(options)]).then(
      ([list, summary]) => {
        setState({ list, error: null, loading: false })
        setStats(summary)
      },
      (error) => {
        if (isAbortError(error)) return
        setState((current) => (silent && current.list ? { ...current, loading: false } : { list: null, error, loading: false }))
      },
    )
    return () => controller.abort()
  }, [params, attempt])

  const refresh = useCallback(() => setAttempt((n) => n + 1), [])

  // Calls that are still going appear and finish on their own: re-check every 10 s while one is in progress and the tab is visible.
  const anyLive = state.list?.items.some((c) => c.status === 'in_progress')
  useEffect(() => {
    if (!anyLive) return undefined
    const timer = setInterval(() => {
      if (document.visibilityState === 'hidden') return
      quiet.current = true
      refresh()
    }, 10_000)
    return () => clearInterval(timer)
  }, [anyLive, refresh])

  function change(patch) {
    setFilters((current) => ({ ...current, ...patch }))
    setOffset(0)
  }

  const list = state.list
  const total = list?.total ?? 0
  const filtered = hasFilters(filters) || Boolean(query)

  return (
    <div className="page-stack">
      <div className="page-intro">
        <div>
          <h2>Conversations</h2>
          <p>Past conversations with your agents: transcripts, duration and outcome. Only conversations held while signed in with a saved agent are recorded.</p>
        </div>
        <Button icon={RotateCw} onClick={refresh} loading={state.loading && Boolean(list)}>
          Refresh
        </Button>
      </div>

      {stats && stats.total > 0 && (
        <dl className="kb-facts card" aria-label="Summary">
          <div><dt>Conversations</dt><dd>{stats.total}</dd></div>
          <div><dt>Completed</dt><dd>{stats.by_status.completed}</dd></div>
          <div><dt>Failed</dt><dd>{stats.by_status.failed}</dd></div>
          <div><dt>Messages</dt><dd>{stats.total_messages}</dd></div>
          <div><dt>Average duration</dt><dd>{formatSeconds(stats.average_duration_seconds)}</dd></div>
        </dl>
      )}

      <form className="toolbar" role="search" aria-label="Filter conversations" onSubmit={(event) => event.preventDefault()}>
        <label className="search">
          <Search size={16} aria-hidden="true" />
          <input className="input" type="search" placeholder="Search by agent or conversation ID" aria-label="Search conversations" value={filters.q} onChange={(e) => change({ q: e.target.value })} maxLength={100} />
        </label>
        <select className="select" aria-label="Agent" value={filters.agentId} onChange={(e) => change({ agentId: e.target.value })}>
          <option value="">All agents</option>
          {agents.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        <select className="select" aria-label="Status" value={filters.status} onChange={(e) => change({ status: e.target.value })}>
          <option value="">Any status</option>
          {Object.entries(STATUS_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
        <select className="select" aria-label="Outcome" value={filters.outcome} onChange={(e) => change({ outcome: e.target.value })}>
          <option value="">Any outcome</option>
          {Object.entries(OUTCOME_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          <option value="none">Not determined</option>
        </select>
        <label className="conv-date">From <input className="input" type="date" aria-label="From date" value={filters.dateFrom} max={filters.dateTo || undefined} onChange={(e) => change({ dateFrom: e.target.value })} /></label>
        <label className="conv-date">To <input className="input" type="date" aria-label="To date" value={filters.dateTo} min={filters.dateFrom || undefined} onChange={(e) => change({ dateTo: e.target.value })} /></label>
        <select className="select" aria-label="Sort by" value={filters.sort} onChange={(e) => change({ sort: e.target.value })}>
          <option value="recent">Most recent</option>
          <option value="oldest">Oldest first</option>
          <option value="duration">Longest duration</option>
        </select>
      </form>

      {state.loading && !list && <Skeleton height={200} />}
      {state.error && <ErrorState error={state.error} title="We couldn’t load your conversations" onRetry={refresh} />}

      {list && list.items.length === 0 && (
        filtered ? (
          <EmptyState icon={MessagesSquare} title="No conversations match" actions={<Button onClick={() => { setFilters(NO_FILTERS); setQuery(''); setOffset(0) }}>Clear filters</Button>}>
            Nothing matches the current search and filters.
          </EmptyState>
        ) : (
          <EmptyState icon={MessagesSquare} title="No conversations yet" actions={<Button to="/playground" variant="primary">Try the playground</Button>}>
            Talk to one of your saved agents while signed in and the conversation appears here once it starts. Conversations with no agent selected are not saved.
          </EmptyState>
        )
      )}

      {list && list.items.length > 0 && (
        <section className="card page-stack" aria-label="Conversations" style={{ gap: 'var(--space-3)' }}>
          <div className="table-scroll">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Conversation</th>
                  <th scope="col">Agent</th>
                  <th scope="col">Started</th>
                  <th scope="col">Ended</th>
                  <th scope="col">Duration</th>
                  <th scope="col">Status</th>
                  <th scope="col">Messages</th>
                  <th scope="col">Outcome</th>
                  <th scope="col">Recording</th>
                </tr>
              </thead>
              <tbody>
                {list.items.map((c) => (
                  <tr key={c.id}>
                    <td>
                      <button type="button" className="link-button" onClick={() => setOpenId(c.id)} aria-label={`Open conversation ${shortRef(c.id)}`}>
                        <code>{shortRef(c.id)}</code>
                      </button>
                    </td>
                    <td>{c.agent_name ?? <span className="field-hint">No agent</span>}</td>
                    <td>{formatDateTime(c.started_at)}</td>
                    <td>{c.ended_at ? formatDateTime(c.ended_at) : '—'}</td>
                    <td>{formatSeconds(c.duration_seconds)}</td>
                    <td>
                      <span className={`badge ${STATUS_TONE[c.status] ?? ''}`}>{STATUS_LABELS[c.status] ?? c.status}</span>
                      {unsavedWrites(c) > 0 && <span className="badge badge-warning" title="Some messages could not be saved"> incomplete</span>}
                    </td>
                    <td>{c.message_count}</td>
                    <td>{c.outcome ? OUTCOME_LABELS[c.outcome] : '—'}</td>
                    <td>{c.has_recording ? 'Yes' : 'No'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <nav className="conv-pager" aria-label="Pagination">
            <small role="status">
              Showing {offset + 1}–{offset + list.items.length} of {total}
            </small>
            <div className="conv-actions">
              <Button size="sm" icon={ChevronLeft} disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}>Previous</Button>
              <Button size="sm" disabled={offset + PAGE_SIZE >= total} onClick={() => setOffset(offset + PAGE_SIZE)}>
                Next <ChevronRight size={16} aria-hidden="true" />
              </Button>
            </div>
          </nav>
        </section>
      )}

      {openId && (
        <ConversationDetail
          id={openId}
          onClose={() => setOpenId(null)}
          onDeleted={() => {
            setOpenId(null)
            refresh()
          }}
        />
      )}
    </div>
  )
}
