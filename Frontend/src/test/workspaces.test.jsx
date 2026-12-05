import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '../api/index.js'
import { activeWorkspace, pendingInvite } from '../utils/workspaces.js'
import { renderApp, resetApi } from './helpers.jsx'

vi.mock('../api/index.js', async (importOriginal) => (await import('./apiMock.js')).createApiModule(await importOriginal()))

const ALL = ['workspace:read', 'workspace:update', 'members:read', 'members:invite', 'members:manage', 'agents:read', 'agents:create', 'agents:update', 'agents:delete']
const PERSONAL = { id: 'w-personal', name: 'Ada’s workspace', is_personal: true, role: 'owner', permissions: ALL, member_count: 1, created_at: '2026-01-01T00:00:00Z' }
const TEAM = { id: 'w-team', name: 'Acme', is_personal: false, role: 'owner', permissions: ALL, member_count: 3, created_at: '2026-01-02T00:00:00Z' }
const member = (o = {}) => ({ id: 'm1', user_id: 'u1', email: 'ada@example.com', full_name: 'Ada Lovelace', role: 'owner', status: 'active', joined_at: '2026-01-02T00:00:00Z', is_you: true, ...o })
const MEMBERS = [member(), member({ id: 'm2', user_id: 'u2', email: 'bob@example.com', full_name: 'Bob Builder', role: 'member', is_you: false }), member({ id: 'm3', user_id: 'u3', email: 'dana@example.com', full_name: 'Dana', role: 'admin', is_you: false })]
const dlg = () => within(document.querySelector('dialog[open]'))
const invitation = (o = {}) => ({ id: 'i1', email: 'carol@example.com', role: 'viewer', status: 'pending', invited_by_name: 'Ada Lovelace', created_at: '2026-02-01T00:00:00Z', last_sent_at: '2026-02-01T00:00:00Z', expires_at: '2026-02-08T00:00:00Z', accepted_at: null, send_count: 1, ...o })

function useTeam({ workspace = TEAM, members = MEMBERS, invitations = [invitation()] } = {}) {
  activeWorkspace.set(workspace.id)
  vi.mocked(api.workspaces.list).mockResolvedValue([PERSONAL, workspace])
  vi.mocked(api.workspaces.members).mockResolvedValue(members)
  vi.mocked(api.workspaces.invitations).mockResolvedValue(invitations)
}

beforeEach(() => {
  resetApi()
  activeWorkspace.set(null)
  pendingInvite.clear()
  window.history.replaceState(null, '', '/')
})

