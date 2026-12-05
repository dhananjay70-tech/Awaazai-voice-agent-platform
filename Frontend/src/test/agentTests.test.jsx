import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api, ApiError } from '../api/index.js'
import { renderApp, resetApi } from './helpers.jsx'

vi.mock('../api/index.js', async (importOriginal) => (await import('./apiMock.js')).createApiModule(await importOriginal()))

beforeEach(resetApi)

const makeTest = (o = {}) => ({
  id: 't1', agent_id: 'a1', agent_name: 'Alpha', name: 'LeetCode only', description: 'Only LeetCode facts', turns: ['How many problems have I solved on LeetCode?'],
  expected_behavior: 'Answer only with LeetCode information.', required_phrases: ['LeetCode'], forbidden_phrases: ['Codeforces'], expected_sources: [],
  expected_tools: { must_use: [], must_not_use: [] }, criteria: { case_sensitive: false, scope: 'final', use_judge: false }, enabled: true, status: 'draft',
  last_run_id: null, last_run_at: null, last_score: null, run_count: 0, created_at: '2026-02-01T00:00:00Z', updated_at: '2026-02-01T00:00:00Z', ...o,
})
const makeRun = (o = {}) => ({
  id: 'r1', test_id: 't1', test_name: 'LeetCode only', agent_id: 'a1', agent_name: 'Alpha', status: 'passed', score: 1, transcript: [{ user: 'How many problems?', assistant: 'You solved 42 on LeetCode. नमस्ते', knowledge: { sources: ['LC Profile'] }, tools: { calls: [] } }],
  actual_response: 'You solved 42 on LeetCode.', checks: [
    { id: 'non_empty', type: 'non_empty', label: 'The agent replied to every message', source: 'deterministic', passed: true, detail: 'Every reply had text.' },
    { id: 'required_1', type: 'required_phrase', label: 'Contains “LeetCode”', source: 'deterministic', passed: true, detail: 'Found in reply 1.' },
  ], failure_reasons: [], error_code: null, error_message: null,
  snapshot: { agent: { name: 'Alpha', system_prompt_sha256: 'abcdef0123456789' }, knowledge_sources: ['LC Profile'], enabled_tools: [], test: { expected_behavior: 'Answer only with LeetCode information.' } },
  model: 'fake-model', duration_ms: 2300, created_at: '2026-02-02T10:00:00Z', completed_at: '2026-02-02T10:00:02Z', ...o,
})
const page = (items, total = items.length) => ({ items, total, limit: 20, offset: 0 })
const lastList = () => vi.mocked(api.agentTests.list).mock.calls.at(-1)[0]
const dlg = () => within(document.querySelector('dialog[open]'))

