// Workspaces, members and invitations. The server decides every permission; a workspace you are not in answers 404.
//
// Workspace: { id, name, is_personal, role: 'owner'|'admin'|'member'|'viewer' (yours), permissions: [string], member_count, created_at }
// Member: { id (membership id), user_id, email, full_name|null, role, status: 'active', joined_at, is_you }
// Invitation: { id, email, role, status: 'pending'|'accepted'|'cancelled'|'expired', invited_by_name|null, created_at, last_sent_at, expires_at, accepted_at|null, send_count }
// Creating / resending answers an Invitation plus { delivery: 'email'|'dev_link', dev_accept_url|null }. dev_accept_url exists ONLY in
// development when email is not configured (nothing was emailed); it is never part of a list.
// Error codes: forbidden, email_not_configured, email_delivery_failed, invitation_exists, already_member, last_owner, personal_workspace,
// workspace_limit, invitation_invalid, invitation_expired, invitation_wrong_account.

export function workspacesApi(client) {
  const ws = (id) => `/workspaces/${encodeURIComponent(id)}`
  return {
    list(options) {
      return client.get('/workspaces', options)
    },
    current(options) {
      return client.get('/workspaces/current', options)
    },
    create(name, options) {
      return client.post('/workspaces', { name }, options)
    },
    rename(id, name, options) {
      return client.patch(ws(id), { name }, options)
    },
    members(id, { q, role, status } = {}, options) {
      return client.get(`${ws(id)}/members`, { ...options, query: { q: q || undefined, role: role || undefined, status: status || undefined } })
    },
    changeRole(id, memberId, role, options) {
      return client.patch(`${ws(id)}/members/${encodeURIComponent(memberId)}`, { role }, options)
    },
    removeMember(id, memberId, options) {
      return client.delete(`${ws(id)}/members/${encodeURIComponent(memberId)}`, options)
    },
    invitations(id, options) {
      return client.get(`${ws(id)}/invitations`, options)
    },
    invite(id, { email, role }, options) {
      return client.post(`${ws(id)}/invitations`, { email, role }, options)
    },
    resendInvitation(id, invitationId, options) {
      return client.post(`${ws(id)}/invitations/${encodeURIComponent(invitationId)}/resend`, undefined, options)
    },
    cancelInvitation(id, invitationId, options) {
      return client.delete(`${ws(id)}/invitations/${encodeURIComponent(invitationId)}`, options)
    },
    lookupInvitation(token, options) {
      return client.post('/invitations/lookup', { token }, options)
    },
    acceptInvitation(token, options) {
      return client.post('/invitations/accept', { token }, options)
    },
  }
}
