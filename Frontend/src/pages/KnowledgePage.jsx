import { Search } from 'lucide-react'
import { useCallback, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../api/index.js'
import KnowledgeSources from '../components/knowledge/KnowledgeSources.jsx'
import { ErrorState, Skeleton } from '../components/ui/States.jsx'
import { useKnowledgeSources } from '../hooks/useKnowledgeSources.js'
import { useResource } from '../hooks/useResource.js'
import { agentKnowledgeCounts } from '../utils/knowledge.js'

/** Workspace-wide knowledge: the whole library, plus which agents use how many sources. */
export default function KnowledgePage() {
  const kb = useKnowledgeSources()
  const fetchAgents = useCallback((signal) => api.agents.list({ limit: 100, offset: 0 }, { signal }), [])
  const { data: agents, error, loading, reload } = useResource(fetchAgents)
  const [query, setQuery] = useState('')

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return (agents ?? []).filter((agent) => agent.name.toLowerCase().includes(needle))
  }, [agents, query])

  return (
    <div className="page-stack">
      <KnowledgeSources kb={kb} agents={agents ?? undefined} />

      <section className="card page-stack" aria-labelledby="assoc-title" style={{ gap: 'var(--space-4)' }}>
        <div className="section-head" style={{ marginBottom: 0 }}>
          <h3 className="section-title" id="assoc-title">
            Agents and their knowledge
          </h3>
        </div>
        {loading && <Skeleton height={80} />}
        {error && <ErrorState error={error} title="We couldn’t load your agents" onRetry={reload} />}
        {agents?.length === 0 && <p className="muted">You have no agents yet, so there is nothing to attach knowledge to.</p>}
        {agents?.length > 0 && (
          <>
            <div className="toolbar toolbar-compact">
              <div className="search">
                <Search size={17} aria-hidden="true" />
                <input className="input" type="search" placeholder="Search agents" aria-label="Search agents" value={query} onChange={(event) => setQuery(event.target.value)} />
              </div>
            </div>
            {visible.length === 0 ? (
              <p className="muted">No agents match “{query}”.</p>
            ) : (
              <ul className="row-list" aria-label="Agents">
                {visible.map((agent) => {
                  const counts = kb.sources ? agentKnowledgeCounts(kb.sources, agent.id) : null
                  return (
                    <li className="agent-row" key={agent.id}>
                      <div className="agent-row-main">
                        <Link to={`/agents/${agent.id}/knowledge`}>{agent.name}</Link>
                        <small>
                          {counts === null
                            ? 'Loading knowledge…'
                            : counts.total === 0
                              ? 'No knowledge sources attached'
                              : `${counts.ready} of ${counts.total} attached source${counts.total === 1 ? '' : 's'} ready`}
                        </small>
                      </div>
                      <span className="badge">{counts === null ? '…' : `${counts.total} source${counts.total === 1 ? '' : 's'}`}</span>
                    </li>
                  )
                })}
              </ul>
            )}
          </>
        )}
      </section>
    </div>
  )
}