describe('Users page', () => {
  it('shows only the personal workspace and yourself, with no way to invite', async () => {
    renderApp('/users')
    expect(await screen.findByText('This is your personal workspace')).toBeTruthy()
    const rows = within(await screen.findByRole('table')).getAllByRole('row').slice(1)
    expect(rows).toHaveLength(1)
    expect(rows[0].textContent).toContain('ada@example.com')
    expect(screen.queryByRole('button', { name: /Invite user/ })).toBeNull()
    expect(screen.getByRole('button', { name: 'New workspace' })).toBeTruthy()
    expect(screen.queryByText('Team management is not configured')).toBeNull()
    const nav = screen.getByRole('link', { name: /^Users/ })
    expect(nav.getAttribute('aria-label') ?? nav.textContent).not.toMatch(/soon/i)
  })

  it('lists the real members and invitations of the team workspace', async () => {
    useTeam()
    renderApp('/users')
    await screen.findByText('Bob Builder')
    const table = screen.getAllByRole('table')[0]
    await waitFor(() => expect(within(screen.getAllByRole('table')[0]).getAllByRole('row').length).toBe(4))
    expect(api.workspaces.members).toHaveBeenCalledWith('w-team', expect.any(Object), expect.any(Object))
    expect(table.textContent).toContain('Bob Builder')
    expect(table.textContent).toContain('Admin')
    const invites = screen.getAllByRole('table')[1]
    expect(invites.textContent).toContain('carol@example.com')
    expect(within(invites).getByText('Pending')).toBeTruthy()
    expect(screen.getByRole('button', { name: /Invite user/ })).toBeTruthy()
    expect(screen.getByRole('heading', { name: /Invitations \(1 pending\)/ })).toBeTruthy()
  })

  it('sends search and role filters to the server', async () => {
    const user = userEvent.setup()
    useTeam()
    renderApp('/users')
    await screen.findByText('Bob Builder')
    await user.type(screen.getByLabelText('Search members'), 'bob')
    await user.selectOptions(screen.getByRole('combobox', { name: 'Role' }), 'member')
    await waitFor(() => expect(vi.mocked(api.workspaces.members).mock.calls.at(-1)[1]).toMatchObject({ q: 'bob', role: 'member' }))
  })

  it('invites by email and says honestly that an email was sent', async () => {
    const user = userEvent.setup()
    useTeam()
    vi.mocked(api.workspaces.invite).mockResolvedValue({ ...invitation({ id: 'i2', email: 'new@example.com', role: 'member' }), delivery: 'email', dev_accept_url: null })
    renderApp('/users')
    await user.click(await screen.findByRole('button', { name: /Invite user/ }))
    await user.type(dlg().getByLabelText('Email'), 'new@example.com')
    await user.selectOptions(dlg().getByLabelText('Role'), 'member')
    await user.click(dlg().getByRole('button', { name: 'Send invitation' }))
    expect(await screen.findByText('Invitation emailed')).toBeTruthy()
    expect(api.workspaces.invite).toHaveBeenCalledWith('w-team', { email: 'new@example.com', role: 'member' })
    expect(screen.queryByLabelText('Invitation link')).toBeNull()
  })

  it('never claims an email was sent in development: it shows the link and says nothing was delivered', async () => {
    const user = userEvent.setup()
    useTeam()
    vi.mocked(api.workspaces.invite).mockResolvedValue({ ...invitation(), delivery: 'dev_link', dev_accept_url: 'http://localhost:5173/invitations/accept#token=abc' })
    renderApp('/users')
    await user.click(await screen.findByRole('button', { name: /Invite user/ }))
    await user.type(dlg().getByLabelText('Email'), 'carol@example.com')
    await user.click(screen.getByRole('button', { name: 'Send invitation' }))
    expect(await screen.findByText('No email was sent (development only)')).toBeTruthy()
    expect(screen.queryByText('Invitation emailed')).toBeNull()
    expect(screen.getByLabelText('Invitation link').value).toBe('http://localhost:5173/invitations/accept#token=abc')
  })

  it('shows the server’s honest error when email is not configured', async () => {
    const user = userEvent.setup()
    useTeam()
    vi.mocked(api.workspaces.invite).mockRejectedValue(new ApiError({ status: 503, code: 'email_not_configured', message: 'Email delivery is not configured on this server, so invitations cannot be sent.' }))
    renderApp('/users')
    await user.click(await screen.findByRole('button', { name: /Invite user/ }))
    await user.type(dlg().getByLabelText('Email'), 'x@example.com')
    await user.click(screen.getByRole('button', { name: 'Send invitation' }))
    expect(await screen.findByText(/Email delivery is not configured/)).toBeTruthy()
    expect(screen.queryByText('Invitation emailed')).toBeNull()
  })

  it('an admin is only offered the roles they may grant', async () => {
    const user = userEvent.setup()
    useTeam({ workspace: { ...TEAM, role: 'admin' }, members: [member({ role: 'admin' }), MEMBERS[1]] })
    renderApp('/users')
    await user.click(await screen.findByRole('button', { name: /Invite user/ }))
    const options = within(dlg().getByLabelText('Role')).getAllByRole('option').map((o) => o.textContent)
    expect(options).toEqual(['Member', 'Viewer'])
  })

  it('changes a member’s role', async () => {
    const user = userEvent.setup()
    useTeam()
    vi.mocked(api.workspaces.changeRole).mockResolvedValue({ ...MEMBERS[1], role: 'viewer' })
    renderApp('/users')
    const row = (await screen.findByText('Bob Builder')).closest('tr')
    await user.click(within(row).getByRole('button', { name: 'Change role' }))
    await user.selectOptions(dlg().getByLabelText('Role'), 'viewer')
    await user.click(screen.getByRole('button', { name: 'Save role' }))
    await waitFor(() => expect(api.workspaces.changeRole).toHaveBeenCalledWith('w-team', 'm2', 'viewer'))
    expect(await screen.findByText('Role updated.')).toBeTruthy()
  })

  it('does not offer actions on yourself, and removes others only after confirmation', async () => {
    const user = userEvent.setup()
    useTeam()
    vi.mocked(api.workspaces.removeMember).mockResolvedValue(undefined)
    renderApp('/users')
    const me = (await screen.findByText(/Ada Lovelace \(you\)/)).closest('tr')
    expect(within(me).queryByRole('button', { name: 'Change role' })).toBeNull()
    expect(within(me).getByRole('button', { name: 'Leave' })).toBeTruthy()
    const row = screen.getByText('Bob Builder').closest('tr')
    await user.click(within(row).getByRole('button', { name: 'Remove' }))
    expect(api.workspaces.removeMember).not.toHaveBeenCalled()
    await user.click(await screen.findByRole('button', { name: 'Remove member' }))
    await waitFor(() => expect(api.workspaces.removeMember).toHaveBeenCalledWith('w-team', 'm2'))
    expect(await screen.findByText('Member removed.')).toBeTruthy()
  })

  it('shows the last-owner rule when the server refuses', async () => {
    const user = userEvent.setup()
    useTeam()
    vi.mocked(api.workspaces.removeMember).mockRejectedValue(new ApiError({ status: 409, code: 'last_owner', message: 'A workspace must keep at least one owner. Make someone else an owner first.' }))
    renderApp('/users')
    const me = (await screen.findByText(/Ada Lovelace \(you\)/)).closest('tr')
    await user.click(within(me).getByRole('button', { name: 'Leave' }))
    await user.click(await screen.findByRole('button', { name: 'Leave workspace' }))
    expect(await screen.findByText(/at least one owner/)).toBeTruthy()
  })

  it('cancels and resends invitations', async () => {
    const user = userEvent.setup()
    useTeam()
    vi.mocked(api.workspaces.cancelInvitation).mockResolvedValue(undefined)
    vi.mocked(api.workspaces.resendInvitation).mockResolvedValue({ ...invitation({ send_count: 2 }), delivery: 'dev_link', dev_accept_url: 'http://localhost:5173/invitations/accept#token=new' })
    renderApp('/users')
    const row = (await screen.findByText('carol@example.com')).closest('tr')
    await user.click(within(row).getByRole('button', { name: 'Resend' }))
    await user.click(await within(document.querySelector('dialog[open]')).findByRole('button', { name: 'Resend' }))
    expect(await screen.findByText('No email was sent (development only)')).toBeTruthy()
    expect(api.workspaces.resendInvitation).toHaveBeenCalledWith('w-team', 'i1')
    await user.click(screen.getByRole('button', { name: 'Done' }))
    await user.click(within(screen.getByText('carol@example.com').closest('tr')).getByRole('button', { name: 'Cancel' }))
    await user.click(await screen.findByRole('button', { name: 'Cancel invitation' }))
    await waitFor(() => expect(api.workspaces.cancelInvitation).toHaveBeenCalledWith('w-team', 'i1'))
  })

  it('a viewer sees the team but has no management controls or invitation list', async () => {
    useTeam({ workspace: { ...TEAM, role: 'viewer', permissions: ['workspace:read', 'members:read', 'agents:read'] }, members: [member({ role: 'viewer' }), MEMBERS[1]] })
    renderApp('/users')
    expect(await screen.findByText('Bob Builder')).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Invite user/ })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Remove' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Change role' })).toBeNull()
    expect(api.workspaces.invitations).not.toHaveBeenCalled()
    expect(screen.getByText(/only owners and admins can invite/)).toBeTruthy()
  })

  it('shows an error with retry when the members cannot be loaded', async () => {
    useTeam()
    vi.mocked(api.workspaces.members).mockRejectedValueOnce(new ApiError({ status: 0, code: 'network', message: 'Could not reach the server.' }))
    renderApp('/users')
    expect(await screen.findByText('We couldn’t load the members')).toBeTruthy()
    await userEvent.click(screen.getByRole('button', { name: /try again/i }))
    expect(await screen.findByText('Bob Builder')).toBeTruthy()
  })

  it('creates a team workspace and switches to it', async () => {
    const user = userEvent.setup()
    vi.mocked(api.workspaces.create).mockImplementation(async (name) => {
      vi.mocked(api.workspaces.list).mockResolvedValue([PERSONAL, { ...TEAM, name }])
      vi.mocked(api.workspaces.members).mockResolvedValue([member()])
      return { ...TEAM, name }
    })
    renderApp('/users')
    await user.click(await screen.findByRole('button', { name: 'New workspace' }))
    await user.type(screen.getByLabelText('Workspace name'), 'Acme')
    await user.click(screen.getByRole('button', { name: 'Create workspace' }))
    expect(await screen.findByText('Workspace “Acme” created.')).toBeTruthy()
    expect(api.workspaces.create).toHaveBeenCalledWith('Acme')
    expect(activeWorkspace.get()).toBe('w-team')
    expect(await screen.findByRole('button', { name: /Invite user/ })).toBeTruthy()
  })
})

