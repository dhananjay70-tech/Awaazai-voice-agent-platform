import { useCallback, useEffect, useState } from 'react'
import { api } from '../api/index.js'
import { isAbortError } from '../api/client.js'

/**
 * The signed-in user's tools plus the catalog (implemented functions, integration providers and their connection
 * status). Each tool carries `agent_ids`, so one list also tells which agents use it.
 * Returns { tools, catalog, loading, error, reload, upsert, removeLocal, setCatalog }.
 */
export function useTools() {
  const [state, setState] = useState({ tools: null, catalog: null, error: null, loading: true })
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    Promise.all([api.tools.list({}, { signal: controller.signal }), api.tools.catalog({ signal: controller.signal })]).then(
      ([tools, catalog]) => setState({ tools, catalog, error: null, loading: false }),
      (error) => {
        if (!isAbortError(error)) setState({ tools: null, catalog: null, error, loading: false })
      },
    )
    return () => controller.abort()
  }, [attempt])

  const reload = useCallback(() => {
    setState((current) => ({ ...current, error: null, loading: true }))
    setAttempt((value) => value + 1)
  }, [])
  const upsert = useCallback((tool) => {
    setState((current) => {
      const tools = current.tools ?? []
      const exists = tools.some((item) => item.id === tool.id)
      return { ...current, tools: exists ? tools.map((item) => (item.id === tool.id ? tool : item)) : [tool, ...tools] }
    })
  }, [])
  const removeLocal = useCallback((id) => setState((current) => ({ ...current, tools: (current.tools ?? []).filter((item) => item.id !== id) })), [])
  const setCatalog = useCallback((updater) => setState((current) => ({ ...current, catalog: typeof updater === 'function' ? updater(current.catalog) : updater })), [])

  return { ...state, reload, upsert, removeLocal, setCatalog }
}
