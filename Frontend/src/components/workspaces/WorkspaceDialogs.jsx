import { Copy } from 'lucide-react'
import { useRef, useState } from 'react'
import { api } from '../../api/index.js'
import { ROLE_HELP, ROLE_LABELS } from '../../utils/workspaces.js'
import { ErrorAlert } from '../ui/Alert.jsx'
import Alert from '../ui/Alert.jsx'
import Button from '../ui/Button.jsx'
import Field from '../ui/Field.jsx'
import Modal from '../ui/Modal.jsx'
import { useToast } from '../ui/ToastContext.js'

/** Runs `action`, ignoring a second click while one is in flight; shows the server's own error message. */
function useSubmit(action) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const inFlight = useRef(false)
  async function run(event) {
    event?.preventDefault()
    if (inFlight.current) return
    inFlight.current = true
    setBusy(true)
    setError(null)
    try {
      await action()
    } catch (failure) {
      setError(failure)
    } finally {
      inFlight.current = false
      setBusy(false)
    }
  }
  return { busy, error, run }
}

export function CreateWorkspaceDialog({ onClose, onCreated }) {
  const [name, setName] = useState('')
  const { busy, error, run } = useSubmit(async () => onCreated(await api.workspaces.create(name.trim())))
  return (
    <Modal title="Create a team workspace" onClose={onClose} busy={busy}>
      <form className="page-stack" style={{ gap: 'var(--space-4)' }} onSubmit={run} noValidate>
        <ErrorAlert error={error} />
        <Field label="Workspace name" value={name} onChange={(e) => setName(e.target.value)} maxLength={80} autoFocus disabled={busy} hint="You become its owner and can then invite people." />
        <div className="dialog-actions">
          <Button onClick={onClose} disabled={busy}>Cancel</Button>
          <Button type="submit" variant="primary" loading={busy} disabled={!name.trim()}>Create workspace</Button>
        </div>
      </form>
    </Modal>
  )
}

/** Says honestly how an invitation was delivered: emailed, or (development only) a link for the inviter to pass on. */
export function InviteResultDialog({ result, title, onClose }) {
  const toast = useToast()
  return (
    <Modal title={title} onClose={onClose}>
      <div className="page-stack" style={{ gap: 'var(--space-4)' }}>
        {result.delivery === 'email' ? (
          <Alert tone="success" title="Invitation emailed">An email with a single-use link was sent to {result.email}. It expires on {new Date(result.expires_at).toLocaleString()}.</Alert>
        ) : (
          <>
            <Alert tone="warning" title="No email was sent (development only)">
              Email delivery is not configured on this server, so nothing was delivered to {result.email}. Send them this single-use link yourself. It is shown only now and works only while signed in as {result.email}.
            </Alert>
            <input className="input" readOnly aria-label="Invitation link" value={result.dev_accept_url} onFocus={(e) => e.target.select()} />
            <Button
              icon={Copy}
              onClick={async () => {
                try {
                  await navigator.clipboard.writeText(result.dev_accept_url)
                  toast.success('Link copied.')
                } catch {
                  toast.error('Could not copy. Select the link and copy it manually.')
                }
              }}
            >
              Copy link
            </Button>
          </>
        )}
        <div className="dialog-actions">
          <Button variant="primary" onClick={onClose} autoFocus>Done</Button>
        </div>
      </div>
    </Modal>
  )
}

export function InviteDialog({ workspace, roles, onClose, onSent }) {
  const [email, setEmail] = useState('')
  const [role, setRole] = useState(roles.includes('member') ? 'member' : roles[0])
  const [result, setResult] = useState(null)
  const { busy, error, run } = useSubmit(async () => {
    const sent = await api.workspaces.invite(workspace.id, { email: email.trim(), role })
    setResult(sent)
    onSent()
  })

  if (result) return <InviteResultDialog result={result} title="Invitation created" onClose={onClose} />

  return (
    <Modal title={`Invite to ${workspace.name}`} onClose={onClose} busy={busy}>
      <form className="page-stack" style={{ gap: 'var(--space-4)' }} onSubmit={run} noValidate>
        <ErrorAlert error={error} />
        <Field label="Email" type="email" value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="off" autoFocus disabled={busy} />
        <Field label="Role" as="select" value={role} onChange={(e) => setRole(e.target.value)} disabled={busy} hint={ROLE_HELP[role]}>
          {roles.map((r) => <option key={r} value={r}>{ROLE_LABELS[r]}</option>)}
        </Field>
        <div className="dialog-actions">
          <Button onClick={onClose} disabled={busy}>Cancel</Button>
          <Button type="submit" variant="primary" loading={busy} disabled={!email.trim()}>Send invitation</Button>
        </div>
      </form>
    </Modal>
  )
}

export function RoleDialog({ workspace, member, roles, onClose, onSaved }) {
  const [role, setRole] = useState(member.role)
  const { busy, error, run } = useSubmit(async () => onSaved(await api.workspaces.changeRole(workspace.id, member.id, role)))
  return (
    <Modal title={`Change role for ${member.full_name || member.email}`} onClose={onClose} busy={busy}>
      <form className="page-stack" style={{ gap: 'var(--space-4)' }} onSubmit={run} noValidate>
        <ErrorAlert error={error} />
        <Field label="Role" as="select" value={role} onChange={(e) => setRole(e.target.value)} disabled={busy} hint={ROLE_HELP[role]} autoFocus>
          {roles.map((r) => <option key={r} value={r}>{ROLE_LABELS[r]}</option>)}
        </Field>
        <div className="dialog-actions">
          <Button onClick={onClose} disabled={busy}>Cancel</Button>
          <Button type="submit" variant="primary" loading={busy} disabled={role === member.role}>Save role</Button>
        </div>
      </form>
    </Modal>
  )
}