describe('Accepting an invitation', () => {
  const TOKEN = 'tok_abcdefghijklmnopqrstuvwxyz0123456789'
  const preview = { workspace_name: 'Acme', role: 'member', email: 'ada@example.com', expires_at: '2026-03-01T00:00:00Z', already_member: false }

  it('sends a signed-out visitor to sign in, keeps the token out of the URL and brings them back', async () => {
    const { router } = renderApp(`/invitations/accept#token=${TOKEN}`, { signedIn: false })
    await screen.findByRole('heading', { name: 'Welcome back' })
    expect(router.state.location.pathname).toBe('/login')
    expect(router.state.location.state.from).toBe('/invitations/accept')
    expect(window.location.href).not.toContain(TOKEN)
    expect(pendingInvite.get()).toBe(TOKEN)
    expect(api.workspaces.lookupInvitation).not.toHaveBeenCalled() // nothing is sent anywhere before sign-in
  })

  it('shows what the invitation is for and accepts it for the signed-in account', async () => {
    const user = userEvent.setup()
    vi.mocked(api.workspaces.lookupInvitation).mockResolvedValue(preview)
    vi.mocked(api.workspaces.acceptInvitation).mockResolvedValue({ workspace_id: 'w-team', workspace_name: 'Acme', role: 'member' })
    vi.mocked(api.workspaces.list).mockResolvedValue([PERSONAL, TEAM])
    vi.mocked(api.workspaces.members).mockResolvedValue(MEMBERS)
    vi.mocked(api.workspaces.invitations).mockResolvedValue([])
    const { router } = renderApp(`/invitations/accept#token=${TOKEN}`)
    expect(await screen.findByText('You have been invited to join “Acme”.')).toBeTruthy()
    expect(api.workspaces.lookupInvitation).toHaveBeenCalledWith(TOKEN, expect.any(Object))
    await user.click(screen.getByRole('button', { name: 'Accept invitation' }))
    await waitFor(() => expect(api.workspaces.acceptInvitation).toHaveBeenCalledWith(TOKEN))
    await waitFor(() => expect(router.state.location.pathname).toBe('/users'))
    expect(pendingInvite.get()).toBeNull() // single use: the stored token is gone
    expect(activeWorkspace.get()).toBe('w-team')
    expect(router.state.location.hash).toBe('')
  })

  it('explains an invitation sent to a different account', async () => {
    vi.mocked(api.workspaces.lookupInvitation).mockRejectedValue(new ApiError({ status: 403, code: 'invitation_wrong_account', message: 'This invitation was sent to a different email address. Sign in with the invited account.' }))
    renderApp(`/invitations/accept#token=${TOKEN}`)
    expect(await screen.findByText(/different email address/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Accept invitation' })).toBeNull()
  })

  it('reports expired or used invitations and forgets the token', async () => {
    vi.mocked(api.workspaces.lookupInvitation).mockRejectedValue(new ApiError({ status: 410, code: 'invitation_expired', message: 'This invitation has expired. Ask for a new one.' }))
    renderApp(`/invitations/accept#token=${TOKEN}`)
    expect(await screen.findByText('This invitation has expired. Ask for a new one.')).toBeTruthy()
    expect(screen.getByText('This invitation can’t be used')).toBeTruthy()
  })

  it('without a token it says so instead of guessing', async () => {
    renderApp('/invitations/accept')
    expect(await screen.findByText('No invitation found')).toBeTruthy()
    expect(api.workspaces.lookupInvitation).not.toHaveBeenCalled()
  })

  it('ignores malformed tokens in the link', async () => {
    renderApp('/invitations/accept#token=short')
    expect(await screen.findByText('No invitation found')).toBeTruthy()
    expect(pendingInvite.get()).toBeNull()
  })
})
