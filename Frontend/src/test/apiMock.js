import { vi } from 'vitest'

/** Replaces the real `api` object (src/api/index.js) with mock functions; everything else in the module is kept. */
export function createApiModule(actual) {
  return {
    ...actual,
    api: {
      auth: { login: vi.fn(), register: vi.fn() },
      users: { me: vi.fn() },
      workspaces: { list: vi.fn(), current: vi.fn(), create: vi.fn(), rename: vi.fn(), members: vi.fn(), changeRole: vi.fn(), removeMember: vi.fn(), invitations: vi.fn(), invite: vi.fn(), resendInvitation: vi.fn(), cancelInvitation: vi.fn(), lookupInvitation: vi.fn(), acceptInvitation: vi.fn() },
      telephony: {
        config: vi.fn(),
        connections: vi.fn(),
        connection: vi.fn(),
        connect: vi.fn(),
        verify: vi.fn(),
        disconnect: vi.fn(),
        numbers: vi.fn(),
        sync: vi.fn(),
        search: vi.fn(),
        buy: vi.fn(),
        addOwnNumber: vi.fn(),
        verifyNumber: vi.fn(),
        testRouting: vi.fn(),
        update: vi.fn(),
        forget: vi.fn(),
        calls: vi.fn(),
      },
      agentTests: { list: vi.fn(), get: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn(), run: vi.fn(), runBatch: vi.fn(), runs: vi.fn(), getRun: vi.fn() },
      analytics: { overview: vi.fn(), activity: vi.fn(), tests: vi.fn(), tools: vi.fn(), agent: vi.fn() },
      conversations: { list: vi.fn(), stats: vi.fn(), get: vi.fn(), remove: vi.fn() },
      agents: { list: vi.fn(), get: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn() },
      knowledge: { status: vi.fn(), list: vi.fn(), get: vi.fn(), chunks: vi.fn(), upload: vi.fn(), addWebsite: vi.fn(), reprocess: vi.fn(), remove: vi.fn(), search: vi.fn(), attach: vi.fn(), detach: vi.fn() },
      tools: { catalog: vi.fn(), list: vi.fn(), get: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn(), enable: vi.fn(), disable: vi.fn(), validate: vi.fn(), test: vi.fn(), executions: vi.fn(), connect: vi.fn(), revalidate: vi.fn(), disconnect: vi.fn(), attach: vi.fn(), detach: vi.fn() },
      workflows: { catalog: vi.fn(), list: vi.fn(), get: vi.fn(), create: vi.fn(), update: vi.fn(), remove: vi.fn(), enable: vi.fn(), disable: vi.fn(), duplicate: vi.fn(), validate: vi.fn(), run: vi.fn(), executions: vi.fn(), execution: vi.fn(), cancel: vi.fn() },
      voiceAgent: { status: vi.fn(), llmStatus: vi.fn(), voices: vi.fn(), previewVoice: vi.fn(), createSession: vi.fn(), endSession: vi.fn() },
      integrations: { catalog: vi.fn(), connect: vi.fn(), revalidate: vi.fn(), disconnect: vi.fn() },
    },
  }
}
