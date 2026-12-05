import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '../api/index.js'
import { knowledge, makeSource, renderApp, resetApi } from './helpers.jsx'

vi.mock('../api/index.js', async (importOriginal) => (await import('./apiMock.js')).createApiModule(await importOriginal()))

beforeEach(resetApi)
afterEach(() => vi.useRealTimers())

const seed = (...sources) => sources.forEach((source) => knowledge.sources.set(source.id, source))
const sourceList = () => screen.findByRole('list', { name: 'Knowledge sources' })
const rowOf = async (name) => (await screen.findByText(name)).closest('li')
const fileInput = () => screen.getByTestId('kb-file-input')
const textFile = (name = 'faq.txt', content = 'Refunds are accepted within 30 days.') => new File([content], name, { type: 'text/plain' })

describe('knowledge page: sources', () => {
  it('shows an honest empty state and the real controls (no Soon buttons)', async () => {
    renderApp('/knowledge')
    expect(await screen.findByRole('heading', { name: 'No knowledge sources yet' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Upload document' }).hasAttribute('disabled')).toBe(false)
    expect(screen.getByRole('button', { name: 'Add website' }).hasAttribute('disabled')).toBe(false)
    expect(screen.queryAllByRole('button').filter((button) => /Soon/.test(button.textContent))).toHaveLength(0)
    expect(screen.queryByText(/not connected yet/)).toBeNull()
    expect(screen.getByRole('button', { name: 'Search' }).hasAttribute('disabled')).toBe(true) // nothing to search yet
  })

  it('lists every source with its type, size, sections and status, and failures explain themselves', async () => {
    seed(
      makeSource({ id: 's1', name: 'faq.txt', status: 'ready', chunk_count: 3, agent_ids: ['a1', 'a2'] }),
      makeSource({ id: 's2', name: 'Pricing page', kind: 'website', url: 'https://example.com/pricing', filename: null, content_type: 'text/html', size_bytes: null, status: 'processing', chunk_count: 0 }),
      makeSource({ id: 's3', name: 'broken.pdf', status: 'failed', chunk_count: 0, error_message: 'This PDF is password protected.' }),
      makeSource({ id: 's4', name: 'new.csv', status: 'queued', chunk_count: 0 }),
    )
    renderApp('/knowledge')
    const list = await sourceList()
    expect(within(list).getAllByRole('listitem')).toHaveLength(4)
    const ready = await rowOf('faq.txt')
    expect(within(ready).getByLabelText('Status: Ready')).toBeTruthy()
    expect(ready.textContent).toContain('3 sections')
    await waitFor(() => expect(ready.textContent).toMatch(/Used by (Alpha, Beta|2 agents)/))
    await waitFor(() => expect(ready.textContent).toContain('Used by Alpha, Beta')) // agents are named once they load
    expect(within(await rowOf('Pricing page')).getByLabelText('Status: Processing')).toBeTruthy()
    expect((await rowOf('Pricing page')).textContent).toContain('https://example.com/pricing')
    const failed = await rowOf('broken.pdf')
    expect(within(failed).getByLabelText('Status: Failed')).toBeTruthy()
    expect(failed.textContent).toContain('This PDF is password protected.')
    expect(within(await rowOf('new.csv')).getByLabelText('Status: Queued')).toBeTruthy()
  })

  it('shows an error state with a retry when the list cannot be loaded', async () => {
    vi.mocked(api.knowledge.list).mockRejectedValueOnce(new ApiError({ status: 503, code: 'database_unavailable', message: 'The database is not available' }))
    const user = userEvent.setup()
    renderApp('/knowledge')
    expect(await screen.findByText('The database is not available')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByRole('heading', { name: 'No knowledge sources yet' })).toBeTruthy()
  })
})

describe('uploading documents', () => {
  it('uploads a file, shows it queued, then ready once indexing finishes', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    renderApp('/knowledge')
    await screen.findByRole('heading', { name: 'No knowledge sources yet' })
    await user.upload(fileInput(), textFile())

    expect(api.knowledge.upload).toHaveBeenCalledTimes(1)
    expect(vi.mocked(api.knowledge.upload).mock.calls[0][0].name).toBe('faq.txt')
    const row = await rowOf('faq.txt')
    expect(within(row).getByLabelText('Status: Queued')).toBeTruthy()
    expect(await screen.findByText(/“faq.txt” uploaded. Indexing has started./)).toBeTruthy()

    await act(() => vi.advanceTimersByTimeAsync(2100)) // the list refreshes by itself while work is pending
    await waitFor(() => expect(within(row).getByLabelText('Status: Ready')).toBeTruthy())
    expect(row.textContent).toContain('2 sections')
  })

  it('shows a failed indexing result without any manual refresh', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    knowledge.nextStatus = 'failed'
    const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime })
    renderApp('/knowledge')
    await screen.findByRole('heading', { name: 'No knowledge sources yet' })
    await user.upload(fileInput(), textFile('notes.txt'))
    await act(() => vi.advanceTimersByTimeAsync(2100))
    const row = await rowOf('notes.txt')
    await waitFor(() => expect(within(row).getByLabelText('Status: Failed')).toBeTruthy())
    expect(row.textContent).toContain('Processing failed unexpectedly')
  })

  it('refuses a wrong file type or an oversized file before sending anything', async () => {
    const user = userEvent.setup({ applyAccept: false })
    renderApp('/knowledge')
    await screen.findByRole('heading', { name: 'No knowledge sources yet' })
    await user.upload(fileInput(), new File(['MZ'], 'virus.exe'))
    expect((await screen.findByRole('alert')).textContent).toMatch(/Only PDF, TXT and CSV/)
    const big = new File(['x'], 'big.pdf')
    Object.defineProperty(big, 'size', { value: 11 * 1024 * 1024 })
    await user.upload(fileInput(), big)
    expect((await screen.findByRole('alert')).textContent).toMatch(/The limit is 10.0 MB/)
    await user.upload(fileInput(), new File([], 'empty.txt'))
    expect((await screen.findByRole('alert')).textContent).toMatch(/empty/)
    expect(api.knowledge.upload).not.toHaveBeenCalled()
  })

  it('explains a missing embedding key up front and blocks adding content that could not be indexed', async () => {
    knowledge.configured = false
    renderApp('/knowledge')
    const alert = await screen.findByText('Knowledge base setup needed')
    expect(alert.closest('.alert').textContent).toMatch(/GEMINI_API_KEY=your-key to Backend\/\.env/)
    expect(screen.getByRole('button', { name: 'Upload document' }).hasAttribute('disabled')).toBe(true)
    expect(screen.getByRole('button', { name: 'Add website' }).hasAttribute('disabled')).toBe(true)
    expect(screen.getByLabelText('Website address').hasAttribute('disabled')).toBe(true)
  })

  it('a setup failure that only shows up on upload becomes the setup message, not an error on the page', async () => {
    knowledge.rejectNext = new ApiError({ status: 503, code: 'embedding_not_configured', message: 'Knowledge base embeddings are not configured.' })
    const user = userEvent.setup()
    renderApp('/knowledge')
    await screen.findByRole('heading', { name: 'No knowledge sources yet' })
    await user.upload(fileInput(), textFile())
    expect(await screen.findByText('Knowledge base setup needed')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Upload document' }).hasAttribute('disabled')).toBe(true)
  })

  it('shows what the server said when an upload is refused for another reason, and the next attempt works', async () => {
    knowledge.rejectNext = new ApiError({ status: 413, code: 'file_too_large', message: 'The file is too large. The limit is 10 MB.' })
    const user = userEvent.setup()
    renderApp('/knowledge')
    await screen.findByRole('heading', { name: 'No knowledge sources yet' })
    await user.upload(fileInput(), textFile())
    expect((await screen.findByRole('alert')).textContent).toBe('The file is too large. The limit is 10 MB.')
    await user.upload(fileInput(), textFile('second.txt'))
    expect(await rowOf('second.txt')).toBeTruthy()
    expect(screen.queryByText(/too large/)).toBeNull()
  })
})

