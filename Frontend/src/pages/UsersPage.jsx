import { RotateCw, Search, UserPlus } from 'lucide-react'
import { useEffect, useState } from 'react'
import { api } from '../api/index.js'
import { isAbortError } from '../api/client.js'
import { CreateWorkspaceDialog, InviteDialog, InviteResultDialog, RoleDialog } from '../components/workspaces/WorkspaceDialogs.jsx'
import WorkspaceSwitcher from '../components/workspaces/WorkspaceSwitcher.jsx'
import Alert from '../components/ui/Alert.jsx'
import Button from '../components/ui/Button.jsx'
import ConfirmDialog from '../components/ui/ConfirmDialog.jsx'
import { EmptyState, ErrorState, Skeleton } from '../components/ui/States.jsx'
import { useToast } from '../components/ui/ToastContext.js'
import { useWorkspaces } from '../hooks/useWorkspaces.js'
import { formatDate, initials } from '../utils/format.js'
import { can, canManageRole, grantableRoles, INVITATION_TONE, messageOf, ROLE_LABELS } from '../utils/workspaces.js'

const STATUS_LABEL = { pending: 'Pending', accepted: 'Accepted', cancelled: 'Cancelled', expired: 'Expired' }

export default function UsersPage() {
  const toast = useToast()
  const { workspaces, active, loading, error, reload, select } = useWorkspaces()
  const [filters, setFilters] = useState({ q: '', role: '', status: '' })
  const [query, setQuery] = useState('')
  const [data, setData] = useState({ members: null, invitations: null, error: null, loading: true })
  const [attempt, setAttempt] = useState(0)
  const [dialog, setDialog] = useState(null) // { type: 'invite' | 'create' | 'role' | 'remove' | 'cancel', ... }
  const [busy, setBusy] = useState(false)
  const [actionError, setActionError] = useState(null)

  useEffect(() => {
    const timer = setTimeout(() => setQuery(filters.q.trim()), 250)
    return () => clearTimeout(timer)
  }, [filters.q])

  const workspaceId = active?.id
  const canInvite = can(active, 'members:invite')
  useEffect(() => {
    if (!workspaceId) return undefined
    const controller = new AbortController()
    const options = { signal: controller.signal }
    Promise.all([
      api.workspaces.members(workspaceId, { q: query, role: filters.role, status: filters.status }, options),
      canInvite ? api.workspaces.invitations(workspaceId, options) : Promise.resolve([]),
    ]).then(
      ([members, invitations]) => setData({ members, invitations, error: null, loading: false }),
      (failure) => {
        if (!isAbortError(failure)) setData({ members: null, invitations: null, error: failure, loading: false })
      },
    )
    return () => controller.abort()
  }, [workspaceId, canInvite, query, filters.role, filters.status, attempt])

  const refresh = () => setAttempt((n) => n + 1)
  const close = () => {
    setDialog(null)
    setActionError(null)
  }

  async function perform(action, success) {
    setBusy(true)
    setActionError(null)
    try {
      await action()
      toast.success(success)
      close()
      refresh()
      reload() // member counts and, after leaving, the workspace list
    } catch (failure) {
      setActionError(messageOf(failure))
    } finally {
      setBusy(false)
    }
  }

  if (loading && !workspaces) return <Skeleton height={200} />
  if (error) return <ErrorState error={error} title="We couldn’t load your workspaces" onRetry={reload} />
  if (!active) return null

  const roles = grantableRoles(active.role)
  const pendingCount = data.invitations?.filter((i) => i.status === 'pending').length ?? 0
  const filtered = Boolean(query || filters.role || filters.status)

  return (
    <div className="page-stack">
      <div className="page-intro">
        <div>
          <h2>Users</h2>
          <p>The people in a workspace and what each of them can do. Only members of the workspace you pick are ever shown.</p>
        </div>
        <div className="conv-actions">
          <Button icon={RotateCw} onClick={() => { refresh(); reload() }}>Refresh</Button>
          <Button onClick={() => setDialog({ type: 'create' })}>New workspace</Button>
          {!active.is_personal && canInvite && (
            <Button variant="primary" icon={UserPlus} onClick={() => setDialog({ type: 'invite' })}>Invite user</Button>
          )}
        </div>
      </div>

      <WorkspaceSwitcher workspaces={workspaces} active={active} onSelect={select} alwaysShow />

      {active.is_personal && (
        <Alert tone="info" title="This is your personal workspace">
          It belongs to you alone and cannot have other members, so your existing agents stay private. Create a team workspace to invite people and share agents.
        </Alert>
      )}
      {!active.is_personal && !canInvite && (
        <Alert tone="info" title={`You are ${ROLE_LABELS[active.role].toLowerCase() === 'admin' ? 'an' : 'a'} ${ROLE_LABELS[active.role].toLowerCase()} here`}>
          You can see who is in this workspace, but only owners and admins can invite people or change roles.
        </Alert>
      )}
      <Alert tone="info" title="What is shared">
        Agents in a team workspace are shared according to each person’s role. Tools (and their secrets), knowledge sources, workflows and conversations are still private to the person who created them and are not shared yet.
      </Alert>

      <form className="toolbar" role="search" aria-label="Filter members" onSubmit={(e) => e.preventDefault()}>
        <label className="search">
          <Search size={16} aria-hidden="true" />
          <input className="input" type="search" placeholder="Search by name or email" aria-label="Search members" value={filters.q} onChange={(e) => setFilters({ ...filters, q: e.target.value })} maxLength={100} />
        </label>
        <select className="select" aria-label="Role" value={filters.role} onChange={(e) => setFilters({ ...filters, role: e.target.value })}>
          <option value="">Any role</option>
          {Object.entries(ROLE_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
        <select className="select" aria-label="Status" value={filters.status} onChange={(e) => setFilters({ ...filters, status: e.target.value })}>
          <option value="">Any status</option>
          <option value="active">Active</option>
        </select>
      </form>

      {data.loading && !data.members && <Skeleton height={160} />}
      {data.error && <ErrorState error={data.error} title="We couldn’t load the members" onRetry={refresh} />}

      {data.members && (
        <section className="card page-stack" aria-labelledby="members-title" style={{ gap: 'var(--space-3)' }}>
          <h3 className="section-title" id="members-title">Members ({data.members.length})</h3>
          {data.members.length === 0 ? (
            <EmptyState icon={UserPlus} title={filtered ? 'No members match' : 'No members'}>
              {filtered ? 'Nobody in this workspace matches the search and filters.' : 'This workspace has no members.'}
            </EmptyState>
          ) : (
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Member</th>
                    <th scope="col">Role</th>
                    <th scope="col">Status</th>
                    <th scope="col">Joined</th>
                    <th scope="col"><span className="sr-only">Actions</span></th>
                  </tr>
                </thead>
                <tbody>
                  {data.members.map((m) => {
                    const manageable = !active.is_personal && !m.is_you && can(active, 'members:manage') && canManageRole(active.role, m.role)
                    const canLeave = !active.is_personal && m.is_you
                    return (
                      <tr key={m.id}>
                        <td>
                          <div className="user-line">
                            <span className="avatar" aria-hidden="true">{initials(m)}</span>
                            <div>
                              <strong>{m.full_name || 'No name set'}{m.is_you && ' (you)'}</strong>
                              <small className="muted" style={{ display: 'block' }}>{m.email}</small>
                            </div>
                          </div>
                        </td>
                        <td><span className="badge">{ROLE_LABELS[m.role]}</span></td>
                        <td><span className="badge badge-success">Active</span></td>
                        <td>{formatDate(m.joined_at)}</td>
                        <td>
                          <div className="conv-actions">
                            {manageable && <Button size="sm" onClick={() => setDialog({ type: 'role', member: m })}>Change role</Button>}
                            {manageable && <Button size="sm" variant="danger" onClick={() => setDialog({ type: 'remove', member: m })}>Remove</Button>}
                            {canLeave && <Button size="sm" variant="danger" onClick={() => setDialog({ type: 'remove', member: m })}>Leave</Button>}
                          </div>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {canInvite && !active.is_personal && data.invitations && (
        <section className="card page-stack" aria-labelledby="invites-title" style={{ gap: 'var(--space-3)' }}>
          <h3 className="section-title" id="invites-title">Invitations ({pendingCount} pending)</h3>
          {data.invitations.length === 0 ? (
            <p className="field-hint">No invitations yet. Use “Invite user” to add someone.</p>
          ) : (
            <div className="table-scroll">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Email</th>
                    <th scope="col">Role</th>
                    <th scope="col">Status</th>
                    <th scope="col">Sent</th>
                    <th scope="col">Expires</th>
                    <th scope="col"><span className="sr-only">Actions</span></th>
                  </tr>
                </thead>
                <tbody>
                  {data.invitations.map((i) => {
                    const open = i.status === 'pending' || i.status === 'expired'
                    const allowed = roles.includes(i.role)
                    return (
                      <tr key={i.id}>
                        <td>{i.email}</td>
                        <td>{ROLE_LABELS[i.role]}</td>
                        <td><span className={`badge ${INVITATION_TONE[i.status]}`}>{STATUS_LABEL[i.status]}</span></td>
                        <td>{formatDate(i.last_sent_at)}{i.send_count > 1 ? ` (×${i.send_count})` : ''}</td>
                        <td>{i.status === 'accepted' ? `Accepted ${formatDate(i.accepted_at)}` : formatDate(i.expires_at)}</td>
                        <td>
                          <div className="conv-actions">
                            {open && allowed && <Button size="sm" onClick={() => setDialog({ type: 'resend', invitation: i })}>Resend</Button>}
                            {open && allowed && i.status === 'pending' && <Button size="sm" variant="danger" onClick={() => setDialog({ type: 'cancel', invitation: i })}>Cancel</Button>}
                          </div>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {dialog?.type === 'create' && (
        <CreateWorkspaceDialog
          onClose={close}
          onCreated={(created) => {
            select(created.id)
            toast.success(`Workspace “${created.name}” created.`)
            close()
            reload()
          }}
        />
      )}
      {dialog?.type === 'invite' && <InviteDialog workspace={active} roles={roles} onClose={close} onSent={() => { refresh() }} />}
      {dialog?.type === 'role' && (
        <RoleDialog
          workspace={active}
          member={dialog.member}
          roles={roles}
          onClose={close}
          onSaved={() => {
            toast.success('Role updated.')
            close()
            refresh()
          }}
        />
      )}
      <ConfirmDialog
        open={dialog?.type === 'remove'}
        title={dialog?.member?.is_you ? `Leave “${active.name}”?` : `Remove ${dialog?.member?.full_name || dialog?.member?.email || ''}?`}
        confirmLabel={dialog?.member?.is_you ? 'Leave workspace' : 'Remove member'}
        busy={busy}
        error={actionError}
        onConfirm={() => perform(() => api.workspaces.removeMember(active.id, dialog.member.id), dialog.member.is_you ? 'You left the workspace.' : 'Member removed.')}
        onCancel={close}
      >
        {dialog?.member?.is_you
          ? 'You will immediately lose access to this workspace and its agents. Someone else must invite you to come back.'
          : 'They lose access to this workspace and its agents immediately. This can’t be undone, but you can invite them again.'}
      </ConfirmDialog>
      <ConfirmDialog
        open={dialog?.type === 'cancel'}
        title={`Cancel the invitation to ${dialog?.invitation?.email ?? ''}?`}
        confirmLabel="Cancel invitation"
        busy={busy}
        error={actionError}
        onConfirm={() => perform(() => api.workspaces.cancelInvitation(active.id, dialog.invitation.id), 'Invitation cancelled.')}
        onCancel={close}
      >
        The link they were sent stops working at once.
      </ConfirmDialog>
      <ConfirmDialog
        open={dialog?.type === 'resend'}
        title={`Resend the invitation to ${dialog?.invitation?.email ?? ''}?`}
        confirmLabel="Resend"
        tone="primary"
        busy={busy}
        error={actionError}
        onConfirm={async () => {
          setBusy(true)
          setActionError(null)
          try {
            const sent = await api.workspaces.resendInvitation(active.id, dialog.invitation.id)
            refresh()
            setDialog({ type: 'resent', result: sent })
          } catch (failure) {
            setActionError(messageOf(failure))
          } finally {
            setBusy(false)
          }
        }}
        onCancel={close}
      >
        A new single-use link replaces the old one, which stops working, and the expiry starts again.
      </ConfirmDialog>
      {dialog?.type === 'resent' && <InviteResultDialog result={dialog.result} title="Invitation resent" onClose={close} />}
    </div>
  )
}
