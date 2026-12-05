import { useCallback, useEffect, useMemo, useState } from 'react'
import { api } from '../api/index.js'
import { isAbortError } from '../api/client.js'
import { activeWorkspace, useActiveWorkspaceId } from '../utils/workspaces.js'

/**
 * The user's workspaces and the one they are working in. A remembered choice the user no longer belongs to (for example after
 * being removed) silently falls back to the personal workspace. Returns { workspaces, active, loading, error, reload, select }.
 */
export function useWorkspaces() {
  const storedId = useActiveWorkspaceId()
  const [state, setState] = useState({ workspaces: null, error: null, loading: true })
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    api.workspaces.list({ signal: controller.signal }).then(
      (workspaces) => setState({ workspaces, error: null, loading: false }),
      (error) => {
        if (!isAbortError(error)) setState({ workspaces: null, error, loading: false })
      },
    )
    return () => controller.abort()
  }, [attempt])

  const reload = useCallback(() => {
    setState((current) => ({ ...current, error: null, loading: true }))
    setAttempt((n) => n + 1)
  }, [])

  const active = useMemo(() => {
    const list = state.workspaces
    if (!list?.length) return null
    return list.find((w) => w.id === storedId) ?? list.find((w) => w.is_personal) ?? list[0]
  }, [state.workspaces, storedId])

  useEffect(() => {
    if (!state.loading && state.workspaces && storedId && !state.workspaces.some((w) => w.id === storedId)) activeWorkspace.set(null)
  }, [state.workspaces, state.loading, storedId])

  return { ...state, active, reload, select: (id) => activeWorkspace.set(id) }
}