describe('adding websites', () => {
  it('adds a website by address', async () => {
    const user = userEvent.setup()
    renderApp('/knowledge')
    await screen.findByRole('heading', { name: 'No knowledge sources yet' })
    await user.type(screen.getByLabelText('Website address'), 'https://example.com/faq')
    await user.click(screen.getByRole('button', { name: 'Add website' }))
    expect(api.knowledge.addWebsite).toHaveBeenCalledWith({ url: 'https://example.com/faq', agentId: undefined })
    const row = await rowOf('https://example.com/faq')
    expect(within(row).getByLabelText('Status: Queued')).toBeTruthy()
    expect(screen.getByLabelText('Website address').value).toBe('') // cleared for the next one
  })

  it('rejects an address that cannot be a web page without calling the server', async () => {
    const user = userEvent.setup()
    renderApp('/knowledge')
    await screen.findByRole('heading', { name: 'No knowledge sources yet' })
    for (const bad of ['', 'example.com', 'file:///etc/passwd', 'https://user:pw@example.com']) {
      await user.clear(screen.getByLabelText('Website address'))
      if (bad) await user.type(screen.getByLabelText('Website address'), bad)
      await user.click(screen.getByRole('button', { name: 'Add website' }))
      expect((await screen.findAllByRole('alert')).length).toBeGreaterThan(0)
    }
    expect(api.knowledge.addWebsite).not.toHaveBeenCalled()
  })

  it('shows the server reason when an address is blocked as internal', async () => {
    knowledge.rejectNext = new ApiError({ status: 422, code: 'url_not_allowed', message: 'Internal or local addresses are not allowed.' })
    const user = userEvent.setup()
    renderApp('/knowledge')
    await screen.findByRole('heading', { name: 'No knowledge sources yet' })
    await user.type(screen.getByLabelText('Website address'), 'http://localhost:8000/admin')
    await user.click(screen.getByRole('button', { name: 'Add website' }))
    expect((await screen.findByRole('alert')).textContent).toBe('Internal or local addresses are not allowed.')
    expect(screen.getByLabelText('Website address').getAttribute('aria-invalid')).toBe('true') // the address is the problem
    expect(screen.getByLabelText('Website address').value).toBe('http://localhost:8000/admin') // kept so it can be corrected
  })
})