describe('Tests page', () => {
  it('shows a useful empty state and nothing invented', async () => {
    renderApp('/tests')
    expect(await screen.findByText('No tests yet')).toBeTruthy()
    expect(screen.queryByRole('table')).toBeNull()
    expect(within(screen.getByRole('main')).queryByText(/Soon|not available yet/)).toBeNull()
    const nav = screen.getByRole('link', { name: /^Tests/ })
    expect(nav.getAttribute('aria-label') ?? nav.textContent).not.toMatch(/soon/i)
  })

  it('lists backend tests with their real status, last run and score', async () => {
    vi.mocked(api.agentTests.list).mockResolvedValue(page([
      makeTest(),
      makeTest({ id: 't2', name: 'Passing', status: 'passed', last_run_at: '2026-02-02T10:00:00Z', last_score: 1 }),
      makeTest({ id: 't3', name: 'Failing', status: 'failed', last_run_at: '2026-02-02T11:00:00Z', last_score: 0.5 }),
      makeTest({ id: 't4', name: 'Broken', status: 'error', last_run_at: '2026-02-02T12:00:00Z' }),
      makeTest({ id: 't5', name: 'Paused', enabled: false }),
    ]))
    renderApp('/tests')
    const rows = within(await screen.findByRole('table')).getAllByRole('row').slice(1)
    expect(rows).toHaveLength(5)
    expect(within(rows[0]).getByText('Draft')).toBeTruthy()
    expect(within(rows[0]).getByText('Never run')).toBeTruthy() // a draft is never shown as passed
    expect(within(rows[1]).getByText('Passed')).toBeTruthy()
    expect(within(rows[1]).getByText('100%')).toBeTruthy()
    expect(within(rows[2]).getByText('Failed')).toBeTruthy()
    expect(within(rows[2]).getByText('50%')).toBeTruthy()
    expect(within(rows[3]).getByText('Error')).toBeTruthy()
    expect(within(rows[4]).getByText('Disabled')).toBeTruthy()
  })

  it('shows an error with a working retry', async () => {
    vi.mocked(api.agentTests.list).mockRejectedValueOnce(new ApiError({ status: 0, code: 'network', message: 'Could not reach the server.' }))
    renderApp('/tests')
    expect(await screen.findByText('We couldn’t load your tests')).toBeTruthy()
    expect(screen.getByText('Could not reach the server.')).toBeTruthy()
    vi.mocked(api.agentTests.list).mockResolvedValue(page([makeTest()]))
    await userEvent.click(screen.getByRole('button', { name: /try again/i }))
    expect(await screen.findByRole('table')).toBeTruthy()
  })

  it('sends search, agent, status and date filters to the server and can clear them', async () => {
    const user = userEvent.setup()
    renderApp('/tests')
    await screen.findByText('No tests yet')
    await user.selectOptions(screen.getByLabelText('Agent'), 'a2')
    await user.selectOptions(screen.getByLabelText('Status'), 'failed')
    await user.type(screen.getByLabelText('Search tests'), 'leet')
    await user.type(screen.getByLabelText('Last run from'), '2026-02-01')
    await waitFor(() => expect(lastList()).toMatchObject({ agentId: 'a2', status: 'failed', q: 'leet', offset: 0 }))
    expect(lastList().dateFrom).toMatch(/^2026-0[12]-/)
    expect(await screen.findByText('No tests match')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: 'Clear filters' }))
    expect(await screen.findByText('No tests yet')).toBeTruthy()
  })

  it('preselects the agent when opened from the agent studio', async () => {
    renderApp('/tests?agent=a3')
    await waitFor(() => expect(lastList()).toMatchObject({ agentId: 'a3' }))
  })

  it('paginates through the server', async () => {
    const user = userEvent.setup()
    vi.mocked(api.agentTests.list).mockResolvedValue(page(Array.from({ length: 20 }, (_, i) => makeTest({ id: `t${i}`, name: `Test ${i}` })), 45))
    renderApp('/tests')
    expect(await screen.findByText('Showing 1–20 of 45')).toBeTruthy()
    await user.click(screen.getByRole('button', { name: /next/i }))
    await waitFor(() => expect(lastList()).toMatchObject({ offset: 20, limit: 20 }))
  })

  describe('create, edit, duplicate, delete', () => {
    it('validates before sending, then creates through the API and refreshes', async () => {
      const user = userEvent.setup()
      vi.mocked(api.agentTests.create).mockImplementation(async (payload) => makeTest({ id: 'new', name: payload.name }))
      renderApp('/tests')
      await user.click(await screen.findByRole('button', { name: 'Create test' }))
      await user.click(dlg().getByRole('button', { name: 'Create test' }))
      expect(api.agentTests.create).not.toHaveBeenCalled()
      expect(dlg().getByText('Give the test a name.')).toBeTruthy()
      expect(dlg().getByText('Write at least one user message.')).toBeTruthy()
      expect(dlg().getByText(/Add at least one required phrase/)).toBeTruthy()

      await user.type(dlg().getByLabelText('Test name'), 'Guru Ji LeetCode')
      await user.selectOptions(dlg().getByLabelText('Agent'), 'a3')
      await user.type(dlg().getByLabelText('User message'), 'How many problems have I solved on LeetCode?')
      await user.type(dlg().getByLabelText(/Required phrases/), 'LeetCode')
      await user.type(dlg().getByLabelText(/Forbidden phrases/), 'Codeforces{enter}HackerRank')
      await user.click(dlg().getByRole('button', { name: 'Add a follow-up message' }))
      await user.type(dlg().getByLabelText('User message 2'), 'And on Codeforces?')
      const refetch = vi.mocked(api.agentTests.list).mock.calls.length
      await user.click(dlg().getByRole('button', { name: 'Create test' }))
      await waitFor(() => expect(api.agentTests.create).toHaveBeenCalledTimes(1))
      expect(api.agentTests.create).toHaveBeenCalledWith(expect.objectContaining({
        name: 'Guru Ji LeetCode', agent_id: 'a3', turns: ['How many problems have I solved on LeetCode?', 'And on Codeforces?'],
        required_phrases: ['LeetCode'], forbidden_phrases: ['Codeforces', 'HackerRank'], criteria: { case_sensitive: false, scope: 'final', use_judge: false }, enabled: true,
      }))
      expect(await screen.findByText('“Guru Ji LeetCode” created.')).toBeTruthy()
      await waitFor(() => expect(vi.mocked(api.agentTests.list).mock.calls.length).toBeGreaterThan(refetch))
    })

    it('shows the server’s validation errors against the form and keeps what was typed', async () => {
      const user = userEvent.setup()
      vi.mocked(api.agentTests.create).mockRejectedValue(new ApiError({ status: 422, code: 'validation_error', message: 'Request validation failed', details: [{ field: 'name', message: 'Must not be blank' }] }))
      renderApp('/tests')
      await user.click(await screen.findByRole('button', { name: 'Create test' }))
      await user.type(dlg().getByLabelText('Test name'), 'x')
      await user.type(dlg().getByLabelText('User message'), 'hi')
      await user.type(dlg().getByLabelText(/Required phrases/), 'hello')
      await user.click(dlg().getByRole('button', { name: 'Create test' }))
      expect(await dlg().findByText('Must not be blank')).toBeTruthy()
      expect(dlg().getByLabelText('Test name').value).toBe('x')
    })

    it('shows a conflict message from the server', async () => {
      const user = userEvent.setup()
      vi.mocked(api.agentTests.create).mockRejectedValue(new ApiError({ status: 409, code: 'test_name_conflict', message: 'You already have a test with this name.' }))
      renderApp('/tests')
      await user.click(await screen.findByRole('button', { name: 'Create test' }))
      await user.type(dlg().getByLabelText('Test name'), 'dup')
      await user.type(dlg().getByLabelText('User message'), 'hi')
      await user.type(dlg().getByLabelText(/Required phrases/), 'hello')
      await user.click(dlg().getByRole('button', { name: 'Create test' }))
      expect(await dlg().findByText('You already have a test with this name.')).toBeTruthy()
    })

    it('edits an existing test with its current values', async () => {
      const user = userEvent.setup()
      vi.mocked(api.agentTests.list).mockResolvedValue(page([makeTest({ status: 'passed', last_run_at: '2026-02-02T10:00:00Z', last_score: 1 })]))
      vi.mocked(api.agentTests.update).mockImplementation(async (id, payload) => makeTest({ name: payload.name }))
      renderApp('/tests')
      await user.click(await screen.findByRole('button', { name: 'Edit LeetCode only' }))
      expect(dlg().getByLabelText('Test name').value).toBe('LeetCode only')
      expect(dlg().getByLabelText(/Required phrases/).value).toBe('LeetCode')
      expect(dlg().getByText(/resets this test to Draft/)).toBeTruthy()
      await user.clear(dlg().getByLabelText('Test name'))
      await user.type(dlg().getByLabelText('Test name'), 'Renamed')
      await user.click(dlg().getByRole('button', { name: 'Save changes' }))
      await waitFor(() => expect(api.agentTests.update).toHaveBeenCalledWith('t1', expect.objectContaining({ name: 'Renamed', required_phrases: ['LeetCode'] })))
      expect(await screen.findByText('“Renamed” saved.')).toBeTruthy()
    })

    it('duplicates a test into a new one', async () => {
      const user = userEvent.setup()
      vi.mocked(api.agentTests.list).mockResolvedValue(page([makeTest()]))
      vi.mocked(api.agentTests.create).mockImplementation(async (payload) => makeTest({ id: 'copy', name: payload.name }))
      renderApp('/tests')
      await user.click(await screen.findByRole('button', { name: 'Duplicate LeetCode only' }))
      expect(dlg().getByLabelText('Test name').value).toBe('LeetCode only (copy)')
      await user.click(dlg().getByRole('button', { name: 'Create test' }))
      await waitFor(() => expect(api.agentTests.create).toHaveBeenCalledWith(expect.objectContaining({ name: 'LeetCode only (copy)', required_phrases: ['LeetCode'] })))
    })

    it('deletes only after confirmation', async () => {
      const user = userEvent.setup()
      vi.mocked(api.agentTests.list).mockResolvedValue(page([makeTest()]))
      vi.mocked(api.agentTests.remove).mockResolvedValue(undefined)
      renderApp('/tests')
      await user.click(await screen.findByRole('button', { name: 'Delete LeetCode only' }))
      expect(api.agentTests.remove).not.toHaveBeenCalled()
      vi.mocked(api.agentTests.list).mockResolvedValue(page([]))
      await user.click(await screen.findByRole('button', { name: 'Delete test' }))
      await waitFor(() => expect(api.agentTests.remove).toHaveBeenCalledWith('t1'))
      expect(await screen.findByText('“LeetCode only” deleted.')).toBeTruthy()
    })
  })

  describe('running', () => {
    it('runs one test, shows progress, and displays the persisted result', async () => {
      const user = userEvent.setup()
      vi.mocked(api.agentTests.list).mockResolvedValue(page([makeTest()]))
      let finish
      vi.mocked(api.agentTests.run).mockReturnValue(new Promise((resolve) => { finish = resolve }))
      renderApp('/tests')
      await user.click(await screen.findByRole('button', { name: 'Run LeetCode only' }))
      expect(await screen.findByText('Running…')).toBeTruthy()
      expect(api.agentTests.run).toHaveBeenCalledWith('t1')
      finish(makeRun({ checks: [...makeRun().checks, { id: 'judge', type: 'llm_judge', label: 'AI judge (an AI opinion)', source: 'llm_judge', passed: true, detail: 'Matches.' }] }))
      expect(await screen.findByText('You solved 42 on LeetCode. नमस्ते')).toBeTruthy()
      const result = dlg()
      expect(result.getByText('Passed', { selector: '.badge' })).toBeTruthy()
      expect(result.getByText('Answer only with LeetCode information.')).toBeTruthy()
      expect(result.getByText(/Contains “LeetCode”/)).toBeTruthy()
      expect(result.getByText('AI judge', { selector: '.badge' })).toBeTruthy() // judge output is labelled as such
      expect(result.getByText(/Sources: LC Profile/)).toBeTruthy()
      expect(result.getByText('abcdef012345')).toBeTruthy() // which prompt version was tested
    })

    it('shows a failed run with its reasons and each failed check', async () => {
      const user = userEvent.setup()
      vi.mocked(api.agentTests.list).mockResolvedValue(page([makeTest()]))
      vi.mocked(api.agentTests.run).mockResolvedValue(makeRun({
        status: 'failed', score: 0.5, failure_reasons: ['Does not contain “Codeforces”: “Codeforces” appears in reply 1.'],
        checks: [{ id: 'f', type: 'forbidden_phrase', label: 'Does not contain “Codeforces”', source: 'deterministic', passed: false, detail: '“Codeforces” appears in reply 1.' }],
      }))
      renderApp('/tests')
      await user.click(await screen.findByRole('button', { name: 'Run LeetCode only' }))
      expect(await dlg().findByText('Why it failed')).toBeTruthy()
      expect(dlg().getByText('Failed', { selector: '.badge' })).toBeTruthy()
      expect(dlg().getByText('50%', { exact: false })).toBeTruthy()
    })

    it('shows an error run as an error, not as a pass or a fail of the agent', async () => {
      const user = userEvent.setup()
      vi.mocked(api.agentTests.list).mockResolvedValue(page([makeTest()]))
      vi.mocked(api.agentTests.run).mockResolvedValue(makeRun({ status: 'error', score: null, checks: [], transcript: [], actual_response: null, error_code: 'llm_not_configured', error_message: 'No AI provider is configured.' }))
      renderApp('/tests')
      await user.click(await screen.findByRole('button', { name: 'Run LeetCode only' }))
      expect(await dlg().findByText('The test could not be completed')).toBeTruthy()
      expect(dlg().getByText(/No AI provider is configured/)).toBeTruthy()
      expect(dlg().getByText('The agent never replied, so there is no response to show.')).toBeTruthy()
      expect(dlg().queryByText('Passed', { selector: '.badge' })).toBeNull()
    })

    it('reports a failed request (such as the hourly limit) with the server’s message', async () => {
      const user = userEvent.setup()
      vi.mocked(api.agentTests.list).mockResolvedValue(page([makeTest()]))
      vi.mocked(api.agentTests.run).mockRejectedValue(new ApiError({ status: 429, code: 'rate_limited', message: 'Too many requests. Please try again later.' }))
      renderApp('/tests')
      await user.click(await screen.findByRole('button', { name: 'Run LeetCode only' }))
      expect(await screen.findByText('Too many requests. Please try again later.')).toBeTruthy()
      expect(screen.queryByText('Running…')).toBeNull()
    })

    it('runs all enabled tests one at a time with progress and a summary', async () => {
      const user = userEvent.setup()
      vi.mocked(api.agentTests.list).mockResolvedValue(page([makeTest({ id: 't1', name: 'One' }), makeTest({ id: 't2', name: 'Two' }), makeTest({ id: 't3', name: 'Three' }), makeTest({ id: 't4', name: 'Off', enabled: false })]))
      const order = []
      let inFlight = 0
      let overlapped = false
      vi.mocked(api.agentTests.run).mockImplementation(async (id) => {
        inFlight += 1
        overlapped ||= inFlight > 1
        order.push(id)
        await new Promise((r) => setTimeout(r, 5))
        inFlight -= 1
        return makeRun({ id: `run-${id}`, test_id: id, status: id === 't2' ? 'failed' : id === 't3' ? 'error' : 'passed' })
      })
      renderApp('/tests')
      await user.click(await screen.findByRole('button', { name: 'Run all tests' }))
      expect(await screen.findByText('Run all finished')).toBeTruthy()
      expect(order).toEqual(['t1', 't2', 't3']) // disabled tests are skipped, and the order is sequential
      expect(overlapped).toBe(false)
      expect(screen.getByText(/1 passed, 1 failed, 1 error of 3 run/)).toBeTruthy()
    })

    it('stops Run all and says why when the run limit is reached', async () => {
      const user = userEvent.setup()
      vi.mocked(api.agentTests.list).mockResolvedValue(page([makeTest({ id: 't1', name: 'One' }), makeTest({ id: 't2', name: 'Two' })]))
      vi.mocked(api.agentTests.run)
        .mockResolvedValueOnce(makeRun({ test_id: 't1' }))
        .mockRejectedValueOnce(new ApiError({ status: 429, code: 'rate_limited', message: 'Too many requests. Please try again later.' }))
      renderApp('/tests')
      await user.click(await screen.findByRole('button', { name: 'Run all tests' }))
      expect(await screen.findByText('Run all finished')).toBeTruthy()
      expect(screen.getByText(/Too many requests/)).toBeTruthy()
      expect(api.agentTests.run).toHaveBeenCalledTimes(2)
    })
  })

  it('opens the details with configuration and the run history, and switches between runs', async () => {
    const user = userEvent.setup()
    const test = makeTest({ status: 'failed', run_count: 2 })
    vi.mocked(api.agentTests.list).mockResolvedValue(page([test]))
    vi.mocked(api.agentTests.runs).mockResolvedValue(page([
      makeRun({ id: 'r2', status: 'failed', score: 0.5, created_at: '2026-02-03T10:00:00Z', failure_reasons: ['Banned phrase present.'], transcript: [{ user: 'q', assistant: 'second answer', knowledge: {}, tools: {} }] }),
      makeRun({ id: 'r1', status: 'passed', created_at: '2026-02-02T10:00:00Z' }),
    ]))
    renderApp('/tests')
    await user.click(await screen.findByRole('button', { name: 'View LeetCode only' }))
    expect(await dlg().findByText('second answer')).toBeTruthy() // the newest run is shown first
    expect(dlg().getByText('Banned phrase present.')).toBeTruthy()
    expect(dlg().getByText('Only LeetCode facts')).toBeTruthy()
    expect(api.agentTests.runs).toHaveBeenCalledWith('t1', expect.any(Object), expect.any(Object))
    const rows = within(dlg().getByRole('table')).getAllByRole('row').slice(1)
    expect(rows).toHaveLength(2)
    await user.click(within(rows[1]).getByRole('button', { name: /View run/ }))
    expect(await dlg().findByText('You solved 42 on LeetCode. नमस्ते')).toBeTruthy()
  })

  it('says plainly that a test with no runs has no results', async () => {
    const user = userEvent.setup()
    vi.mocked(api.agentTests.list).mockResolvedValue(page([makeTest()]))
    vi.mocked(api.agentTests.runs).mockResolvedValue(page([]))
    renderApp('/tests')
    await user.click(await screen.findByRole('button', { name: 'View LeetCode only' }))
    expect(await dlg().findByText('This test has not been run yet, so there are no results.')).toBeTruthy()
  })
})
