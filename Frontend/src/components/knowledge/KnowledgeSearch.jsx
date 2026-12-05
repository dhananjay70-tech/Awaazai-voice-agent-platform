import { Search } from 'lucide-react'
import { useId, useRef, useState } from 'react'
import { api } from '../../api/index.js'
import { isAbortError } from '../../api/client.js'
import { scorePercent } from '../../utils/knowledge.js'
import Button from '../ui/Button.jsx'
import { ErrorAlert } from '../ui/Alert.jsx'

/**
 * Semantic search over indexed content. With an agent it searches only what that agent can use: exactly the lookup
 * a conversation performs, so it shows what the agent would be given for a question.
 */
export default function KnowledgeSearch({ agent, disabled }) {
  const inputId = useId()
  const [query, setQuery] = useState('')
  const [state, setState] = useState({ status: 'idle', result: null, error: null })
  const controllerRef = useRef(null)

  async function submit(event) {
    event.preventDefault()
    const text = query.trim()
    if (!text) return
    controllerRef.current?.abort()
    const controller = new AbortController()
    controllerRef.current = controller
    setState({ status: 'loading', result: null, error: null })
    try {
      const result = await api.knowledge.search({ query: text, agentId: agent?.id }, { signal: controller.signal })
      setState({ status: 'done', result, error: null })
    } catch (error) {
      if (!isAbortError(error)) setState({ status: 'error', result: null, error })
    }
  }

  const { status, result, error } = state
  return (
    <section className="card page-stack" aria-labelledby="kb-search-title" style={{ gap: 'var(--space-3)' }}>
      <h3 className="section-title" id="kb-search-title">
        Search {agent ? `${agent.name}’s knowledge` : 'your knowledge'}
      </h3>
      <form className="kb-inline-form" onSubmit={submit} role="search">
        <label className="sr-only" htmlFor={inputId}>
          Search question
        </label>
        <input
          id={inputId}
          className="input"
          type="search"
          placeholder="Ask a question, e.g. What is the refund policy?"
          maxLength={1000}
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
        <Button type="submit" icon={Search} loading={status === 'loading'} disabled={disabled || !query.trim()}>
          Search
        </Button>
      </form>
      {status === 'error' && <ErrorAlert error={error} title="The search didn’t work" />}
      {status === 'done' && result.searched_sources === 0 && (
        <p className="muted">There is nothing to search yet: no ready sources{agent ? ' are attached to this agent' : ''}.</p>
      )}
      {status === 'done' && result.searched_sources > 0 && result.results.length === 0 && (
        <p className="muted">Nothing relevant was found in {result.searched_sources} source{result.searched_sources === 1 ? '' : 's'}.</p>
      )}
      {status === 'done' && result.focus?.length > 0 && result.results.length > 0 && (
        <p className="field-hint">Showing facts about {result.focus.join(', ')} only.</p>
      )}
      {status === 'done' && result.results.length > 0 && (
        <ol className="kb-chunks" aria-label="Search results">
          {result.results.map((hit) => (
            <li key={hit.chunk_id}>
              <small>
                {hit.source_name}
                {hit.section ? ` · ${hit.section}` : ''} · {scorePercent(hit.score)} match
                {hit.evidence === 'combined' ? ' · combined figure' : ''}
              </small>
              <p>{hit.content}</p>
            </li>
          ))}
        </ol>
      )}
    </section>
  )
}