describe('website errors that are not about the address', () => {
  it('does not paint the address red for a service problem', async () => {
    knowledge.rejectNext = new ApiError({ status: 502, code: 'embedding_failed', message: 'The embedding provider failed. Please try again.' })
    const user = userEvent.setup()
    renderApp('/knowledge')
    await screen.findByRole('heading', { name: 'No knowledge sources yet' })
    await user.type(screen.getByLabelText('Website address'), 'https://example.com/faq')
    await user.click(screen.getByRole('button', { name: 'Add website' }))
    expect((await screen.findByRole('alert')).textContent).toBe('The embedding provider failed. Please try again.')
    expect(screen.getByLabelText('Website address').getAttribute('aria-invalid')).toBeNull()
  })
})

describe('managing sources', () => {
  it('opens a source to show its extracted text and indexed sections', async () => {
    seed(makeSource({ id: 's1', name: 'faq.txt' }))
    const user = userEvent.setup()
    renderApp('/knowledge')
    await user.click(await screen.findByRole('button', { name: 'View faq.txt' }))
    const dialog = await screen.findByRole('dialog', { name: 'faq.txt' })
    expect(await within(dialog).findByText(/Extracted text of faq.txt/)).toBeTruthy()
    const sections = within(dialog).getByRole('list', { name: 'Indexed sections' })
    expect(within(sections).getByText('Refunds are accepted within 30 days.')).toBeTruthy()
    await user.click(within(dialog).getByRole('button', { name: 'Close' }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'faq.txt' })).toBeNull())
  })

  it('deletes only after confirmation, and keeps the source when cancelled', async () => {
    seed(makeSource({ id: 's1', name: 'faq.txt' }), makeSource({ id: 's2', name: 'prices.csv' }))
    const user = userEvent.setup()
    renderApp('/knowledge')
    await user.click(await screen.findByRole('button', { name: 'Delete faq.txt' }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Cancel' }))
    expect(api.knowledge.remove).not.toHaveBeenCalled()
    expect(await rowOf('faq.txt')).toBeTruthy()

    await user.click(screen.getByRole('button', { name: 'Delete faq.txt' }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete source' }))
    await waitFor(() => expect(screen.queryByText('faq.txt')).toBeNull())
    expect(api.knowledge.remove).toHaveBeenCalledWith('s1')
    expect(knowledge.sources.has('s1')).toBe(false)
    expect(await rowOf('prices.csv')).toBeTruthy()
  })

  it('reports a failed delete inside the dialog and leaves the source in place', async () => {
    seed(makeSource({ id: 's1', name: 'faq.txt' }))
    knowledge.rejectNext = new ApiError({ status: 404, code: 'not_found', message: 'Knowledge source not found' })
    const user = userEvent.setup()
    renderApp('/knowledge')
    await user.click(await screen.findByRole('button', { name: 'Delete faq.txt' }))
    await user.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Delete source' }))
    expect(await within(screen.getByRole('dialog')).findByText('Knowledge source not found')).toBeTruthy()
    expect(await rowOf('faq.txt')).toBeTruthy()
  })

  it('reprocesses a source, which goes back to queued, and blocks reprocessing while work is pending', async () => {
    seed(makeSource({ id: 's1', name: 'faq.txt', status: 'failed', error_message: 'Processing failed unexpectedly. Please try again.' }), makeSource({ id: 's2', name: 'busy.txt', status: 'processing', updated_at: new Date().toISOString() }))
    const user = userEvent.setup()
    renderApp('/knowledge')
    expect(within(await rowOf('busy.txt')).getByRole('button', { name: 'Reprocess busy.txt' }).hasAttribute('disabled')).toBe(true)
    await user.click(await screen.findByRole('button', { name: 'Reprocess faq.txt' }))
    expect(api.knowledge.reprocess).toHaveBeenCalledWith('s1')
    await waitFor(async () => expect(within(await rowOf('faq.txt')).getByLabelText(/Status: (Queued|Ready)/)).toBeTruthy())
    expect((await rowOf('faq.txt')).textContent).not.toContain('Processing failed')
  })

  it('lets a source that has been stuck in processing for a long time be reprocessed', async () => {
    seed(makeSource({ id: 's1', name: 'lost.txt', status: 'processing', updated_at: new Date(Date.now() - 30 * 60 * 1000).toISOString() }))
    const user = userEvent.setup()
    renderApp('/knowledge')
    const button = within(await rowOf('lost.txt')).getByRole('button', { name: 'Reprocess lost.txt' })
    expect(button.hasAttribute('disabled')).toBe(false)
    await user.click(button)
    expect(api.knowledge.reprocess).toHaveBeenCalledWith('s1')
  })

  it('shows a toast when an action fails', async () => {
    seed(makeSource({ id: 's1', name: 'faq.txt', status: 'ready' }))
    knowledge.rejectNext = new ApiError({ status: 409, code: 'knowledge_source_busy', message: 'This source is still being processed.' })
    const user = userEvent.setup()
    renderApp('/knowledge')
    await user.click(await screen.findByRole('button', { name: 'Reprocess faq.txt' }))
    expect(await screen.findByText('This source is still being processed.')).toBeTruthy()
  })
})

describe('searching knowledge', () => {
  it('shows matching passages with their source and score', async () => {
    seed(makeSource({ id: 's1', name: 'faq.txt' }))
    const user = userEvent.setup()
    renderApp('/knowledge')
    await screen.findByRole('list', { name: 'Knowledge sources' })
    await user.type(screen.getByRole('searchbox', { name: 'Search question' }), 'refund policy')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    const results = await screen.findByRole('list', { name: 'Search results' })
    expect(within(results).getByText('Answer about refund policy')).toBeTruthy()
    expect(within(results).getByText(/faq.txt · 72% match/)).toBeTruthy()
    expect(api.knowledge.search).toHaveBeenCalledWith({ query: 'refund policy', agentId: undefined }, expect.anything())
  })

  it('shows the section, what the question was narrowed to, and flags a combined figure', async () => {
    seed(makeSource({ id: 's1', name: 'profile.pdf' }))
    knowledge.searchResult = {
      searched_sources: 1,
      focus: ['LeetCode'],
      results: [{ chunk_id: 'c1', source_id: 's1', source_name: 'profile.pdf', chunk_index: 5, section: 'Awards', evidence: 'combined', score: 0.61, content: 'Solved 600+ problems across LeetCode, Codeforces. [combined figure covering LeetCode and Codeforces: not specific to LeetCode]' }],
    }
    const user = userEvent.setup()
    renderApp('/knowledge')
    await screen.findByRole('list', { name: 'Knowledge sources' })
    await user.type(screen.getByRole('searchbox', { name: 'Search question' }), 'leetcode total')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    const results = await screen.findByRole('list', { name: 'Search results' })
    expect(within(results).getByText(/profile\.pdf · Awards · 61% match · combined figure/)).toBeTruthy()
    expect(screen.getByText('Showing facts about LeetCode only.')).toBeTruthy()
  })

  it('says so when nothing relevant is found, and when the search fails', async () => {
    seed(makeSource({ id: 's1', name: 'faq.txt' }))
    knowledge.searchResult = { searched_sources: 1, results: [] }
    const user = userEvent.setup()
    renderApp('/knowledge')
    await screen.findByRole('list', { name: 'Knowledge sources' })
    await user.type(screen.getByRole('searchbox', { name: 'Search question' }), 'weather')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText('Nothing relevant was found in 1 source.')).toBeTruthy()

    knowledge.searchResult = null
    knowledge.rejectNext = new ApiError({ status: 502, code: 'embedding_failed', message: 'The embedding provider failed. Please try again.' })
    await user.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText('The embedding provider failed. Please try again.')).toBeTruthy()
  })
})

