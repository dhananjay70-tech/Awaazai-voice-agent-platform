import { session } from '../auth/session.js'
import { authApi } from './auth.js'
import { agentsApi } from './agents.js'
import { agentTestsApi } from './agentTests.js'
import { analyticsApi } from './analytics.js'
import { conversationsApi } from './conversations.js'
import { createClient, resolveApiBaseUrl } from './client.js'
import { integrationsApi } from './integrations.js'
import { knowledgeApi } from './knowledge.js'
import { toolsApi } from './tools.js'
import { workflowsApi } from './workflows.js'
import { usersApi } from './users.js'
import { workspacesApi } from './workspaces.js'
import { telephonyApi } from './telephony.js'
import { voiceAgentApi } from './voiceAgent.js'

// VITE_API_URL is the documented variable (a bare origin like https://api.example.com works: /api/v1 is appended).
// VITE_API_BASE_URL is still accepted for backwards compatibility.
export const API_BASE_URL = resolveApiBaseUrl(import.meta.env.VITE_API_URL || import.meta.env.VITE_API_BASE_URL)

export const client = createClient({
  baseUrl: API_BASE_URL,
  getToken: session.getToken,
  onUnauthorized: () => session.expire(),
})

export const api = {
  auth: authApi(client),
  users: usersApi(client),
  agents: agentsApi(client),
  agentTests: agentTestsApi(client),
  analytics: analyticsApi(client),
  conversations: conversationsApi(client),
  knowledge: knowledgeApi(client),
  integrations: integrationsApi(client),
  tools: toolsApi(client),
  workflows: workflowsApi(client),
  voiceAgent: voiceAgentApi(client),
  telephony: telephonyApi(client),
  workspaces: workspacesApi(client),
}

export { ApiError, fieldErrorsFrom, isAbortError } from './client.js'
