import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '../api/index.js'
import { renderApp, resetApi } from './helpers.jsx'

vi.mock('../api/index.js', async (importOriginal) => (await import('./apiMock.js')).createApiModule(await importOriginal()))

beforeEach(resetApi)

const conv = (overrides = {}) => ({
  id: 'c1aaaaaa-0000-0000-0000-000000000001', session_id: 's1', agent_id: 'a1', agent_name: 'Alpha', status: 'completed',
  started_at: '2026-02-01T10:00:00Z', ended_at: '2026-02-01T10:01:15Z', duration_seconds: 75, message_count: 2, outcome: null, error_code: null,
  summary: null, has_recording: false, metadata: {}, created_at: '2026-02-01T10:00:00Z', updated_at: '2026-02-01T10:01:15Z', ...overrides,
})
const detail = (overrides = {}) => ({
  ...conv(),
  messages: [
    { id: 'm1', sequence_number: 1, role: 'user', content: 'Namaste, mujhe appointment chahiye. मुझे कल का समय चाहिए', timestamp: '2026-02-01T10:00:02Z', message_type: 'text', metadata: {} },
    { id: 'm2', sequence_number: 2, role: 'assistant', content: 'Sure! कल 10 baje theek hai?', timestamp: '2026-02-01T10:00:06Z', message_type: 'text', metadata: {} },
  ],
  tool_calls: [{ message_sequence: 2, name: 'book_slot', status: 'success' }, { message_sequence: 2, name: 'send_sms', status: 'error' }],
  workflow_runs: [{ id: 'w1', workflow_name: 'notify_team', trigger: 'call_ended', status: 'success', started_at: '2026-02-01T10:01:16Z', duration_ms: 400, error_code: null }],
  ...overrides,
})
const page = (items, total = items.length) => ({ items, total, limit: 20, offset: 0 })
const stats = (total) => ({ total, by_status: { in_progress: 0, completed: total, failed: 0, cancelled: 0 }, by_outcome: {}, total_messages: total * 2, average_duration_seconds: 75 })
const lastListCall = () => vi.mocked(api.conversations.list).mock.calls.at(-1)[0]
const openFirst = async (user) => user.click(await screen.findByRole('button', { name: 'Open conversation c1aaaaaa' }))