describe('agent knowledge in the studio', () => {
  it('shows only what the agent uses, lets sources be attached and detached, and says what is not attached', async () => {
    seed(makeSource({ id: 's1', name: 'faq.txt', agent_ids: ['a1'] }), makeSource({ id: 's2', name: 'prices.csv', agent_ids: [] }))
    const user = userEvent.setup()
    renderApp('/agents/a1?tab=knowledge')
    expect(await screen.findByRole('heading', { name: 'Knowledge for Alpha' })).toBeTruthy()
    const used = await screen.findByRole('list', { name: 'Sources used by Alpha' })
    expect(within(used).getByText('faq.txt')).toBeTruthy()
    expect(within(screen.getByRole('list', { name: 'Other sources' })).getByText('prices.csv')).toBeTruthy()

    await user.click(within(await rowOf('prices.csv')).getByRole('button', { name: 'Attach' }))
    expect(api.knowledge.attach).toHaveBeenCalledWith('a1', 's2')
    await waitFor(() => expect(within(screen.getByRole('list', { name: 'Sources used by Alpha' })).getByText('prices.csv')).toBeTruthy())
    expect(screen.queryByRole('list', { name: 'Other sources' })).toBeNull()

    await user.click(within(await rowOf('faq.txt')).getByRole('button', { name: 'Detach' }))
    expect(api.knowledge.detach).toHaveBeenCalledWith('a1', 's1')
    await waitFor(() => expect(within(screen.getByRole('list', { name: 'Other sources' })).getByText('faq.txt')).toBeTruthy())
    expect(knowledge.sources.get('s1').agent_ids).toEqual([])
  })

  it('attaches new uploads and websites to this agent right away', async () => {
    const user = userEvent.setup()
    renderApp('/agents/a1?tab=knowledge')
    await screen.findByRole('heading', { name: 'Knowledge for Alpha' })
    await user.upload(fileInput(), textFile('policy.txt'))
    expect(vi.mocked(api.knowledge.upload).mock.calls[0][1]).toEqual({ agentId: 'a1' })
    await user.type(screen.getByLabelText('Website address'), 'https://example.com/help')
    await user.click(screen.getByRole('button', { name: 'Add website' }))
    expect(api.knowledge.addWebsite).toHaveBeenCalledWith({ url: 'https://example.com/help', agentId: 'a1' })
    const used = await screen.findByRole('list', { name: 'Sources used by Alpha' })
    await waitFor(() => expect(within(used).getAllByRole('listitem')).toHaveLength(2))
  })

  it('tells the user when the agent has nothing attached and searches only that agents knowledge', async () => {
    seed(makeSource({ id: 's1', name: 'faq.txt', agent_ids: [] }))
    const user = userEvent.setup()
    renderApp('/agents/a1?tab=knowledge')
    expect(await screen.findByText(/Alpha has no knowledge attached yet/)).toBeTruthy()
    await user.type(screen.getByRole('searchbox', { name: 'Search question' }), 'refunds')
    await user.click(screen.getByRole('button', { name: 'Search' }))
    expect(await screen.findByText(/no ready sources are attached to this agent/)).toBeTruthy()
    expect(vi.mocked(api.knowledge.search).mock.calls[0][0]).toEqual({ query: 'refunds', agentId: 'a1' })
  })

  it('the knowledge page shows how many sources each agent has', async () => {
    seed(
      makeSource({ id: 's1', name: 'faq.txt', agent_ids: ['a1'] }),
      makeSource({ id: 's2', name: 'prices.csv', agent_ids: ['a1', 'a3'], status: 'processing' }),
    )
    renderApp('/knowledge')
    const list = await screen.findByRole('list', { name: 'Agents' })
    const alpha = within(list).getByRole('link', { name: 'Alpha' }).closest('li')
    await waitFor(() => expect(alpha.textContent).toContain('1 of 2 attached sources ready'))
    expect(within(alpha).getByText('2 sources')).toBeTruthy()
    expect(within(list).getByRole('link', { name: 'Gamma' }).closest('li').textContent).toContain('0 of 1 attached source ready')
    expect(within(list).getByRole('link', { name: 'Beta' }).closest('li').textContent).toContain('No knowledge sources attached')
  })
})

