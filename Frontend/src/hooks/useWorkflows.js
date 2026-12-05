import { useCallback, useEffect, useState } from 'react'
import { api } from '../api/index.js'
import { isAbortError } from '../api/client.js'

/**
 * The signed-in user's workflows, the catalog (triggers, actions, limits, what the appointment template needs), their agents
 * and tools (for the editor's pickers). Returns { workflows, catalog, agents, tools, loading, error, reload, upsert, removeLocal }.
 */
export function useWorkflows() {
  const [state, setState] = useState({ workflows: null, catalog: null, agents: null, tools: null, toolsCatalog: null, error: null, loading: true })
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    const options = { signal: controller.signal }
    Promise.all([api.workflows.list({}, options), api.workflows.catalog(options), api.agents.list({ limit: 100, offset: 0 }, options), api.tools.list({}, options), api.tools.catalog(options)]).then(
      ([workflows, catalog, agents, tools, toolsCatalog]) => setState({ workflows, catalog, agents, tools, toolsCatalog, error: null, loading: false }),
      (error) => {
        if (!isAbortError(error)) setState({ workflows: null, catalog: null, agents: null, tools: null, toolsCatalog: null, error, loading: false })
      },
    )
    return () => controller.abort()
  }, [attempt])

  const reload = useCallback(() => {
    setState((current) => ({ ...current, error: null, loading: true }))
    setAttempt((value) => value + 1)
  }, [])
  const upsert = useCallback((workflow) => {
    setState((current) => {
      const items = current.workflows ?? []
      const exists = items.some((item) => item.id === workflow.id)
      return { ...current, workflows: exists ? items.map((item) => (item.id === workflow.id ? workflow : item)) : [workflow, ...items] }
    })
  }, [])
  const removeLocal = useCallback((id) => setState((current) => ({ ...current, workflows: (current.workflows ?? []).filter((item) => item.id !== id) })), [])

  return { ...state, reload, upsert, removeLocal }
}
