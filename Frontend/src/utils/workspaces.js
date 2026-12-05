// Workspace helpers: the active-workspace choice, role labels, and the invitation hand-off between signed-out and signed-in.
// None of this is authorization: the Backend re-checks every request. It only decides what the UI offers.

import { useSyncExternalStore } from 'react'
import { ApiError } from '../api/client.js'

export const ROLE_LABELS = { owner: 'Owner', admin: 'Admin', member: 'Member', viewer: 'Viewer' }
export const ROLE_HELP = {
  owner: 'Full control, including other owners and admins.',
  admin: 'Manages members, agents and settings (but not owners or admins).',
  member: 'Creates agents and manages their own.',
  viewer: 'Read-only access.',
}
export const INVITATION_TONE = { pending: 'badge-accent', accepted: 'badge-success', cancelled: '', expired: 'badge-warning' }

/** The roles the caller may hand out, mirroring the Backend rules (owner: all; admin: member and viewer). */
export function grantableRoles(role) {
  if (role === 'owner') return ['owner', 'admin', 'member', 'viewer']
  if (role === 'admin') return ['member', 'viewer']
  return []
}

/** May the caller change or remove a member who currently has `targetRole`? */
export function canManageRole(role, targetRole) {
  return role === 'owner' || (role === 'admin' && (targetRole === 'member' || targetRole === 'viewer'))
}

export const can = (workspace, permission) => Boolean(workspace?.permissions?.includes(permission))

// ---- the workspace the user is currently working in (a per-browser convenience; the server verifies membership each time)

const KEY = 'awaazai.workspace'
const listeners = new Set()

function read() {
  try {
    return globalThis.localStorage?.getItem(KEY) || null
  } catch {
    return null
  }
}

let activeId = read()

export const activeWorkspace = {
  get: () => activeId,
  /** null = the personal workspace */
  set(id) {
    activeId = id || null
    try {
      if (activeId) globalThis.localStorage?.setItem(KEY, activeId)
      else globalThis.localStorage?.removeItem(KEY)
    } catch {
      // storage unavailable: the choice just lasts until the page reloads
    }
    listeners.forEach((listener) => listener())
  },
  subscribe(listener) {
    listeners.add(listener)
    return () => listeners.delete(listener)
  },
}

export function useActiveWorkspaceId() {
  return useSyncExternalStore(activeWorkspace.subscribe, activeWorkspace.get)
}

// ---- invitation token hand-off. The link carries the token in the URL FRAGMENT (never sent to any server). A signed-out visitor
// is sent to sign in first, so the token waits in sessionStorage (this tab only, gone when it closes) and is removed after use.

const INVITE_KEY = 'awaazai.invite'

export const pendingInvite = {
  get() {
    try {
      return globalThis.sessionStorage?.getItem(INVITE_KEY) || null
    } catch {
      return null
    }
  },
  set(token) {
    try {
      globalThis.sessionStorage?.setItem(INVITE_KEY, token)
    } catch {
      // without storage the visitor must open the link again after signing in
    }
  },
  clear() {
    try {
      globalThis.sessionStorage?.removeItem(INVITE_KEY)
    } catch {
      // nothing to clear
    }
  },
}

/** The token from "#token=…" (or null). */
export function tokenFromHash(hash) {
  const value = new URLSearchParams((hash || '').replace(/^#/, '')).get('token')
  return value && /^[A-Za-z0-9_-]{20,200}$/.test(value) ? value : null
}

/** The server's own message for a failed request, or a generic one. */
export const messageOf = (failure) => (failure instanceof ApiError ? failure.message : 'Something went wrong. Please try again.')