describe('agent grounding settings', () => {
  it('"Use only attached knowledge" is on by default and saves the change to the agent', async () => {
    seed(makeSource({ id: 's1', name: 'faq.txt', agent_ids: ['a1'] }))
    const user = userEvent.setup()
    renderApp('/agents/a1?tab=knowledge')
    const toggle = await screen.findByRole('switch', { name: 'Use only attached knowledge' })
    expect(toggle.checked).toBe(true)
    await user.click(toggle)
    expect(api.agents.update).toHaveBeenCalledWith('a1', { knowledge_strict: false })
    await waitFor(() => expect(screen.getByRole('switch', { name: 'Use only attached knowledge' }).checked).toBe(false))
    expect(screen.getByText(/may use general knowledge/)).toBeTruthy()
  })

  it('names the other agents that use a source', async () => {
    seed(makeSource({ id: 's1', name: 'faq.txt', agent_ids: ['a1', 'a2'] }))
    renderApp('/knowledge')
    await waitFor(async () => expect((await rowOf('faq.txt')).textContent).toContain('Used by Alpha, Beta'))
  })

  it('a failed save keeps the toggle where it was and says so', async () => {
    seed(makeSource({ id: 's1', name: 'faq.txt', agent_ids: ['a1'] }))
    const user = userEvent.setup()
    renderApp('/agents/a1?tab=knowledge')
    vi.mocked(api.agents.update).mockRejectedValueOnce(new ApiError({ status: 500, code: 'server_error', message: 'Could not save' }))
    await user.click(await screen.findByRole('switch', { name: 'Use only attached knowledge' }))
    expect(await screen.findByText('Could not save')).toBeTruthy()
    expect(screen.getByRole('switch', { name: 'Use only attached knowledge' }).checked).toBe(true)
  })
})
