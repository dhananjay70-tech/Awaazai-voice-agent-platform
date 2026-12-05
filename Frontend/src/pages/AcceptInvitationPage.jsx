import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom'
import { api } from '../api/index.js'
import { ApiError } from '../api/client.js'
import { useAuth } from '../auth/useAuth.js'
import AuthLayout from '../components/layout/AuthLayout.jsx'
import Alert from '../components/ui/Alert.jsx'
import Button from '../components/ui/Button.jsx'
import { useToast } from '../components/ui/ToastContext.js'
import { useResource } from '../hooks/useResource.js'
import { activeWorkspace, pendingInvite, ROLE_HELP, ROLE_LABELS, tokenFromHash } from '../utils/workspaces.js'

/**
 * Opened from the link in an invitation: /invitations/accept#token=… The token is in the URL fragment, so it never reaches any
 * server or log. It is moved to sessionStorage and removed from the address bar at once. A signed-out visitor signs in first
 * (the existing login flow brings them back here); the Backend then checks the token, its expiry and that the signed-in
 * account is the invited one before anything changes.
 */
export default function AcceptInvitationPage() {
  const { status } = useAuth()
  const location = useLocation()
  const navigate = useNavigate()
  const toast = useToast()
  const linkToken = tokenFromHash(location.hash)
  const token = linkToken ?? pendingInvite.get()
  const [accepting, setAccepting] = useState(false)
  const [acceptError, setAcceptError] = useState(null)
  const inFlight = useRef(false)

  // Keep the token only where it is needed, and take it out of the address bar and history entry.
  useEffect(() => {
    if (!linkToken) return
    pendingInvite.set(linkToken)
    window.history.replaceState(window.history.state, '', location.pathname + location.search)
  }, [linkToken, location.pathname, location.search])

  const authenticated = status === 'authenticated'
  const lookup = useCallback(
    (signal) => (authenticated && token ? api.workspaces.lookupInvitation(token, { signal }) : Promise.resolve(null)),
    [authenticated, token],
  )
  const { data, error, loading } = useResource(lookup)

  if (status === 'checking') return null
  if (!token) {
    return (
      <AuthLayout title="Invitation" lede="This page needs the link from your invitation email.">
        <Alert tone="warning" title="No invitation found">Open the link exactly as it was sent to you. If it was already used, cancelled or has expired, ask for a new invitation.</Alert>
        <Button to={authenticated ? '/users' : '/login'}>Continue</Button>
      </AuthLayout>
    )
  }
  if (!authenticated) {
    // The login flow returns here afterwards (the token waits in this tab's sessionStorage, not in the URL).
    return <Navigate to="/login" replace state={{ from: '/invitations/accept' }} />
  }

  async function accept() {
    if (inFlight.current) return
    inFlight.current = true
    setAccepting(true)
    setAcceptError(null)
    try {
      const joined = await api.workspaces.acceptInvitation(token)
      pendingInvite.clear()
      activeWorkspace.set(joined.workspace_id)
      toast.success(`You joined “${joined.workspace_name}” as ${ROLE_LABELS[joined.role].toLowerCase()}.`)
      navigate('/users', { replace: true })
    } catch (error) {
      setAcceptError(error)
      if (error instanceof ApiError && ['invitation_invalid', 'invitation_expired'].includes(error.code)) pendingInvite.clear()
    } finally {
      inFlight.current = false
      setAccepting(false)
    }
  }

  const dead = error instanceof ApiError && ['invitation_invalid', 'invitation_expired'].includes(error.code)
  return (
    <AuthLayout title="Workspace invitation" documentTitle="Accept invitation" lede={data ? `You have been invited to join “${data.workspace_name}”.` : undefined}>
      {loading && authenticated && <p role="status">Checking your invitation…</p>}
      {error && (
        <Alert tone="error" title={dead ? 'This invitation can’t be used' : 'We couldn’t check this invitation'} meta={error instanceof ApiError ? error.diagnostic : null}>
          {error instanceof ApiError ? error.message : 'Please try again.'}
        </Alert>
      )}
      {data && (
        <>
          <dl className="kb-facts">
            <div><dt>Workspace</dt><dd>{data.workspace_name}</dd></div>
            <div><dt>Your role</dt><dd>{ROLE_LABELS[data.role]}</dd></div>
            <div><dt>Invited email</dt><dd>{data.email}</dd></div>
          </dl>
          <p className="field-hint">{ROLE_HELP[data.role]}</p>
          {data.already_member && <Alert tone="info" title="You are already a member">Accepting will simply use up this invitation; your role does not change.</Alert>}
          {acceptError && (
            <Alert tone="error" title="Could not accept" meta={acceptError instanceof ApiError ? acceptError.diagnostic : null}>
              {acceptError instanceof ApiError ? acceptError.message : 'Please try again.'}
            </Alert>
          )}
          <div className="state-actions">
            <Button variant="primary" loading={accepting} onClick={accept}>Accept invitation</Button>
            <Button to="/dashboard" disabled={accepting}>Not now</Button>
          </div>
        </>
      )}
      {(dead || (error && !loading)) && <Link to="/users">Go to Users</Link>}
    </AuthLayout>
  )
}