describe('Conversations', () => {
  it('lists the saved conversations with their real fields', async () => {
    vi.mocked(api.conversations.list).mockResolvedValue(page([conv(), conv({ id: 'c2bbbbbb-0000', status: 'failed', duration_seconds: 3, message_count: 1, agent_name: null, agent_id: null, outcome: 'unresolved' })]))
    vi.mocked(api.conversations.stats).mockResolvedValue(stats(2))
    renderApp('/conversations')
    const table = await screen.findByRole('table')
    const rows = within(table).getAllByRole('row').slice(1)
    expect(rows).toHaveLength(2)
    expect(within(rows[0]).getByText('c1aaaaaa')).toBeTruthy()
    expect(within(rows[0]).getByText('Alpha')).toBeTruthy()
    expect(within(rows[0]).getByText('1m 15s')).toBeTruthy()
    expect(within(rows[0]).getByText('Completed')).toBeTruthy()
    expect(within(rows[1]).getByText('Failed')).toBeTruthy()
    expect(within(rows[1]).getByText('Unresolved')).toBeTruthy()
    expect(within(rows[1]).getByText('No agent')).toBeTruthy()
    const nav = screen.getByRole('link', { name: /^Conversations/ })
    expect(nav.getAttribute('aria-label') ?? nav.textContent).not.toMatch(/soon/i) // no longer a placeholder in the sidebar
  })

  it('shows an error with a working retry', async () => {
    vi.mocked(api.conversations.list).mockRejectedValueOnce(new ApiError({ status: 0, code: 'network', message: 'Could not reach the server.' }))
    renderApp('/conversations')
    expect(await screen.findByText('We couldn’t load your conversations')).toBeTruthy()
    expect(screen.getByText('Could not reach the server.')).toBeTruthy()
    vi.mocked(api.conversations.list).mockResolvedValue(page([conv()]))
    await userEvent.click(screen.getByRole('button', { name: /try again/i }))
    expect(await screen.findByRole('table')).toBeTruthy()
  })

  it('says no conversation matches when filters hide everything, and clears them', async () => {
    const user = userEvent.setup()
    renderApp('/conversations')
    await screen.findByText('No conversations yet')
    await user.selectOptions(screen.getByLabelText('Status'), 'failed')
    expect(await screen.findByText('No conversations match')).toBeTruthy()
    expect(lastListCall()).toMatchObject({ status: 'failed', offset: 0 })
    await user.click(screen.getByRole('button', { name: 'Clear filters' }))
    expect(await screen.findByText('No conversations yet')).toBeTruthy()
  })

  it('sends the search, sort and pagination to the server', async () => {
    const user = userEvent.setup()
    const items = Array.from({ length: 20 }, (_, i) => conv({ id: `c${i}`.padEnd(36, '0') }))
    vi.mocked(api.conversations.list).mockResolvedValue(page(items, 45))
    vi.mocked(api.conversations.stats).mockResolvedValue(stats(45))
    renderApp('/conversations')
    await screen.findByRole('table')
    expect(screen.getByText('Showing 1–20 of 45')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: /next/i }))
    await waitFor(() => expect(lastListCall()).toMatchObject({ offset: 20, limit: 20 }))
    await user.selectOptions(screen.getByLabelText('Sort by'), 'duration')
    await waitFor(() => expect(lastListCall()).toMatchObject({ sort: 'duration', offset: 0 }))
    await user.type(screen.getByLabelText('Search conversations'), 'alpha')
    await waitFor(() => expect(lastListCall()).toMatchObject({ q: 'alpha', offset: 0 }))
  })

  it('opens a conversation and shows the transcript in order with tools and workflows', async () => {
    const user = userEvent.setup()
    vi.mocked(api.conversations.list).mockResolvedValue(page([conv()]))
    vi.mocked(api.conversations.get).mockResolvedValue(detail({ summary: 'Caller booked an appointment.' }))
    renderApp('/conversations')
    await openFirst(user)
    const messages = await screen.findByRole('list', { name: 'Messages' })
    const items = within(messages).getAllByRole('listitem')
    expect(items[0].textContent).toContain('Namaste, mujhe appointment chahiye. मुझे कल का समय चाहिए')
    expect(items[1].textContent).toContain('Sure! कल 10 baje theek hai?')
    expect(items[0].className).toContain('conv-user')
    expect(items[1].className).toContain('conv-assistant')
    expect(screen.getByText('Caller booked an appointment.')).toBeTruthy()
    expect(screen.getByText('book_slot').closest('li').textContent).toContain('Succeeded')
    expect(screen.getByText('send_sms').closest('li').textContent).toContain('Failed')
    expect(screen.getByText('notify_team')).toBeTruthy()
    const dialog = within(document.querySelector('dialog'))
    expect(dialog.getByText('None')).toBeTruthy() // no recording: never claimed
    expect(dialog.getByText('Not determined')).toBeTruthy() // no outcome: never invented
  })

  it('copies the transcript and reports a blocked clipboard honestly', async () => {
    const user = userEvent.setup()
    vi.mocked(api.conversations.list).mockResolvedValue(page([conv()]))
    vi.mocked(api.conversations.get).mockResolvedValue(detail())
    renderApp('/conversations')
    await openFirst(user)
    await screen.findByRole('list', { name: 'Messages' })
    const writeText = vi.fn().mockRejectedValueOnce(new Error('denied')).mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    await user.click(screen.getByRole('button', { name: /copy/i }))
    expect(await screen.findByText(/Could not copy/)).toBeTruthy()
    await user.click(screen.getByRole('button', { name: /copy/i }))
    await waitFor(() => expect(writeText).toHaveBeenCalledTimes(2))
    const text = writeText.mock.calls[1][0]
    expect(text).toContain('User: Namaste, mujhe appointment chahiye')
    expect(text.indexOf('User:')).toBeLessThan(text.indexOf('Assistant:'))
  })

  it('represents an empty failed conversation and an incomplete save accurately', async () => {
    const user = userEvent.setup()
    const failed = conv({ status: 'failed', error_code: 'llm_timeout', message_count: 0, duration_seconds: 4, metadata: { unsaved_writes: 2 } })
    vi.mocked(api.conversations.list).mockResolvedValue(page([failed]))
    vi.mocked(api.conversations.get).mockResolvedValue({ ...detail(), ...failed, messages: [], tool_calls: [], workflow_runs: [] })
    renderApp('/conversations')
    await openFirst(user)
    expect(await screen.findByText('No messages were saved for this conversation.')).toBeTruthy()
    expect(screen.getByText('The AI provider did not answer in time.')).toBeTruthy()
    expect(screen.getByText('Part of this conversation could not be saved')).toBeTruthy()
  })

  it('shows a not-found error when another account’s conversation is requested', async () => {
    const user = userEvent.setup()
    vi.mocked(api.conversations.list).mockResolvedValue(page([conv()]))
    vi.mocked(api.conversations.get).mockRejectedValue(new ApiError({ status: 404, code: 'not_found', message: 'Conversation not found' }))
    renderApp('/conversations')
    await openFirst(user)
    expect(await screen.findByText('Conversation not found')).toBeTruthy()
    expect(screen.queryByRole('list', { name: 'Messages' })).toBeNull()
  })

  it('deletes a conversation after confirmation and refreshes the list', async () => {
    const user = userEvent.setup()
    vi.mocked(api.conversations.list).mockResolvedValue(page([conv()]))
    vi.mocked(api.conversations.get).mockResolvedValue(detail())
    renderApp('/conversations')
    await openFirst(user)
    await screen.findByRole('list', { name: 'Messages' })
    await user.click(screen.getByRole('button', { name: 'Delete' }))
    vi.mocked(api.conversations.list).mockResolvedValue(page([]))
    await user.click(await screen.findByRole('button', { name: 'Delete conversation' }))
    await waitFor(() => expect(api.conversations.remove).toHaveBeenCalledWith('c1aaaaaa-0000-0000-0000-000000000001'))
    expect(await screen.findByText('No conversations yet')).toBeTruthy()
  })
})
