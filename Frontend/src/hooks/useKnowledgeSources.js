import { useCallback, useEffect, useState } from 'react'
import { api } from '../api/index.js'
import { isAbortError } from '../api/client.js'
import { hasWork, POLL_INTERVAL_MS, upsertSource } from '../utils/knowledge.js'

/**
 * The signed-in user's knowledge sources (each carries `agent_ids`, so one list also tells which agents use it).
 * While any source is queued or processing, the list refreshes by itself until all have finished; a refresh that
 * fails keeps the list on screen and is retried on the next tick.
 * Returns { sources, loading, error, reload, upsert, removeLocal }.
 */
export function useKnowledgeSources({ intervalMs = POLL_INTERVAL_MS } = {}) {
  const [state, setState] = useState({ sources: null, error: null, loading: true })
  const [attempt, setAttempt] = useState(0)
  const [setup, setSetup] = useState(null) // { embeddings_configured, setup_hint, ... } once known

  useEffect(() => {
    const controller = new AbortController()
    api.knowledge.list({}, { signal: controller.signal }).then(
      (sources) => setState({ sources, error: null, loading: false }),
      (error) => {
        if (!isAbortError(error)) setState({ sources: null, error, loading: false })
      },
    )
    return () => controller.abort()
  }, [attempt])

  useEffect(() => {
    const controller = new AbortController()
    api.knowledge.status({ signal: controller.signal }).then(setSetup, () => {}) // unknown stays null: nothing is blocked
    return () => controller.abort()
  }, [attempt])

  const working = hasWork(state.sources)
  useEffect(() => {
    if (!working) return undefined
    const controller = new AbortController()
    const timer = setInterval(() => {
      api.knowledge.list({}, { signal: controller.signal }).then(
        (sources) => setState((current) => ({ ...current, sources, error: null })),
        () => {}, // keep showing the last list; the next tick tries again
      )
    }, intervalMs)
    return () => {
      clearInterval(timer)
      controller.abort()
    }
  }, [working, intervalMs])

  const reload = useCallback(() => {
    setState((current) => ({ ...current, error: null, loading: true }))
    setAttempt((value) => value + 1)
  }, [])
  const upsert = useCallback((source) => setState((current) => ({ ...current, sources: upsertSource(current.sources, source) })), [])
  const removeLocal = useCallback(
    (id) => setState((current) => ({ ...current, sources: (current.sources ?? []).filter((item) => item.id !== id) })),
    [],
  )

  return { ...state, setup, reload, upsert, removeLocal }
}
